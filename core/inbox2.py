"""The two-pane inbox (mockup B, with C's tick-and-act bar and D's hand-off), behind a switch.

One list on the left, one comment open on the right. A filled dot means it needs a person;
an outlined dot means it's waiting on someone. There's one idea of "assigned": a teammate asked
to approve it, and an escalation is the urgent version.
"""

from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import pipeline
from .models import (
    Action, ActionStatus, ActionType, Comment, CommentState, Connection, ConnectionStatus, EscalationStatus,
    Membership, Role, audit,
)

OPEN_ESC = [EscalationStatus.OPEN, EscalationStatus.ACKNOWLEDGED]
AWAY_AFTER = timedelta(hours=4)   # an assigned comment untouched this long shows as "waiting a while"
LOW_CONFIDENCE = 0.8              # below this, show why the AI chose what it did
TABS = {"todo": "To do", "mine": "Waiting on me", "done": "Done"}


def wants_new_inbox(request) -> bool:
    choice = request.GET.get("inbox")
    if choice in ("new", "classic"):
        request.session["inbox"] = choice
    choice = request.session.get("inbox")
    if choice:
        return choice == "new"
    users = settings.NEW_INBOX_USERS
    return "*" in users or request.user.get_username() in users


def _row(c, me):
    pending = next((a for a in c.actions.all() if a.status == ActionStatus.PENDING), None)
    failed = next((a for a in c.actions.all() if a.status == ActionStatus.FAILED), None)
    esc = next((e for e in c.escalations.all() if e.status in OPEN_ESC), None)
    t = c.latest_triage
    now = timezone.now()
    if esc:
        kind, owner, since = "urgent", esc.assignee, esc.created_at
    elif failed:
        kind, owner, since = "failed", None, failed.updated_at
    elif c.assigned_to_id:
        kind, owner, since = "asked", c.assigned_to, c.assigned_at
    else:
        kind, owner, since = "queue", None, c.commented_at
    mine = owner is not None and owner.pk == me.pk
    waiting_on_other = owner is not None and not mine and kind in ("asked", "urgent") \
        and not (kind == "urgent" and esc.status == EscalationStatus.OPEN and esc.assignee_id is None)
    return {
        "c": c, "t": t, "a": pending or failed, "pending": pending, "failed": failed, "esc": esc, "kind": kind,
        "owner": owner, "mine": mine, "since": since,
        "away": waiting_on_other and since and now - since > AWAY_AFTER,
        "dot": "outline" if waiting_on_other else "filled",
        "low": t is not None and t.confidence is not None and t.confidence < LOW_CONFIDENCE,
    }


GROUPS = [
    ("urgent", "Needs a person now"),
    ("failed", "Didn't go through"),
    ("asked", "Asked to approve"),
    ("reply", "Replies"),
    ("hide", "To hide"),
    ("other", "Other"),
]


def _group(r):
    if r["kind"] in ("urgent", "failed", "asked"):
        return r["kind"]
    a = r["pending"]
    return a.type if a and a.type in ("reply", "hide") else "other"


def _rows(ws, me, tab, platform):
    base = (Comment.objects.filter(post__asset__workspace=ws, is_from_brand=False)
            .select_related("post", "post__asset", "assigned_to", "assigned_by", "parent")
            .prefetch_related("triages", "actions__draft", "actions__approved_by", "escalations__assignee"))
    if platform in ("fb_page", "ig_account"):
        base = base.filter(post__asset__kind=platform)
    if tab == "done":
        q = (Q(actions__status__in=[ActionStatus.APPROVED, ActionStatus.POSTED, ActionStatus.REJECTED])
             | Q(escalations__status=EscalationStatus.RESOLVED) | (Q(triages__decision="leave") & Q(actions__isnull=True)))
        qs = (base.filter(q).exclude(actions__status__in=[ActionStatus.PENDING, ActionStatus.FAILED])
              .exclude(escalations__status__in=OPEN_ESC).distinct().order_by("-commented_at")[:150])
        rows = []
        for c in qs:
            last = max(c.actions.all(), key=lambda a: a.updated_at, default=None)
            rows.append({"c": c, "t": c.latest_triage, "a": last, "kind": "done", "dot": "none",
                         "esc": next(iter(c.escalations.all()), None), "group": "done"})
        return rows
    qs = (base.filter(Q(actions__status__in=[ActionStatus.PENDING, ActionStatus.FAILED])
                      | Q(escalations__status__in=OPEN_ESC))
          .distinct().order_by("commented_at")[:300])
    rows = [_row(c, me) for c in qs]
    if tab == "mine":
        rows = [r for r in rows if r["mine"]]
    for r in rows:
        r["group"] = _group(r)
    order = {g: i for i, (g, _) in enumerate(GROUPS)}
    rows.sort(key=lambda r: (order[r["group"]], r["since"] or r["c"].commented_at))
    return rows


def _counts(ws, me):
    open_q = Q(actions__status__in=[ActionStatus.PENDING, ActionStatus.FAILED]) | Q(escalations__status__in=OPEN_ESC)
    todo = Comment.objects.filter(open_q, post__asset__workspace=ws, is_from_brand=False).distinct()
    mine = todo.filter(Q(assigned_to=me) | Q(escalations__status__in=OPEN_ESC, escalations__assignee=me)).distinct()
    return {"todo": todo.count(), "mine": mine.count()}


def _detail_ctx(ws, m, me, c, can_approve):
    r = _row(c, me)
    replies = list(c.replies.order_by("commented_at")[:20])
    sending = Action.objects.filter(comment=c, status=ActionStatus.APPROVED).first()
    approvers = [x for x in Membership.objects.filter(workspace=ws).select_related("user").order_by("user__username")
                 if x.can_approve and x.user_id != me.pk]
    return {
        "r": r, "c": c, "replies": replies, "sending": sending, "approvers": approvers,
        "members": Membership.objects.filter(workspace=ws).select_related("user").order_by("user__username"),
        "can_approve": can_approve, "is_editor": not can_approve and bool(m and m.role == Role.EDITOR),
        "is_admin": me.is_superuser or bool(m and m.role == Role.ADMIN), "ws": ws,
        "live": settings.LIVE_ACTIONS_ENABLED and ws.slug in settings.LIVE_WORKSPACES,
    }


def render_inbox(request, ws, m, can_approve):
    me = request.user
    tab = request.GET.get("tab", "todo")
    tab = tab if tab in TABS else "todo"
    platform = request.GET.get("platform", "")
    rows = _rows(ws, me, tab, platform)
    sel_pk = request.GET.get("c")
    sel = next((r for r in rows if str(r["c"].pk) == sel_pk), None) or (rows[0] if rows else None)
    if sel_pk and not sel:
        c = Comment.objects.filter(pk=sel_pk, post__asset__workspace=ws).first()
        sel = {"c": c} if c else None
    groups = []
    for key, label in GROUPS + [("done", "Done")]:
        items = [r for r in rows if r["group"] == key]
        if items:
            groups.append({"key": key, "label": label, "rows": items})
    in_flight = (Action.objects.filter(comment__post__asset__workspace=ws, status=ActionStatus.APPROVED)
                 .exclude(batch="").exclude(type=ActionType.SKIP))
    ctx = {
        "ws": ws, "m": m, "tab": tab, "tabs": TABS, "groups": groups, "rows": rows, "platform": platform,
        "counts": _counts(ws, me), "can_approve": can_approve,
        "expired": Connection.objects.filter(workspace=ws, status=ConnectionStatus.EXPIRED),
        "in_flight": in_flight.count(), "pace": 2,
        "live": settings.LIVE_ACTIONS_ENABLED and ws.slug in settings.LIVE_WORKSPACES,
        "has_assets": ws.assets.filter(is_active=True).exists(),
        "opened": request.GET.get("open") == "1",
    }
    if sel:
        ctx.update(_detail_ctx(ws, m, me, sel["c"], can_approve))
        ctx["r_sel_pk"] = sel["c"].pk
    return render(request, "app/inbox2.html", ctx)


# --- the pieces the page fetches --------------------------------------------------


def _ws_member(request, slug):
    from .views import _can_approve, _membership
    ws, m = _membership(request, slug)
    return ws, m, _can_approve(request, m)


@login_required
def detail(request, slug, pk):
    ws, m, can_approve = _ws_member(request, slug)
    c = get_object_or_404(Comment.objects.select_related("post", "post__asset", "parent", "assigned_to", "assigned_by")
                          .prefetch_related("triages", "actions__draft", "escalations__assignee"),
                          pk=pk, post__asset__workspace=ws)
    return render(request, "app/_inbox2_detail.html", _detail_ctx(ws, m, request.user, c, can_approve))


@login_required
@require_POST
def batch(request, slug):
    ws, m, can_approve = _ws_member(request, slug)
    verb = request.POST.get("verb", "")
    ids = [i for i in request.POST.getlist("ids") if i.isdigit()][:200]
    if not can_approve:
        return JsonResponse({"ok": False, "message": "Only approvers can act on several at once."}, status=403)
    if verb == "delete" and request.POST.get("confirm") != "delete":
        return JsonResponse({"ok": False, "message": "Deleting needs the confirmation step."}, status=400)
    comments = (Comment.objects.filter(pk__in=ids, post__asset__workspace=ws)
                .select_related("post", "post__asset").prefetch_related("actions__draft"))
    try:
        result = pipeline.batch_act(ws, request.user, list(comments), verb)
    except (ValueError, PermissionDenied) as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)
    n, s = len(result["done"]), len(result["skipped"])
    word = {"approve": "approved", "skip": "skipped", "hide": "set to hide", "delete": "set to delete"}[verb]
    msg = f"{n} {word}."
    if verb != "skip" and n:
        live = settings.LIVE_ACTIONS_ENABLED and ws.slug in settings.LIVE_WORKSPACES
        msg += f" Sending one every 2 seconds, about {max(1, n * 2)}s." if live else " Test mode, so nothing is sent."
    if s:
        msg += f" {s} left as they were ({result['skipped'][0][1]}{'…' if s > 1 else ''})."
    return JsonResponse({"ok": True, "message": msg, **result})


@login_required
@require_POST
def assign(request, slug, pk):
    ws, m, can_approve = _ws_member(request, slug)
    c = get_object_or_404(Comment, pk=pk, post__asset__workspace=ws)
    to = Membership.objects.filter(workspace=ws, pk=request.POST.get("member")).select_related("user").first()
    if not to:
        return JsonResponse({"ok": False, "message": "Pick someone to approve it."}, status=400)
    try:
        pipeline.ask_to_approve(c, request.user, to.user, request.POST.get("note", ""), request.POST.get("final_text", ""))
    except PermissionDenied as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=403)
    name = to.user.get_full_name() or to.user.get_username()
    return JsonResponse({"ok": True, "message": f"Sent to {name} to approve."})


@login_required
@require_POST
def retry(request, slug, pk):
    ws, m, can_approve = _ws_member(request, slug)
    action = get_object_or_404(Action, pk=pk, comment__post__asset__workspace=ws, status=ActionStatus.FAILED)
    if not can_approve:
        return JsonResponse({"ok": False, "message": "Only approvers can send it again."}, status=403)
    action.status, action.error = ActionStatus.APPROVED, ""
    action.save(update_fields=["status", "error"])
    audit("action.retried", workspace=ws, actor=request.user, obj=action)
    return JsonResponse({"ok": True, "message": "Trying again."})


def short_age(when) -> str:
    if not when:
        return ""
    secs = (timezone.now() - when).total_seconds()
    if secs < 60:
        return "now"
    if secs < 3600:
        return f"{int(secs // 60)}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    if secs < 7 * 86400:
        return f"{int(secs // 86400)}d"
    return timezone.localtime(when).strftime("%b %-d")


__all__ = ["wants_new_inbox", "render_inbox", "detail", "batch", "assign", "retry", "short_age", "CommentState"]
