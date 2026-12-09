"""Email notifications: escalations and broken client connections."""

import logging

from django.conf import settings
from django.core.mail import send_mail

from .models import Connection, Escalation, Membership, Role

log = logging.getLogger(__name__)


def _send(subject: str, body: str, to: list[str]) -> int:
    to = sorted({e for e in to if e})
    if not to:
        log.warning("No recipients for notification: %s", subject)
        return 0
    return send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, to, fail_silently=False)


def escalation_created(esc: Escalation) -> int:
    comment = esc.comment
    ws = comment.post.asset.workspace
    recipients = [m.user.email for m in Membership.objects.filter(workspace=ws, receives_escalations=True).select_related("user")]
    link = _escalation_link(esc)
    body = (
        f"A comment on {ws.name} needs a senior decision.\n\n"
        f"Reason: {esc.reason}\n"
        f"Platform: {comment.post.asset.get_kind_display()}\n"
        f"Comment: {comment.text[:500]}\n\n"
        f"Review it here: {link}\n\n"
        "Nothing will be posted or hidden until someone approves it."
    )
    return _send(f"[Escalation] {ws.name}: {esc.reason[:80]}", body, recipients)


def _escalation_link(esc: Escalation) -> str:
    ws = esc.comment.post.asset.workspace
    return f"{settings.PUBLIC_BASE_URL}/w/{ws.slug}/comments/{esc.comment.pk}/"


def escalation_assigned(esc: Escalation, by) -> int:
    ws = esc.comment.post.asset.workspace
    body = (f"{by.get_full_name() or by.get_username()} assigned you an escalation on {ws.name}.\n\n"
            f"Reason: {esc.reason}\nComment: {esc.comment.text[:500]}\n\nReview it here: {_escalation_link(esc)}")
    return _send(f"[Escalation] Assigned to you: {ws.name}", body, [esc.assignee.email] if esc.assignee else [])


def escalation_reminder(esc: Escalation, hours_open: int) -> int:
    ws = esc.comment.post.asset.workspace
    recipients = [m.user.email for m in Membership.objects.filter(workspace=ws, receives_escalations=True).select_related("user")]
    if esc.assignee:
        recipients.append(esc.assignee.email)
    body = (f"This escalation on {ws.name} has been open for {hours_open} hours"
            f"{' and is assigned to ' + esc.assignee.get_username() if esc.assignee else ' and nobody has picked it up'}.\n\n"
            f"Reason: {esc.reason}\nComment: {esc.comment.text[:500]}\n\nReview it here: {_escalation_link(esc)}")
    return _send(f"[Escalation reminder] {ws.name}: open {hours_open}h", body, recipients)


def connection_problem(conn: Connection, problem: str) -> int:
    ws = conn.workspace
    admins = [m.user.email for m in Membership.objects.filter(workspace=ws, role=Role.ADMIN).select_related("user")]
    body = (
        f"The {conn.get_platform_display()} connection for {ws.name} ({conn.label}) has a problem:\n\n"
        f"{problem}\n\n"
        "New comments may not arrive and approved replies cannot post until it is reconnected."
    )
    return _send(f"[Connection] {ws.name}: {conn.get_platform_display()} {conn.get_status_display().lower()}",
                 body, admins + settings.OPS_EMAILS)
