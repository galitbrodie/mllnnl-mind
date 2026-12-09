"""Background jobs. Each function is safe to run repeatedly."""

import logging
from datetime import datetime, timedelta, timezone as dt_tz

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from meta.graph import GraphClient, GraphError, app_access_token
from meta.ingest import process_event
from meta.models import WebhookEvent

from . import notify, pipeline
from .models import (
    Action, ActionStatus, Comment, Connection, ConnectionStatus, CommentState, Escalation, EscalationStatus,
    WorkspaceSettings, audit,
)

log = logging.getLogger(__name__)

EXPIRY_WARNING = timedelta(days=7)
WEBHOOK_RETENTION = timedelta(days=14)


def retry_failed_webhooks(limit=100) -> int:
    n = 0
    for event in WebhookEvent.objects.filter(processed_at__isnull=True).exclude(error="").order_by("id")[:limit]:
        try:
            process_event(event)
            n += 1
        except Exception as exc:
            WebhookEvent.objects.filter(pk=event.pk).update(error=str(exc)[:2000])
    return n


def triage_pending(limit=25) -> int:
    n = 0
    candidates = (Comment.objects.filter(triages__isnull=True, is_from_brand=False, state=CommentState.VISIBLE,
                                         redacted_at__isnull=True, post__asset__is_active=True)
                  .select_related("post", "post__asset", "post__asset__workspace").order_by("commented_at")[:limit])
    for comment in candidates:
        try:
            if pipeline.triage_comment(comment):
                n += 1
        except Exception:
            # Leave it untriaged; it is retried next loop. A person can still act on it manually.
            log.exception("Triage failed for comment %s", comment.pk)
    return n


def execute_approved(limit=50) -> int:
    n = 0
    for action in (Action.objects.filter(status=ActionStatus.APPROVED)
                   .filter(Q(error="") | Q(error="Waiting: live actions are off"))
                   .select_related("comment", "comment__post", "comment__post__asset")[:limit]):
        before = action.status
        pipeline.execute_action(action)
        n += action.status != before
    return n


def check_connections(client_factory=GraphClient) -> int:
    """Check every connection's token and email when one is expiring or broken."""
    problems = 0
    for conn in Connection.objects.exclude(status=ConnectionStatus.DISCONNECTED):
        status, problem = ConnectionStatus.ACTIVE, ""
        try:
            info = client_factory(conn.access_token).debug_token(app_access_token())
            expires = info.get("expires_at") or 0
            conn.token_expires_at = datetime.fromtimestamp(expires, tz=dt_tz.utc) if expires else None
            if not info.get("is_valid", False):
                status, problem = ConnectionStatus.EXPIRED, info.get("error", {}).get("message", "Token is no longer valid")
            elif conn.token_expires_at and conn.token_expires_at - timezone.now() < EXPIRY_WARNING:
                status, problem = ConnectionStatus.EXPIRING, f"Token expires {conn.token_expires_at:%b %d, %Y}"
            conn.scopes = info.get("scopes", conn.scopes)
        except GraphError as exc:
            status, problem = (ConnectionStatus.EXPIRED if exc.token_invalid else conn.status), str(exc)
        changed = status != conn.status
        conn.status = status
        conn.last_error = problem
        conn.last_checked_at = timezone.now()
        conn.save()
        if problem and (changed or status == ConnectionStatus.EXPIRING):
            problems += 1
            notify.connection_problem(conn, problem)
            audit("connection.problem", workspace=conn.workspace, actor_label="system", obj=conn, status=status)
    return problems


def apply_retention() -> int:
    cutoff = timezone.now() - timedelta(days=settings.COMMENTER_DATA_RETENTION_DAYS)
    n = 0
    for c in Comment.objects.filter(commented_at__lt=cutoff, redacted_at__isnull=True):
        c.redact_commenter_data()
        c.save()
        n += 1
    WebhookEvent.objects.filter(received_at__lt=timezone.now() - WEBHOOK_RETENTION).delete()
    if n:
        audit("privacy.retention_applied", actor_label="system", comments_redacted=n)
    return n


def remind_escalations() -> int:
    """Email again about escalations still open past the workspace's reminder window."""
    now = timezone.now()
    sent = 0
    for esc in (Escalation.objects.filter(status__in=[EscalationStatus.OPEN, EscalationStatus.ACKNOWLEDGED])
                .select_related("comment", "comment__post__asset__workspace", "assignee")):
        ws = esc.comment.post.asset.workspace
        hours = WorkspaceSettings.for_workspace(ws).escalation_reminder_hours
        if not hours:
            continue
        window = timedelta(hours=hours)
        last = esc.reminded_at or esc.created_at
        if now - last >= window:
            hours_open = int((now - esc.created_at).total_seconds() // 3600)
            try:
                notify.escalation_reminder(esc, hours_open)
            except Exception:
                log.exception("Reminder email failed for escalation %s", esc.pk)
                continue
            esc.reminded_at = now
            esc.save(update_fields=["reminded_at"])
            audit("escalation.reminded", workspace=ws, actor_label="system", obj=esc, hours_open=hours_open)
            sent += 1
    return sent
