from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from apps.core.models import AuditEvent
from apps.posture import catalog
from apps.posture.models import Action
from apps.posture.reports import domain_observations
from apps.posture.services import draft_for, latest_assessment

from . import services
from .access import SESSION_WORKSPACE, workspace_view
from .forms import InviteForm
from .models import Invitation, Membership


@require_GET
@workspace_view()
def overview(request):
    draft = draft_for(request.workspace)
    version = draft.template_version if draft else catalog.CURRENT_VERSION
    return render(request, "workspaces/overview.html", {
        "nav": "overview",
        "draft": draft,
        "question_count": len(catalog.CATALOGS[version]),
        "latest": latest_assessment(request.workspace),
        "top_actions": Action.objects.filter(workspace=request.workspace, current_gap=True).exclude(status=Action.Status.DONE)[:3],
        "recent_domains": domain_observations(request.workspace)[:3],
    })


def _members_context(request, form=None):
    now = timezone.now()
    members = (
        Membership.objects.select_related("user")
        .filter(workspace=request.workspace, revoked_at__isnull=True)
        .order_by("-role", "user__name")
    )
    pending = Invitation.objects.filter(
        workspace=request.workspace, consumed_at__isnull=True, retired_at__isnull=True, expires_at__gt=now
    ).order_by("created_at")
    outcomes = dict(AuditEvent.objects.filter(
        workspace=request.workspace, target_ref__in=[str(item.pk) for item in pending],
        action__in=["invitation.submitted", "invitation.unconfirmed", "invitation.console"],
    ).values_list("target_ref", "action"))
    for item in pending:
        item.submission = outcomes.get(str(item.pk))
    return {
        "nav": "settings",
        "settings_nav": "members",
        "members": members,
        "pending": pending,
        "form": form or InviteForm(),
    }


@require_GET
@workspace_view(owner_only=True)
def members(request):
    return render(request, "workspaces/members.html", _members_context(request))


def _notify_owner(request):
    def notify(result, ref):
        if result == "unconfirmed":
            messages.error(request, (
                "Invitation saved. We couldn't confirm email submission. Check the address and use Resend "
                f"to replace the link. Support reference {ref}."
            ))
        elif result == "console":
            messages.info(request, "Development only. Invitation written to the server console. No email was sent.")
        else:
            messages.success(request, (
                "Invitation submitted to the mail server. Ask the recipient to check Inbox and Junk Email. "
                "Only the newest link works, once, for 48 hours."
            ))
    return notify


@require_POST
@ratelimit(group="workspace-invitations", key="user", rate="30/h", block=True)
@workspace_view(owner_only=True)
def invite(request):
    form = InviteForm(request.POST)
    if form.is_valid():
        email = form.cleaned_data["email"]
        try:
            services.invite(request.workspace, email, "contributor", request.user, on_result=_notify_owner(request))
        except services.InvitationPending:
            form.add_error("email", "An invitation is already pending. Use Resend below to replace its link.")
        except services.InvitationUnavailable:
            raise Http404 from None
        except services.AlreadyMemberError:
            form.add_error("email", "This person is already a member of this workspace.")
        else:
            return redirect("workspaces:members")
    return render(request, "workspaces/members.html", _members_context(request, form), status=400)


@require_POST
@ratelimit(group="workspace-invitations", key="user", rate="30/h", block=True)
@workspace_view(owner_only=True)
def resend_invite(request, invitation_id):
    try:
        services.resend(request.workspace, invitation_id, request.user, on_result=_notify_owner(request))
    except (Invitation.DoesNotExist, services.InvitationUnavailable):
        raise Http404 from None
    return redirect("workspaces:members")


@require_POST
@workspace_view(owner_only=True)
def cancel_invite(request, invitation_id):
    if not services.cancel(request.workspace, invitation_id, request.user):
        raise Http404
    messages.success(request, "Invite cancelled.")
    return redirect("workspaces:members")


@require_POST
@workspace_view(owner_only=True)
def remove_member(request, membership_id):
    try:
        removed = services.remove_member(request.workspace, membership_id, request.user)
    except Membership.DoesNotExist:
        raise Http404 from None
    except services.LastOwnerError:
        messages.error(request, "A workspace must keep at least one owner. Contact support to hand over ownership.")
        return redirect("workspaces:members")
    messages.success(request, f"{removed.user.display_name} was removed.")
    if removed.user_id == request.user.id:
        return redirect("workspaces:overview")
    return redirect("workspaces:members")


@require_POST
@workspace_view()
def switch(request):
    wanted = request.POST.get("workspace_id", "")
    if not any(str(m.workspace_id) == wanted for m in request.memberships):
        raise Http404
    request.session[SESSION_WORKSPACE] = wanted
    return redirect("workspaces:overview")
