"""What happens to a comment: triage -> pending action -> human decision -> platform.

Nothing reaches Facebook or Instagram except through `execute_action`, and only
for actions a person approved (or a category the workspace explicitly set to
auto-approve, which is empty by default).
"""

import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from meta.graph import GraphClient, GraphError, LiveActionsDisabled

from . import ai, notify
from .models import (
    Action, ActionStatus, ActionType, AssetKind, Comment, CommentState, ConnectionStatus, Decision, Draft,
    Escalation, ExampleReply, Membership, Triage, audit,
)

log = logging.getLogger(__name__)


def needs_triage(comment: Comment) -> bool:
    return (
        not comment.is_from_brand
        and comment.state == CommentState.VISIBLE
        and comment.redacted_at is None
        and bool(comment.text.strip())
        and not comment.triages.exists()
    )


@transaction.atomic
def triage_comment(comment: Comment) -> Triage | None:
    if not needs_triage(comment):
        return None
    ws = comment.post.asset.workspace
    result = ai.triage(comment)

    t = Triage.objects.create(
        comment=comment, decision=result.decision, category=result.category, confidence=result.confidence,
        rationale=result.rationale, model=result.model, prompt_version=ai.PROMPT_VERSION,
        rules_applied=result.rules_applied,
    )
    if result.language in ("en", "he"):
        comment.language = result.language
        comment.save(update_fields=["language"])
    audit("ai.triaged", workspace=ws, actor_label="ai", obj=comment, decision=t.decision,
          category=t.category, confidence=t.confidence, model=t.model,
          rules_applied=[r["id"] for r in t.rules_applied])

    if t.decision == Decision.REPLY and result.reply_draft:
        draft = Draft.objects.create(comment=comment, triage=t, text=result.reply_draft,
                                     language=result.language, model=result.model)
        action = Action.objects.create(comment=comment, type=ActionType.REPLY, draft=draft)
        audit("ai.drafted", workspace=ws, actor_label="ai", obj=action, draft=draft.text)
        _maybe_auto_approve(action, t)
    elif t.decision == Decision.HIDE:
        action = Action.objects.create(comment=comment, type=ActionType.HIDE)
        _maybe_auto_approve(action, t)
    elif t.decision == Decision.ESCALATE:
        recipients = Membership.objects.filter(workspace=ws, receives_escalations=True).select_related("user")
        first = recipients.first()
        esc = Escalation.objects.create(
            comment=comment, reason=(result.escalation_reason or t.category or "Needs review")[:200],
            assignee=first.user if first else None,
        )
        audit("escalation.created", workspace=ws, actor_label="ai", obj=esc, reason=esc.reason)
        transaction.on_commit(lambda: _notify_escalation(esc.pk))
    return t


def _notify_escalation(esc_pk: int) -> None:
    esc = Escalation.objects.get(pk=esc_pk)
    try:
        notify.escalation_created(esc)
        esc.notified_at = timezone.now()
        esc.save(update_fields=["notified_at"])
    except Exception:
        log.exception("Escalation email failed for %s", esc_pk)


# Auto-approve can only ever hide comments in these categories, at high confidence.
# Replies and escalations always need a person, whatever a workspace's settings say.
AUTO_APPROVE_SAFE_CATEGORIES = {"spam", "scam"}
AUTO_APPROVE_MIN_CONFIDENCE = 0.9


def _maybe_auto_approve(action: Action, t: Triage) -> None:
    if action.type != ActionType.HIDE:
        return
    ws_settings = getattr(action.comment.post.asset.workspace, "settings", None)
    allowed = set(ws_settings.auto_approve_categories) & AUTO_APPROVE_SAFE_CATEGORIES if ws_settings else set()
    if t.category in allowed and t.confidence >= AUTO_APPROVE_MIN_CONFIDENCE:
        action.status = ActionStatus.APPROVED
        action.auto_approved = True
        action.approved_at = timezone.now()
        action.save()
        audit("action.auto_approved", workspace=action.comment.post.asset.workspace, actor_label="system",
              obj=action, category=t.category, confidence=t.confidence)


# --- Human decisions --------------------------------------------------------


def _require_approver(user, workspace) -> Membership:
    m = Membership.objects.filter(workspace=workspace, user=user).first()
    if not user.is_superuser and not (m and m.can_approve):
        raise PermissionDenied("You can't approve actions in this workspace.")
    return m


@transaction.atomic
def approve(action: Action, user, final_text: str = "") -> Action:
    ws = action.comment.post.asset.workspace
    _require_approver(user, ws)
    if action.status != ActionStatus.PENDING:
        raise ValueError(f"Action is {action.status}, not pending")
    if action.type == ActionType.REPLY:
        final_text = (final_text or (action.draft.text if action.draft else "")).strip()
        if not final_text:
            raise ValueError("A reply can't be empty")
        action.final_text = final_text
    action.status = ActionStatus.APPROVED
    action.approved_by = user
    action.approved_at = timezone.now()
    action.save()
    _clear_assignment(action.comment)
    audit("action.approved", workspace=ws, actor=user, obj=action, type=action.type,
          draft=action.draft.text if action.draft else "", final_text=action.final_text,
          edited=action.was_edited)
    if action.type == ActionType.REPLY:
        # Approved replies become examples for future drafts.
        ExampleReply.objects.create(workspace=ws, comment_text=action.comment.text, reply_text=action.final_text,
                                    language=action.comment.language, source="approved_in_app")
    return action


@transaction.atomic
def reject(action: Action, user, note: str = "") -> Action:
    ws = action.comment.post.asset.workspace
    _require_approver(user, ws)
    action.status = ActionStatus.REJECTED
    action.save()
    _clear_assignment(action.comment)
    audit("action.rejected", workspace=ws, actor=user, obj=action, note=note)
    return action


def _clear_assignment(comment: Comment) -> None:
    if comment.assigned_to_id:
        comment.assigned_to = None
        comment.assigned_at = None
        comment.save(update_fields=["assigned_to", "assigned_at"])


@transaction.atomic
def ask_to_approve(comment: Comment, user, to_user, note: str = "", text: str = "") -> Comment:
    """An editor (or anyone) hands a comment to a teammate who can approve. Their edit to the draft is kept."""
    ws = comment.post.asset.workspace
    m = Membership.objects.filter(workspace=ws, user=user).first()
    if not user.is_superuser and not (m and m.role != "viewer"):
        raise PermissionDenied("Viewers can't hand comments on.")
    target = Membership.objects.filter(workspace=ws, user=to_user).first()
    if not (target and target.can_approve):
        raise PermissionDenied("Pick someone on this client's team who can approve.")
    pending = comment.actions.filter(status=ActionStatus.PENDING).select_related("draft").first()
    text = (text or "").strip()
    if pending and pending.type == ActionType.REPLY and text and (not pending.draft or text != pending.draft.text.strip()):
        pending.draft = Draft.objects.create(comment=comment, text=text, model="human")
        pending.save(update_fields=["draft"])
    elif not pending and text:
        create_manual_action(comment, user, ActionType.REPLY, text)
    comment.assigned_to = to_user
    comment.assigned_by = user
    comment.assign_note = note.strip()[:1000]
    comment.assigned_at = timezone.now()
    comment.save(update_fields=["assigned_to", "assigned_by", "assign_note", "assigned_at"])
    audit("comment.assigned", workspace=ws, actor=user, obj=comment, to=to_user.get_username(), note=comment.assign_note)
    return comment


BATCH_VERBS = ("approve", "skip", "hide", "delete")


def batch_act(ws, user, comments, verb: str) -> dict:
    """Approve, skip, hide or delete several comments at once. A person approves the whole batch here;
    the worker then sends it to Meta at a steady pace. Returns what happened to each."""
    import uuid

    _require_approver(user, ws)
    if verb not in BATCH_VERBS:
        raise ValueError("Unknown batch action")
    batch = uuid.uuid4().hex[:12]
    done, skipped = [], []
    for c in comments:
        pending = next((a for a in c.actions.all() if a.status == ActionStatus.PENDING), None)
        try:
            with transaction.atomic():
                if verb == "approve":
                    if not pending:
                        skipped.append((c.pk, "nothing to approve"))
                        continue
                    action = approve(pending, user)
                elif verb == "skip":
                    if pending:
                        reject(pending, user, "skipped in a batch")
                    else:
                        skipped.append((c.pk, "nothing waiting"))
                        continue
                    action = pending
                else:
                    type_ = ActionType.HIDE if verb == "hide" else ActionType.DELETE
                    if verb == "hide" and c.state == CommentState.HIDDEN:
                        skipped.append((c.pk, "already hidden"))
                        continue
                    if c.state == CommentState.DELETED:
                        skipped.append((c.pk, "already deleted"))
                        continue
                    if pending and pending.type != type_:
                        reject(pending, user, f"replaced by {verb} in a batch")
                    action = pending if pending and pending.type == type_ else Action.objects.create(comment=c, type=type_)
                    approve(action, user)
                action.batch = batch
                action.save(update_fields=["batch"])
                done.append(c.pk)
        except (ValueError, PermissionDenied) as exc:
            skipped.append((c.pk, str(exc)))
    audit("batch.approved", workspace=ws, actor=user, verb=verb, batch=batch, count=len(done),
          skipped=len(skipped))
    return {"batch": batch, "done": done, "skipped": skipped}


@transaction.atomic
def create_manual_action(comment: Comment, user, type_: str, text: str = "") -> Action:
    """A person writes a reply or asks to hide on a comment the AI didn't suggest it for."""
    ws = comment.post.asset.workspace
    m = Membership.objects.filter(workspace=ws, user=user).first()
    if not user.is_superuser and not (m and m.role != "viewer"):
        raise PermissionDenied("Viewers can't propose actions.")
    draft = Draft.objects.create(comment=comment, text=text, model="human") if type_ == ActionType.REPLY else None
    action = Action.objects.create(comment=comment, type=type_, draft=draft)
    audit("action.proposed", workspace=ws, actor=user, obj=action, type=type_, text=text)
    return action


@transaction.atomic
def acknowledge_escalation(esc: Escalation, user) -> Escalation:
    ws = esc.comment.post.asset.workspace
    _require_approver(user, ws)
    if esc.status == "open":
        esc.status = "acknowledged"
        esc.acknowledged_by = user
        esc.acknowledged_at = timezone.now()
        if esc.assignee is None:
            esc.assignee = user
        esc.save()
        audit("escalation.acknowledged", workspace=ws, actor=user, obj=esc)
    return esc


@transaction.atomic
def reassign_escalation(esc: Escalation, user, new_assignee) -> Escalation:
    ws = esc.comment.post.asset.workspace
    _require_approver(user, ws)
    if not Membership.objects.filter(workspace=ws, user=new_assignee).exists():
        raise PermissionDenied("That person isn't a member of this workspace.")
    before = esc.assignee.get_username() if esc.assignee else ""
    esc.assignee = new_assignee
    esc.save(update_fields=["assignee"])
    audit("escalation.reassigned", workspace=ws, actor=user, obj=esc, before=before, after=new_assignee.get_username())
    transaction.on_commit(lambda: notify.escalation_assigned(esc, by=user))
    return esc


@transaction.atomic
def resolve_escalation(esc: Escalation, user, note: str) -> Escalation:
    ws = esc.comment.post.asset.workspace
    _require_approver(user, ws)
    esc.status = "resolved"
    esc.resolved_by = user
    esc.resolved_at = timezone.now()
    esc.resolution_note = note
    esc.save()
    audit("escalation.resolved", workspace=ws, actor=user, obj=esc, note=note)
    return esc


# --- Platform execution ---------------------------------------------------------


WAITING_GLOBAL = "Waiting: live actions are off"
WAITING_WORKSPACE = "Waiting: live actions are off for this workspace"


def execute_action(action: Action, client_factory=GraphClient) -> Action:
    """Send an approved action to Meta. Blocked while LIVE_ACTIONS_ENABLED is off."""
    if action.status != ActionStatus.APPROVED or action.type == ActionType.SKIP:
        return action
    comment = action.comment
    asset = comment.post.asset
    ws = asset.workspace
    if not settings.LIVE_ACTIONS_ENABLED or ws.slug not in settings.LIVE_WORKSPACES:
        waiting = WAITING_GLOBAL if not settings.LIVE_ACTIONS_ENABLED else WAITING_WORKSPACE
        if action.error != waiting:
            action.error = waiting
            action.save(update_fields=["error"])
        return action
    client = client_factory(asset.access_token or asset.connection.access_token, workspace=ws.slug)
    is_ig = asset.kind == AssetKind.INSTAGRAM_ACCOUNT

    try:
        if action.type == ActionType.REPLY:
            fn = client.ig_reply if is_ig else client.fb_reply
            result = fn(comment.external_id, action.final_text)
        elif action.type in (ActionType.HIDE, ActionType.UNHIDE):
            fn = client.ig_set_hidden if is_ig else client.fb_set_hidden
            result = fn(comment.external_id, action.type == ActionType.HIDE)
        elif action.type == ActionType.DELETE:
            result = client.delete_comment(comment.external_id)
        else:
            return action
    except LiveActionsDisabled:  # second line of defence inside the Graph client
        if action.error != WAITING_GLOBAL:
            action.error = WAITING_GLOBAL
            action.save(update_fields=["error"])
        return action
    except GraphError as exc:
        action.error = str(exc)[:2000]
        if exc.token_invalid:
            conn = asset.connection
            conn.status = ConnectionStatus.EXPIRED
            conn.last_error = str(exc)[:2000]
            conn.save(update_fields=["status", "last_error"])
            notify.connection_problem(conn, str(exc))
            action.save(update_fields=["error"])  # stays approved; retried after reconnect
        else:
            action.status = ActionStatus.FAILED
            action.save(update_fields=["status", "error"])
        audit("action.failed", workspace=ws, actor_label="system", obj=action, error=action.error)
        return action

    action.usage = getattr(client, "last_usage", 0)  # read by the worker to slow down
    action.status = ActionStatus.POSTED
    action.executed_at = timezone.now()
    action.platform_result_id = str(result.get("id", "")) if isinstance(result, dict) else ""
    action.error = ""
    action.save()
    if action.type == ActionType.HIDE:
        comment.state = CommentState.HIDDEN
        comment.save(update_fields=["state"])
    elif action.type == ActionType.UNHIDE:
        comment.state = CommentState.VISIBLE
        comment.save(update_fields=["state"])
    elif action.type == ActionType.DELETE:
        comment.state = CommentState.DELETED
        comment.save(update_fields=["state"])
    audit("action.executed", workspace=ws, actor_label="system", obj=action, type=action.type,
          platform_result_id=action.platform_result_id)
    return action
