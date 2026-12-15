from django.conf import settings


def site(request):
    return {
        "PRIVACY_CONTACT_EMAIL": settings.PRIVACY_CONTACT_EMAIL,
        "RETENTION_DAYS": settings.COMMENTER_DATA_RETENTION_DAYS,
        "POLICY_UPDATED": "December 8, 2026",
        "LIVE_ACTIONS_ENABLED": settings.LIVE_ACTIONS_ENABLED,
        "POLICY_DRAFT": settings.POLICY_DRAFT,
        "GOOGLE_SIGNIN": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
    }


def rail(request):
    """The left rail: which client you're in, its open counts, and the other clients you can switch to."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    from .models import ActionStatus, Action, Connection, Escalation, EscalationStatus, Membership, Workspace

    qs = Workspace.objects.filter(is_active=True).order_by("name")
    if not user.is_superuser:
        qs = qs.filter(memberships__user=user)
    workspaces = list(qs)
    match = getattr(request, "resolver_match", None)
    slug = match.kwargs.get("slug") if match else None
    ws = next((w for w in workspaces if w.slug == slug), None)
    ctx = {"rail_workspaces": workspaces, "rail_ws": ws}
    if ws:
        m = Membership.objects.filter(workspace=ws, user=user).first()
        escalated = Escalation.objects.filter(
            comment__post__asset__workspace=ws,
            status__in=[EscalationStatus.OPEN, EscalationStatus.ACKNOWLEDGED]).count()
        pending = Action.objects.filter(comment__post__asset__workspace=ws, status=ActionStatus.PENDING).count()
        name = match.url_name or ""
        ctx.update({
            "rail_todo": pending + escalated,
            "rail_escalated": escalated,
            "rail_can_manage": user.is_superuser or bool(m and m.can_approve),
            "rail_is_admin": user.is_superuser or bool(m and m.role == "admin"),
            "rail_broken": Connection.objects.filter(workspace=ws).exclude(status="active").exists(),
            "rail_on": "connect" if name.startswith("connect") or name == "live_comments_on"
            else "rules" if name in ("workspace_settings",)
            else "accuracy" if name.startswith("accuracy") else "inbox",
        })
    return ctx
