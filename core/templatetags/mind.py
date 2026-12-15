"""Plain-English labels for the history shown in the app (the CSV export keeps the raw event names)."""

from django import template

register = template.Library()

EVENT_LABELS = {
    "action.approved": "approved it",
    "action.auto_approved": "auto-approved it",
    "action.executed": "sent it to the platform",
    "action.failed": "tried to send it, and it didn't go through",
    "action.proposed": "suggested an action",
    "action.rejected": "skipped it",
    "ai.drafted": "drafted a reply",
    "ai.triaged": "sorted the comment",
    "comment.deleted_by_author": "saw the comment deleted",
    "comment.received": "received the comment",
    "escalation.acknowledged": "took the escalation",
    "escalation.created": "escalated it",
    "escalation.reassigned": "passed the escalation on",
    "escalation.reminded": "sent a reminder",
    "escalation.resolved": "closed the escalation",
    "privacy.data_deletion": "removed the commenter's data on request",
    "privacy.retention_applied": "removed old commenter data",
}
ACTOR_LABELS = {"ai": "The AI", "system": "mllnnl mind", "meta-webhook": "Meta", "worker": "mllnnl mind"}


@register.filter
def event_label(event: str) -> str:
    return EVENT_LABELS.get(event, event.replace("_", " ").replace(".", ": "))


@register.filter
def actor_label(e) -> str:
    if e.actor:
        return e.actor.get_full_name() or e.actor.get_username()
    return ACTOR_LABELS.get(e.actor_label, e.actor_label or "mllnnl mind")


@register.filter
def ago(when) -> str:
    """Short age for lists: now, 5m, 3h, 2d, Dec 3."""
    from core.inbox2 import short_age
    return short_age(when)
