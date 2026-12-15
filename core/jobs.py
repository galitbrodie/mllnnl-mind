"""Background jobs. Each function is safe to run repeatedly."""

import logging
import time
from datetime import datetime, timedelta, timezone as dt_tz

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from meta.graph import GraphClient, GraphError, app_access_token, inbox_allowed
from meta.ingest import ingest_facebook_feed, ingest_instagram_media, process_event
from meta.models import WebhookEvent

from . import notify, pipeline
from .models import (
    Action, ActionStatus, Asset, AssetKind, Comment, Connection, ConnectionStatus, CommentState, Escalation, EscalationStatus,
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


COMMENT_CHECK_LOOKBACK = timedelta(days=3)


def check_for_comments(client_factory=GraphClient, *, lookback=COMMENT_CHECK_LOOKBACK) -> int:
    """Read recent posts on every Page and Instagram account in an inbox workspace and add any comment
    mind doesn't have yet. Read only. Catches comments whose webhook never arrived."""
    since = timezone.now() - lookback
    new = 0
    assets = (Asset.objects.filter(is_active=True, kind__in=[AssetKind.FACEBOOK_PAGE, AssetKind.INSTAGRAM_ACCOUNT])
              .select_related("workspace"))
    for asset in assets:
        if not inbox_allowed(asset.workspace.slug) or not asset.access_token:
            continue
        client = client_factory(asset.access_token, workspace=asset.workspace.slug)
        try:
            if asset.kind == AssetKind.FACEBOOK_PAGE:
                new += ingest_facebook_feed(asset, client.page_feed_with_comments(asset.external_id), since=since)
            else:
                new += ingest_instagram_media(asset, client.ig_media_with_comments(asset.external_id), since=since)
        except GraphError as exc:
            log.warning("Comment check failed for %s: %s", asset.name, exc)
    return new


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


# Pacing: about one change on Meta every 2 seconds, and a pause when Meta says we're near its limits,
# so batches of hides and deletes don't look like a bot and don't get the Page flagged.
PACE_SECONDS = 2.0
SLOW_DOWN_AT = 75     # % of a Meta rate limit
BACK_OFF = timedelta(minutes=10)
_paused_until = None


def execute_approved(limit=50, *, sleep=time.sleep, client_factory=GraphClient) -> int:
    global _paused_until
    if _paused_until and timezone.now() < _paused_until:
        return 0
    n = 0
    actions = (Action.objects.filter(status=ActionStatus.APPROVED)
               .filter(Q(error="") | Q(error__startswith="Waiting:"))
               .select_related("comment", "comment__post", "comment__post__asset", "comment__post__asset__workspace")
               .order_by("approved_at", "id")[:limit])
    for action in actions:
        before = action.status
        pipeline.execute_action(action, client_factory=client_factory)
        if action.status == before and action.error.startswith("Waiting:"):
            continue  # live switches are off: nothing was sent, no need to wait
        n += action.status != before
        usage = getattr(action, "usage", 0)
        if usage >= SLOW_DOWN_AT:
            _paused_until = timezone.now() + BACK_OFF
            ws = action.comment.post.asset.workspace
            audit("pacing.paused", workspace=ws, actor_label="system", usage=usage,
                  until=_paused_until.isoformat())
            log.warning("Meta usage at %s%%; pausing sends until %s", usage, _paused_until)
            break
        sleep(PACE_SECONDS)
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
