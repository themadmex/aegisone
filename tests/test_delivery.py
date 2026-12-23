from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core import mail
from django.core.cache import caches
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.urls import reverse

from apps.core import tenancy
from apps.core.checks import check_mail
from apps.core.models import AuditEvent
from apps.workspaces import services
from apps.workspaces.models import Invitation

from .conftest import sign_in_verified

pytestmark = pytest.mark.django_db(transaction=True, databases=["default", "limits"])


@pytest.mark.parametrize("failure", [0, TimeoutError("synthetic"), ValueError("invalid header")])
def test_unconfirmed_mail_can_be_retried(client, workspace_factory, failure):
    workspace, owner = workspace_factory("Example", "owner@example.org")
    sign_in_verified(client, owner)
    with patch.object(services, "send_mail", side_effect=[failure]):
        response = client.post(reverse("workspaces:invite"), {"email": "new@example.org"}, follow=True)
    assert response.status_code == 200
    assert b"Email unconfirmed" in response.content
    assert b"Support reference" in response.content
    assert b"Invitation submitted" not in response.content
    with transaction.atomic():
        tenancy.set_workspace(workspace.pk)
        invitation = Invitation.objects.get(email="new@example.org")
        assert AuditEvent.objects.filter(action="invitation.unconfirmed", target_ref=invitation.pk).exists()
    response = client.post(reverse("workspaces:resend_invite", args=[invitation.pk]), follow=True)
    assert b"Invitation submitted" in response.content
    assert b"Email unconfirmed" not in response.content


def test_no_message_for_rollback_or_cancelled_resend(client, workspace_factory):
    workspace, owner = workspace_factory("Example", "owner@example.org")
    mail.outbox.clear()
    with transaction.atomic():
        tenancy.set_workspace(workspace.pk)
        services.invite(workspace, "new@example.org", "contributor", owner)
        transaction.set_rollback(True)
    assert not mail.outbox
    sign_in_verified(client, owner)
    url = reverse("workspaces:invite")
    assert client.post(url, {"email": "new@example.org"}).status_code == 302
    assert client.post(url, {"email": "NEW@example.org"}).status_code == 400
    with transaction.atomic():
        tenancy.set_workspace(workspace.pk)
        item = Invitation.objects.get(email="new@example.org")
    assert client.post(reverse("workspaces:cancel_invite", args=[item.pk])).status_code == 302
    assert client.post(reverse("workspaces:resend_invite", args=[item.pk])).status_code == 404
    assert len(mail.outbox) == 1


def test_simultaneous_invites(workspace_factory):
    workspace, owner = workspace_factory("Example", "owner@example.org")

    def attempt(_):
        try:
            with transaction.atomic():
                tenancy.set_workspace(workspace.pk)
                services.invite(workspace, "parallel@example.org", "contributor", owner)
            return True
        except services.InvitationPending:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, range(2))) == 1


def test_cli_owner_retry():
    out = StringIO()
    with patch.object(services, "send_mail", return_value=0), pytest.raises(CommandError):
        call_command("provision_workspace", name="Test", owner_email="owner@example.org", stdout=out)
    pk = out.getvalue().split("Workspace ")[-1].strip()
    call_command("provision_workspace", retry_workspace=pk, owner_email="owner@example.org", stdout=out)
    assert "submitted" in out.getvalue()
    assert len(mail.outbox) == 1


def test_production_mail_guard(settings):
    assert {error.id for error in check_mail()} == {"core.E001", "core.E002", "core.E003"}
    settings.APP_BASE_URL = "https://pilot.example.org"
    settings.EMAIL_HOST = "smtp.example.org"
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_HOST_USER = settings.DEFAULT_FROM_EMAIL = "pilot@example.org"
    settings.EMAIL_HOST_PASSWORD = "placeholder"
    settings.EMAIL_USE_SSL = True
    settings.EMAIL_PORT = 465
    assert not check_mail()


def test_shared_counters_are_atomic():
    key = str(uuid4())

    def hit(_):
        try:
            cache = caches["limits"]
            return 1 if cache.add(key, 1, 60) else cache.incr(key)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(hit, range(12))) == list(range(1, 13))
    cache = caches["limits"]
    assert cache.get(key) == 12
    assert cache.add(key + "expired", 1, -1)
    assert cache.add(key + "expired", 2, 60)
    assert cache.get(key + "expired") == 2


def test_quota_survives_rollback_and_blocks_request(client, settings):
    settings.RATELIMIT_ENABLE = True
    key = str(uuid4())
    with transaction.atomic():
        caches["limits"].add(key, 1, 60)
        transaction.set_rollback(True)
    assert caches["limits"].get(key) == 1
    data = {"email": f"{key}@example.org"}
    codes = [client.post(reverse("accounts:recovery"), data).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_resend_rejects_an_already_active_member(client, workspace_factory):
    workspace, owner = workspace_factory("Example", "owner@example.org")
    sign_in_verified(client, owner)
    with transaction.atomic():
        tenancy.set_workspace(workspace.pk)
        original = Invitation.objects.get(email=owner.email)
    assert client.post(reverse("workspaces:resend_invite", args=[original.pk])).status_code == 404
    assert len(mail.outbox) == 1


def test_recovery_zero_does_not_leave_a_usable_token(client, workspace_factory):
    from apps.accounts.models import AccountToken

    _, owner = workspace_factory("Example", "owner@example.org")
    with patch("apps.accounts.views.send_mail", return_value=0):
        response = client.post(reverse("accounts:recovery"), {"email": owner.email})
    assert response.status_code == 200
    assert not AccountToken.objects.filter(user=owner).exists()


def test_console_feedback_never_promises_delivery(client, settings, workspace_factory, capsys):
    _, owner = workspace_factory("Example", "owner@example.org")
    sign_in_verified(client, owner)
    settings.EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
    response = client.post(reverse("workspaces:invite"), {"email": "new@example.org"}, follow=True)
    assert b"No email was sent" in response.content
    assert b"Invitation submitted" not in response.content
    assert "/invite/" in capsys.readouterr().out
