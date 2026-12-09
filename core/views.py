"""The team-facing app: workspaces, inbox, approval queue, escalations, audit export."""

import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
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
    return render(request, "app/workspaces.html", {"workspaces": qs, "broken": broken})


TABS = {
    "review": "Needs approval",
    "escalated": "Escalated",
    "approved": "Approved, not sent",
    "left": "Left alone",
    "done": "Done",
    "all": "All",
}


@login_required
def inbox(request, slug):
    ws, m = _membership(request, slug)
    tab = request.GET.get("tab", "review")
    if tab not in TABS:
        tab = "review"
    comments = (Comment.objects.filter(post__asset__workspace=ws, is_from_brand=False)
                .select_related("post", "post__asset").prefetch_related("triages", "actions", "escalations"))
    if tab == "review":
        comments = comments.filter(actions__status=ActionStatus.PENDING)
    elif tab == "escalated":
        comments = comments.filter(escalations__status__in=[EscalationStatus.OPEN, EscalationStatus.ACKNOWLEDGED])
    elif tab == "approved":
        comments = comments.filter(actions__status=ActionStatus.APPROVED)
    elif tab == "left":
        comments = comments.filter(triages__decision="leave").exclude(actions__isnull=False)
    elif tab == "done":
        comments = comments.filter(actions__status__in=[ActionStatus.POSTED, ActionStatus.REJECTED])

    platform = request.GET.get("platform")
    if platform in ("fb_page", "ig_account"):
        comments = comments.filter(post__asset__kind=platform)
    if request.GET.get("ads") == "1":
        comments = comments.filter(post__is_ad=True)

    comments = comments.distinct().order_by("commented_at" if tab == "escalated" else "-commented_at")[:200]
    connections = Connection.objects.filter(workspace=ws)
    return render(request, "app/inbox.html", {
        "ws": ws, "m": m, "tab": tab, "tabs": TABS, "comments": comments, "connections": connections,
        "platform": platform or "", "ads": request.GET.get("ads") == "1",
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


def _back(ws, comment):
    return redirect("comment", slug=ws.slug, pk=comment.pk)


@login_required
@require_POST
def action_approve(request, slug, pk):
    ws, action = _action_for(request, slug, pk)
    try:
        pipeline.approve(action, request.user, request.POST.get("final_text", ""))
        messages.success(request, "Approved. It will be sent by the worker." if action.type != ActionType.SKIP else "Approved.")
    except (ValueError, PermissionDenied) as exc:
        messages.error(request, str(exc))
    return _back(ws, action.comment)


@login_required
@require_POST
def action_reject(request, slug, pk):
    ws, action = _action_for(request, slug, pk)
    try:
        pipeline.reject(action, request.user, request.POST.get("note", ""))
        messages.success(request, "Rejected. Nothing will be posted.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return _back(ws, action.comment)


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
        messages.success(request, "Escalation resolved.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return _back(ws, esc.comment)


@login_required
@require_POST
def escalation_acknowledge(request, slug, pk):
    ws, m = _membership(request, slug)
    esc = get_object_or_404(Escalation, pk=pk, comment__post__asset__workspace=ws)
    try:
        pipeline.acknowledge_escalation(esc, request.user)
        messages.success(request, "Marked as yours. Reminders continue until it's resolved.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return _back(ws, esc.comment)


@login_required
@require_POST
def escalation_reassign(request, slug, pk):
    ws, m = _membership(request, slug)
    esc = get_object_or_404(Escalation, pk=pk, comment__post__asset__workspace=ws)
    member = Membership.objects.filter(workspace=ws, pk=request.POST.get("member")).select_related("user").first()
    if not member:
        messages.error(request, "Pick someone from this workspace.")
        return _back(ws, esc.comment)
    try:
        pipeline.reassign_escalation(esc, request.user, member.user)
        messages.success(request, f"Reassigned to {member.user.get_username()}. They've been emailed.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return _back(ws, esc.comment)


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
