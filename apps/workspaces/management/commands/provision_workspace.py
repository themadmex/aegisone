from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction

from apps.core import tenancy
from apps.workspaces import services
from apps.workspaces.models import Invitation, Membership, Workspace


class Command(BaseCommand):
    help = "Operator tool: create a pilot workspace and email its owner a single-use invite."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--name", help="Workspace (business) name")
        group.add_argument("--retry-workspace", type=UUID, help="Replace a pending owner invitation")
        parser.add_argument("--owner-email", required=True, help="Email address of the first owner")

    def handle(self, *args, name, owner_email, retry_workspace, **options):
        try:
            validate_email(owner_email)
        except ValidationError as exc:
            raise CommandError("Enter a valid owner email address.") from exc

        outcomes = []

        def report(result, ref):
            outcomes.append(result)
            self.stdout.write(f"Owner invitation {ref} • {result}")
            if result == "unconfirmed":
                self.stderr.write("Check the relay before retrying. Use --retry-workspace with the workspace ID.")

        if retry_workspace:
            with transaction.atomic():
                tenancy.set_workspace(retry_workspace)
                try:
                    workspace = Workspace.objects.get(pk=retry_workspace)
                    old = Invitation.objects.get(
                        workspace=workspace, role=Membership.OWNER, email=owner_email.strip().lower(),
                        retired_at=None, consumed_at=None,
                    )
                    services.resend(workspace, old.pk, None, on_result=report)
                except (Workspace.DoesNotExist, Invitation.DoesNotExist, services.InvitationUnavailable) as exc:
                    raise CommandError("No eligible owner invitation for this workspace and email.") from exc
        else:
            workspace, _ = services.provision_workspace(name, owner_email, on_result=report)
        self.stdout.write(f"Workspace {workspace.pk}")
        if outcomes == ["unconfirmed"]:
            raise CommandError("Invitation submission unconfirmed.")
