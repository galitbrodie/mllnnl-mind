"""Turn raw Meta webhook events into Post and Comment rows.

Only database work happens here, so it is fast enough to run inside the webhook
request. Triage and drafting happen later in the worker.
"""

import logging
from datetime import datetime, timezone as dt_tz

from django.db import transaction
from django.utils import timezone

from core.models import Asset, AssetKind, Comment, CommentState, Post, audit

from .models import WebhookEvent

log = logging.getLogger(__name__)


def _ts(value) -> datetime:
    """Meta sends unix seconds or ISO strings."""
    if value is None:
        return timezone.now()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=dt_tz.utc)
    try:
        return datetime.fromisoformat(str(value).replace("+0000", "+00:00"))
    except ValueError:
        return timezone.now()


def process_event(event: WebhookEvent) -> int:
    """Apply one webhook event. Returns how many comments were created or changed."""
    payload = event.payload
    obj = payload.get("object")
    changed = 0
    with transaction.atomic():
        for entry in payload.get("entry", []):
            account_id = str(entry.get("id", ""))
            for change in entry.get("changes", []):
                value = change.get("value") or {}
                if obj == "page" and change.get("field") == "feed" and value.get("item") == "comment":
                    changed += _facebook_comment(account_id, value)
                elif obj == "instagram" and change.get("field") == "comments":
                    changed += _instagram_comment(account_id, entry, value)
        event.processed_at = timezone.now()
        event.error = ""
        event.save(update_fields=["processed_at", "error"])
    return changed


def _asset(kind: str, external_id: str) -> Asset | None:
    asset = Asset.objects.filter(kind=kind, external_id=external_id, is_active=True).select_related("workspace").first()
    if not asset:
        log.info("Webhook for unknown or inactive asset %s %s; ignored", kind, external_id)
    return asset


def _facebook_comment(page_id: str, v: dict) -> int:
    asset = _asset(AssetKind.FACEBOOK_PAGE, page_id)
    if not asset:
        return 0
    verb = v.get("verb")
    comment_id = str(v.get("comment_id", ""))

    if verb in ("remove", "hide", "unhide", "edited"):
        comment = Comment.objects.filter(post__asset=asset, external_id=comment_id).first()
        if not comment:
            return 0
        if verb == "remove":
            comment.state = CommentState.DELETED
            comment.redact_commenter_data()
            audit("comment.deleted_by_author", workspace=asset.workspace, actor_label="meta-webhook", obj=comment)
        elif verb == "hide":
            comment.state = CommentState.HIDDEN
        elif verb == "unhide":
            comment.state = CommentState.VISIBLE
        elif verb == "edited" and comment.redacted_at is None:
            comment.text = v.get("message", comment.text)
        comment.save()
        return 1

    if verb != "add":
        return 0

    post, _ = Post.objects.get_or_create(asset=asset, external_id=str(v.get("post_id", "")))
    sender = v.get("from") or {}
    parent = None
    parent_id = str(v.get("parent_id") or "")
    if parent_id and parent_id != post.external_id:
        parent = Comment.objects.filter(post=post, external_id=parent_id).first()

    comment, created = Comment.objects.get_or_create(
        post=post,
        external_id=comment_id,
        defaults=dict(
            parent=parent,
            author_external_id=str(sender.get("id", "")),
            author_name=sender.get("name", ""),
            text=v.get("message", ""),
            commented_at=_ts(v.get("created_time")),
            is_from_brand=str(sender.get("id", "")) == page_id,
        ),
    )
    if created:
        audit("comment.received", workspace=asset.workspace, actor_label="meta-webhook", obj=comment, platform="facebook")
    return int(created)


def _instagram_comment(ig_account_id: str, entry: dict, v: dict) -> int:
    asset = _asset(AssetKind.INSTAGRAM_ACCOUNT, ig_account_id)
    if not asset:
        return 0
    media = v.get("media") or {}
    post, _ = Post.objects.get_or_create(asset=asset, external_id=str(media.get("id", "")))
    sender = v.get("from") or {}
    parent = None
    if v.get("parent_id"):
        parent = Comment.objects.filter(post=post, external_id=str(v["parent_id"])).first()

    comment, created = Comment.objects.get_or_create(
        post=post,
        external_id=str(v.get("id", "")),
        defaults=dict(
            parent=parent,
            author_external_id=str(sender.get("id", "")),
            author_name=sender.get("username", ""),
            text=v.get("text", ""),
            commented_at=_ts(entry.get("time")),
            is_from_brand=str(sender.get("id", "")) == ig_account_id,
        ),
    )
    if created:
        audit("comment.received", workspace=asset.workspace, actor_label="meta-webhook", obj=comment, platform="instagram")
    return int(created)
