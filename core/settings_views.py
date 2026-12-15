"""Workspace rules and settings: plain-English rules, escalation topics and contacts,
reminders, the (locked-down) auto-approve option, and a rule tester."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from django.conf import settings as dj_settings

from meta.graph import GraphClient, GraphError, LiveActionsDisabled, inbox_allowed

from . import ai
from . import connect as connect_lib
from .models import (
    Asset, AssetKind, Comment, EscalationTopic, Membership, Post, Role, Rule, WorkspaceSettings, audit,
)
from .pipeline import AUTO_APPROVE_SAFE_CATEGORIES
from .views import _membership


def _require_admin(request, m):
    if not (request.user.is_superuser or (m and m.role == Role.ADMIN)):
        raise PermissionDenied("Only workspace admins can change rules and settings.")


def _can_view(request, m):
    return request.user.is_superuser or (m and m.role in (Role.ADMIN, Role.APPROVER))


@login_required
def workspace_settings(request, slug, test_result=None, test_text=""):
    ws, m = _membership(request, slug)
    if not _can_view(request, m):
        raise PermissionDenied
    return render(request, "app/settings.html", {
        "ws": ws, "m": m,
        "is_admin": request.user.is_superuser or (m and m.role == Role.ADMIN),
        "rules": Rule.objects.filter(workspace=ws).order_by("-is_active", "order", "id"),
        "global_topics": EscalationTopic.objects.filter(workspace__isnull=True).order_by("name"),
        "topics": EscalationTopic.objects.filter(workspace=ws).order_by("name"),
        "members": Membership.objects.filter(workspace=ws).select_related("user").order_by("user__username"),
        "s": WorkspaceSettings.for_workspace(ws),
        "safe_categories": sorted(AUTO_APPROVE_SAFE_CATEGORIES),
        "test_result": test_result, "test_text": test_text,
    })


def _back(ws, anchor=""):
    return redirect(f"/w/{ws.slug}/settings/{anchor}")


# --- Rules -------------------------------------------------------------------


@login_required
@require_POST
def rule_add(request, slug):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    text = request.POST.get("text", "").strip()
    if not text:
        messages.error(request, "Write the rule first.")
        return _back(ws, "#rules")
    last = Rule.objects.filter(workspace=ws).order_by("-order").first()
    rule = Rule.objects.create(workspace=ws, text=text[:2000], order=(last.order + 1) if last else 1)
    audit("rule.added", workspace=ws, actor=request.user, obj=rule, text=rule.text)
    messages.success(request, "Rule added. It applies to the next comment triaged.")
    return _back(ws, "#rules")


@login_required
@require_POST
def rule_update(request, slug, pk):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    rule = get_object_or_404(Rule, pk=pk, workspace=ws)
    op = request.POST.get("op")
    with transaction.atomic():
        if op == "edit":
            new = request.POST.get("text", "").strip()
            if not new:
                messages.error(request, "A rule can't be empty. Turn it off instead.")
                return _back(ws, "#rules")
            audit("rule.edited", workspace=ws, actor=request.user, obj=rule, before=rule.text, after=new)
            rule.text = new[:2000]
            rule.save()
        elif op == "toggle":
            rule.is_active = not rule.is_active
            rule.save()
            audit("rule.turned_on" if rule.is_active else "rule.turned_off", workspace=ws, actor=request.user,
                  obj=rule, text=rule.text)
        elif op in ("up", "down"):
            siblings = list(Rule.objects.filter(workspace=ws, is_active=True).order_by("order", "id"))
            if rule in siblings:
                i = siblings.index(rule)
                j = i - 1 if op == "up" else i + 1
                if 0 <= j < len(siblings):
                    siblings[i], siblings[j] = siblings[j], siblings[i]
                    for n, r in enumerate(siblings, 1):
                        if r.order != n:
                            r.order = n
                            r.save(update_fields=["order"])
                    audit("rule.reordered", workspace=ws, actor=request.user, obj=rule, direction=op)
    return _back(ws, "#rules")


@login_required
@require_POST
def rule_test(request, slug):
    """Run the current rules on a sample comment without saving the comment or acting on it."""
    ws, m = _membership(request, slug)
    if not _can_view(request, m):
        raise PermissionDenied
    text = request.POST.get("text", "").strip()
    if not text:
        messages.error(request, "Paste a sample comment to test.")
        return _back(ws, "#test")
    kind = request.POST.get("platform") if request.POST.get("platform") in (AssetKind.FACEBOOK_PAGE, AssetKind.INSTAGRAM_ACCOUNT) else AssetKind.FACEBOOK_PAGE
    asset = Asset.objects.filter(workspace=ws, kind=kind).first() or Asset(workspace=ws, kind=kind, name=ws.name)
    post = Post(asset=asset, is_ad=request.POST.get("is_ad") == "1", caption=request.POST.get("caption", "")[:1500])
    comment = Comment(post=post, text=text[:5000])
    try:
        result = ai.triage(comment)
    except Exception as exc:  # show the problem instead of a 500
        messages.error(request, f"The test couldn't run: {exc}")
        return _back(ws, "#test")
    audit("rules.tested", workspace=ws, actor=request.user, decision=result.decision, category=result.category,
          rules_applied=[r["id"] for r in result.rules_applied])
    return workspace_settings(request, slug, test_result=result, test_text=text)


# --- Escalation topics and contacts --------------------------------------------


@login_required
@require_POST
def topic_add(request, slug):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    name = request.POST.get("name", "").strip()
    if name:
        t = EscalationTopic.objects.create(workspace=ws, name=name[:200],
                                           description=request.POST.get("description", "").strip())
        audit("escalation_topic.added", workspace=ws, actor=request.user, obj=t, name=t.name)
    return _back(ws, "#topics")


@login_required
@require_POST
def topic_remove(request, slug, pk):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    t = get_object_or_404(EscalationTopic, pk=pk, workspace=ws)  # global topics can't be removed here
    audit("escalation_topic.removed", workspace=ws, actor=request.user, name=t.name)
    t.delete()
    return _back(ws, "#topics")


@login_required
@require_POST
def member_escalations(request, slug, pk):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    member = get_object_or_404(Membership, pk=pk, workspace=ws)
    member.receives_escalations = not member.receives_escalations
    member.save(update_fields=["receives_escalations"])
    audit("escalation_contact.changed", workspace=ws, actor=request.user, obj=member,
          user=member.user.get_username(), receives=member.receives_escalations)
    return _back(ws, "#contacts")


# --- Settings ------------------------------------------------------------------


@login_required
@require_POST
def settings_save(request, slug):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    s = WorkspaceSettings.for_workspace(ws)
    before = {"auto_approve_categories": list(s.auto_approve_categories),
              "escalation_reminder_hours": s.escalation_reminder_hours}
    try:
        hours = max(0, min(168, int(request.POST.get("escalation_reminder_hours", s.escalation_reminder_hours))))
    except ValueError:
        hours = s.escalation_reminder_hours
    s.escalation_reminder_hours = hours
    s.auto_approve_categories = sorted(set(request.POST.getlist("auto_approve")) & AUTO_APPROVE_SAFE_CATEGORIES)
    s.save()
    audit("settings.changed", workspace=ws, actor=request.user, obj=s, before=before,
          after={"auto_approve_categories": s.auto_approve_categories, "escalation_reminder_hours": hours})
    messages.success(request, "Settings saved.")
    return _back(ws, "#settings")


# --- Connect Pages ---------------------------------------------------------------

GRAPH = GraphClient  # tests swap this for a fake


@login_required
def connect_screen(request, slug):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    token = dj_settings.META_SYSTEM_USER_TOKEN
    if request.method == "POST":
        try:
            connect_lib.connect_pages(ws, token, request.POST.getlist("page"), actor=request.user,
                                      client_factory=GRAPH)
            messages.success(request, "Connected. Live comments stay off until you turn them on below.")
        except connect_lib.ConnectError as exc:
            messages.error(request, str(exc))
        except GraphError as exc:
            messages.error(request, f"Meta returned an error: {exc}")
        return redirect(f"/w/{ws.slug}/settings/connect/")

    pages, error = [], ""
    if not token:
        error = "No system user token is set (META_SYSTEM_USER_TOKEN). Add it to the environment, then reload."
    else:
        try:
            pages = connect_lib.available_pages(token, GRAPH)
        except GraphError as exc:
            error = f"Meta returned an error: {exc}"
    connected = {a.external_id: a for a in Asset.objects.filter(is_active=True).select_related("workspace")}
    for p in pages:
        p["asset"] = connected.get(p["id"])
        ig = p.get("instagram_business_account")
        p["ig_asset"] = connected.get(ig["id"]) if ig else None
    return render(request, "app/connect.html", {
        "ws": ws, "pages": pages, "error": error, "has_open": any(not p["asset"] for p in pages),
        "assets": Asset.objects.filter(workspace=ws, is_active=True).order_by("kind", "name"),
        "live_allowed": dj_settings.LIVE_ACTIONS_ENABLED and ws.slug in dj_settings.LIVE_WORKSPACES,
        "inbox_allowed": inbox_allowed(ws.slug),
    })


@login_required
@require_POST
def live_comments_on(request, slug):
    ws, m = _membership(request, slug)
    _require_admin(request, m)
    try:
        names = connect_lib.turn_on_live_comments(ws, actor=request.user, client_factory=GRAPH)
        messages.success(request, "Live comments on for " + (", ".join(names) or "no Pages"))
    except LiveActionsDisabled:
        messages.error(request, "Comments aren't switched on for this workspace, so Meta wasn't contacted. "
                                "Add it to INBOX_WORKSPACES first.")
    except GraphError as exc:
        messages.error(request, f"Meta returned an error: {exc}")
    return redirect(f"/w/{ws.slug}/settings/connect/")


# --- AI accuracy check -------------------------------------------------------------


@login_required
def accuracy_view(request, slug, pk=None):
    from . import accuracy
    from .models import AccuracyRun

    ws, m = _membership(request, slug)
    _require_admin(request, m)
    runs = AccuracyRun.objects.filter(workspace=ws)
    run = get_object_or_404(runs, pk=pk) if pk else runs.first()
    if run and request.method == "POST":
        labels = {k[6:]: v for k, v in request.POST.items() if k.startswith("label_")}
        for item in run.items:
            if item["id"] in labels and labels[item["id"]] in ("",) + tuple(accuracy.LABELS):
                item["label"] = labels[item["id"]]
        run.summary = accuracy.summarize(run.items)
        run.save(update_fields=["items", "summary", "updated_at"])
        audit("accuracy.labelled", workspace=ws, actor=request.user, obj=run,
              labelled=sum(1 for i in run.items if i.get("label")))
        messages.success(request, "Saved. The numbers below now include your answers.")
        return redirect("accuracy_run", slug=ws.slug, pk=run.pk)
    return render(request, "app/accuracy.html", {
        "ws": ws, "m": m, "run": run, "runs": runs[:10], "labels": accuracy.LABELS,
    })
