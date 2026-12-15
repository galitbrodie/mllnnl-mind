"""The team-facing app: workspaces, inbox, approval queue, escalations, audit export."""

import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import pipeline
from .models import (
    Action, ActionStatus, ActionType, AuditEvent, Comment, Connection, Escalation, EscalationStatus, Membership, Role,
    Workspace,
)


def _membership(request, slug) -> tuple[Workspace, Membership | None]:
    ws = get_object_or_404(Workspace, slug=slug, is_active=True)
    m = Membership.objects.filter(workspace=ws, user=request.user).first()
    if not m and not request.user.is_superuser:
        raise Http404
    return ws, m


def _can_approve(request, m) -> bool:
    return request.user.is_superuser or bool(m and m.can_approve)


@login_required
def workspaces(request):
    qs = Workspace.objects.filter(is_active=True)
    if not request.user.is_superuser:
        qs = qs.filter(memberships__user=request.user)
    qs = qs.annotate(
        pending=Count("assets__posts__comments__actions",
                      filter=Q(assets__posts__comments__actions__status=ActionStatus.PENDING), distinct=True),
        open_escalations=Count("assets__posts__comments__escalations",
                               filter=Q(assets__posts__comments__escalations__status=EscalationStatus.OPEN), distinct=True),
    )
    broken = Connection.objects.filter(workspace__in=qs).exclude(status="active")
    if len(qs) == 1 and not broken:
        return redirect("inbox", slug=qs[0].slug)
    return render(request, "app/workspaces.html", {"workspaces": qs, "broken": broken})


TABS = {"todo": "To do", "done": "Done"}
# Older links and bookmarks used six tabs; they land on the closest of the two.
LEGACY_TABS = {"review": "todo", "escalated": "todo", "approved": "done", "left": "done", "all": "done"}
DONE_FILTERS = {"": "Everything", "replied": "Replied", "hidden": "Hidden", "left": "Left alone",
                "skipped": "Skipped", "escalations": "Escalations"}
OPEN_ESC = [EscalationStatus.OPEN, EscalationStatus.ACKNOWLEDGED]


@login_required
def inbox(request, slug):
    ws, m = _membership(request, slug)
    from . import inbox2
    if inbox2.wants_new_inbox(request):
        return inbox2.render_inbox(request, ws, m, _can_approve(request, m))
    tab = request.GET.get("tab", "todo")
    tab = LEGACY_TABS.get(tab, tab)
    if tab not in TABS:
        tab = "todo"
    base = (Comment.objects.filter(post__asset__workspace=ws, is_from_brand=False)
            .select_related("post", "post__asset")
            .prefetch_related("triages", "actions__draft", "actions__approved_by", "escalations__assignee",
                              "escalations__acknowledged_by"))
    platform = request.GET.get("platform", "")
    if platform in ("fb_page", "ig_account"):
        base = base.filter(post__asset__kind=platform)
    elif platform == "ads":
        base = base.filter(post__is_ad=True)
    else:
        platform = ""

    escalations, approvals, done = [], [], []
    show = request.GET.get("show", "")
    if show not in DONE_FILTERS:
        show = ""
    if tab == "todo":
        for c in base.filter(escalations__status__in=OPEN_ESC).distinct().order_by("commented_at")[:100]:
            esc = next((e for e in c.escalations.all() if e.status in OPEN_ESC), None)
            escalations.append({"c": c, "t": c.latest_triage, "esc": esc})
        for c in (base.filter(actions__status=ActionStatus.PENDING).exclude(escalations__status__in=OPEN_ESC)
                  .distinct().order_by("commented_at")[:200]):
            action = next((a for a in c.actions.all() if a.status == ActionStatus.PENDING), None)
            approvals.append({"c": c, "t": c.latest_triage, "a": action})
    else:
        q = Q(actions__status__in=[ActionStatus.APPROVED, ActionStatus.POSTED, ActionStatus.REJECTED,
                                   ActionStatus.FAILED]) | Q(escalations__status=EscalationStatus.RESOLVED) \
            | (Q(triages__decision="leave") & Q(actions__isnull=True))
        if show == "replied":
            q = Q(actions__type=ActionType.REPLY, actions__status__in=[ActionStatus.APPROVED, ActionStatus.POSTED])
        elif show == "hidden":
            q = Q(actions__type=ActionType.HIDE, actions__status__in=[ActionStatus.APPROVED, ActionStatus.POSTED])
        elif show == "left":
            q = Q(triages__decision="leave") & Q(actions__isnull=True)
        elif show == "skipped":
            q = Q(actions__status=ActionStatus.REJECTED)
        elif show == "escalations":
            q = Q(escalations__status=EscalationStatus.RESOLVED)
        for c in base.filter(q).exclude(actions__status=ActionStatus.PENDING).distinct().order_by("-commented_at")[:200]:
            last = max(c.actions.all(), key=lambda a: a.created_at, default=None)
            done.append({"c": c, "t": c.latest_triage, "a": last,
                         "esc": next((e for e in c.escalations.all()), None)})

    connections = list(Connection.objects.filter(workspace=ws))
    return render(request, "app/inbox.html", {
        "ws": ws, "m": m, "tab": tab, "tabs": TABS, "platform": platform, "show": show,
        "done_filters": DONE_FILTERS, "escalations": escalations, "approvals": approvals, "done": done,
        "todo_count": len(escalations) + len(approvals), "connections": connections,
        "has_assets": ws.assets.filter(is_active=True).exists(),
        "can_approve": _can_approve(request, m),
        "members": Membership.objects.filter(workspace=ws).select_related("user").order_by("user__username"),
        "next": request.get_full_path(),
    })


@login_required
def comment_detail(request, slug, pk):
    ws, m = _membership(request, slug)
    comment = get_object_or_404(
        Comment.objects.select_related("post", "post__asset", "parent"), pk=pk, post__asset__workspace=ws)
    events = AuditEvent.objects.filter(
        Q(object_type="Comment", object_id=str(comment.pk))
        | Q(object_type="Action", object_id__in=[str(a.pk) for a in comment.actions.all()])
        | Q(object_type="Escalation", object_id__in=[str(e.pk) for e in comment.escalations.all()])
    ).select_related("actor").order_by("at")
    return render(request, "app/comment.html", {
        "ws": ws, "m": m, "c": comment, "triage": comment.triages.order_by("-created_at").first(),
        "actions": comment.actions.select_related("draft", "approved_by").order_by("created_at"),
        "escalations": comment.escalations.select_related("assignee", "resolved_by"),
        "events": events, "can_approve": _can_approve(request, m),
        "members": Membership.objects.filter(workspace=ws).select_related("user").order_by("user__username"),
        "can_propose": request.user.is_superuser or bool(m and m.role != Role.VIEWER),
    })


def _action_for(request, slug, pk):
    ws, m = _membership(request, slug)
    action = get_object_or_404(Action, pk=pk, comment__post__asset__workspace=ws)
    return ws, action


def _back(ws, comment, request=None, ok=True, message=""):
    """Answer a fetch() from the inbox with JSON, otherwise go back where the person came from."""
    if request is not None and request.headers.get("X-Mind") == "1":
        return JsonResponse({"ok": ok, "message": message}, status=200 if ok else 400)
    nxt = request.POST.get("next", "") if request is not None else ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}) and nxt.startswith(f"/w/{ws.slug}/"):
        return redirect(nxt)
    return redirect("comment", slug=ws.slug, pk=comment.pk)


def _done(request, ws, comment, message):
    if request.headers.get("X-Mind") != "1":
        messages.success(request, message)
    return _back(ws, comment, request, True, message)


def _fail(request, ws, comment, message):
    if request.headers.get("X-Mind") != "1":
        messages.error(request, message)
    return _back(ws, comment, request, False, message)


def _approved_message(action) -> str:
    if action.type == ActionType.SKIP:
        return "Done."
    what = "Reply" if action.type == ActionType.REPLY else "Hide" if action.type == ActionType.HIDE else "Unhide"
    if not settings.LIVE_ACTIONS_ENABLED:
        return f"{what} approved. Test mode, so nothing posts."
    return f"{what} approved. It goes out within a minute."


@login_required
@require_POST
def action_approve(request, slug, pk):
    ws, action = _action_for(request, slug, pk)
    try:
        pipeline.approve(action, request.user, request.POST.get("final_text", ""))
    except (ValueError, PermissionDenied) as exc:
        return _fail(request, ws, action.comment, str(exc))
    return _done(request, ws, action.comment, _approved_message(action))


@login_required
@require_POST
def action_reject(request, slug, pk):
    ws, action = _action_for(request, slug, pk)
    try:
        pipeline.reject(action, request.user, request.POST.get("note", ""))
    except PermissionDenied as exc:
        return _fail(request, ws, action.comment, str(exc))
    return _done(request, ws, action.comment, "Skipped. Nothing will be posted.")


@login_required
@require_POST
def action_propose(request, slug, pk):
    ws, m = _membership(request, slug)
    comment = get_object_or_404(Comment, pk=pk, post__asset__workspace=ws)
    type_ = request.POST.get("type")
    text = request.POST.get("text", "").strip()
    if type_ not in (ActionType.REPLY, ActionType.HIDE, ActionType.UNHIDE) or (type_ == ActionType.REPLY and not text):
        messages.error(request, "Choose an action, and write the reply text for a reply.")
        return _back(ws, comment)
    try:
        pipeline.create_manual_action(comment, request.user, type_, text)
        messages.success(request, "Added to the approval queue.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return _back(ws, comment)


@login_required
@require_POST
def escalation_resolve(request, slug, pk):
    ws, m = _membership(request, slug)
    esc = get_object_or_404(Escalation, pk=pk, comment__post__asset__workspace=ws)
    try:
        pipeline.resolve_escalation(esc, request.user, request.POST.get("note", ""))
    except PermissionDenied as exc:
        return _fail(request, ws, esc.comment, str(exc))
    return _done(request, ws, esc.comment, "Escalation closed.")


@login_required
@require_POST
def escalation_acknowledge(request, slug, pk):
    ws, m = _membership(request, slug)
    esc = get_object_or_404(Escalation, pk=pk, comment__post__asset__workspace=ws)
    try:
        pipeline.acknowledge_escalation(esc, request.user)
    except PermissionDenied as exc:
        return _fail(request, ws, esc.comment, str(exc))
    return _done(request, ws, esc.comment, "It's yours. Reminders continue until you close it.")


@login_required
@require_POST
def escalation_reassign(request, slug, pk):
    ws, m = _membership(request, slug)
    esc = get_object_or_404(Escalation, pk=pk, comment__post__asset__workspace=ws)
    member = Membership.objects.filter(workspace=ws, pk=request.POST.get("member")).select_related("user").first()
    if not member:
        return _fail(request, ws, esc.comment, "Pick someone from this client's team.")
    try:
        pipeline.reassign_escalation(esc, request.user, member.user)
    except PermissionDenied as exc:
        return _fail(request, ws, esc.comment, str(exc))
    name = member.user.get_full_name() or member.user.get_username()
    return _done(request, ws, esc.comment, f"Passed to {name}. They've been emailed.")


@login_required
def audit_export(request, slug):
    ws, m = _membership(request, slug)
    if not _can_approve(request, m):
        raise PermissionDenied
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{ws.slug}-audit-{timezone.localdate()}.csv"'
    resp.write("﻿")  # so Excel reads Hebrew correctly
    w = csv.writer(resp)
    w.writerow(["time (ET)", "event", "who", "object", "object id", "details"])
    for e in AuditEvent.objects.filter(workspace=ws).select_related("actor").order_by("at").iterator():
        who = e.actor.get_username() if e.actor else e.actor_label
        details = "; ".join(f"{k}={v}" for k, v in e.data.items())
        w.writerow([timezone.localtime(e.at).strftime("%Y-%m-%d %H:%M:%S"), e.event, who, e.object_type, e.object_id, details])
    return resp
