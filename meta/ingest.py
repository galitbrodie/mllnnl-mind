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


def _facebook_comment(page_id: str, v: dict, actor_label: str = "meta-webhook") -> int:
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
        audit("comment.received", workspace=asset.workspace, actor_label=actor_label, obj=comment, platform="facebook")
    return int(created)


def _instagram_comment(ig_account_id: str, entry: dict, v: dict, actor_label: str = "meta-webhook") -> int:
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
        audit("comment.received", workspace=asset.workspace, actor_label=actor_label, obj=comment, platform="instagram")
    return int(created)


# --- The worker's check for new comments ---------------------------------------
# Meta's webhooks can be missed (a Page not yet subscribed, an outage, the app in development mode).
# The worker reads each Page's recent posts every few minutes and adds any comment it doesn't have.
# It reuses the webhook code above, so a comment is stored the same way whichever way it arrives.


def _fill_post(asset: Asset, post_id: str, caption: str, permalink: str, published) -> None:
    if not post_id:
        return
    post, _ = Post.objects.get_or_create(asset=asset, external_id=post_id)
    fields = []
    if caption and not post.caption:
        post.caption, fields = caption, fields + ["caption"]
    if permalink and not post.permalink:
        post.permalink, fields = permalink[:1000], fields + ["permalink"]
    if published and not post.published_at:
        post.published_at, fields = _ts(published), fields + ["published_at"]
    if fields:
        post.save(update_fields=fields)


def ingest_facebook_feed(asset: Asset, posts: list[dict], *, since: datetime | None = None) -> int:
    """Add comments from a Page feed read (GraphClient.page_feed_with_comments). Returns how many were new.
    Comments older than `since` are skipped, so the first check doesn't pull in months of old comments."""
    new = 0
    with transaction.atomic():
        for p in posts:
            post_id = str(p.get("id", ""))
            comments = (p.get("comments") or {}).get("data", [])
            if not comments:
                continue
            _fill_post(asset, post_id, p.get("message", ""), p.get("permalink_url", ""), p.get("created_time"))
            for c in comments:
                if c.get("is_hidden") or (since and _ts(c.get("created_time")) < since):
                    continue
                new += _facebook_comment(asset.external_id, {
                    "verb": "add", "post_id": post_id, "comment_id": str(c.get("id", "")),
                    "from": c.get("from") or {}, "message": c.get("message", ""),
                    "created_time": c.get("created_time"),
                }, actor_label="comment-check")
    return new


def ingest_instagram_media(asset: Asset, media: list[dict], *, since: datetime | None = None) -> int:
    """Add comments from an Instagram media read (GraphClient.ig_media_with_comments). Returns how many were new."""
    new = 0
    own = asset.name.lstrip("@").lower()
    with transaction.atomic():
        for m in media:
            media_id = str(m.get("id", ""))
            comments = (m.get("comments") or {}).get("data", [])
            if not comments:
                continue
            _fill_post(asset, media_id, m.get("caption", ""), m.get("permalink", ""), m.get("timestamp"))
            for c in comments:
                if c.get("hidden") or (since and _ts(c.get("timestamp")) < since):
                    continue
                username = c.get("username", "")
                sender = {"id": asset.external_id if username.lower() == own else "", "username": username}
                new += _instagram_comment(asset.external_id, {"time": c.get("timestamp")}, {
                    "id": str(c.get("id", "")), "media": {"id": media_id}, "from": sender, "text": c.get("text", ""),
                }, actor_label="comment-check")
    return new
