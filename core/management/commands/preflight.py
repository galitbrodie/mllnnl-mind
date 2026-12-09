"""Check everything a workspace needs before live actions are turned on. Changes nothing.

    manage.py preflight --workspace mllnnl-test

Exits non-zero if anything FAILs. Also enforces the deploy window: on a weekday, nothing
goes live before 6:00 pm ET. --urgent-fix skips the window for something actively broken
or losing data (tell Galit when you use it).
"""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import (
    Asset, Connection, ConnectionStatus, GuardrailDoc, Membership, Role, Workspace,
)

ET = ZoneInfo("America/New_York")


def in_deploy_window(now: datetime | None = None) -> bool:
    """Weekends any time; weekdays from 6:00 pm ET to midnight."""
    now = (now or datetime.now(ET)).astimezone(ET)
    return now.weekday() >= 5 or now.hour >= 18


class Command(BaseCommand):
    help = "Check a workspace is ready for live actions. Changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--urgent-fix", action="store_true",
                            help="Skip the deploy-window check for something actively broken or losing data")

    def handle(self, *args, workspace, urgent_fix, **opts):
        results = []

        def check(ok, label, detail="", warn=False):
            results.append(("PASS" if ok else ("WARN" if warn else "FAIL"), label, detail))

        # Deploy window
        now = datetime.now(ET)
        check(in_deploy_window(now) or urgent_fix, "Deploy window",
              f"{now:%a %-I:%M %p} ET" + (" (urgent fix: window skipped)" if urgent_fix and not in_deploy_window(now)
                                         else "" if in_deploy_window(now) else ": weekdays only after 6:00 pm ET"))

        # Platform settings
        check(not settings.DEBUG, "DEBUG is off")
        check(bool(os.environ.get("SECRET_KEY")), "SECRET_KEY is set")
        check(bool(os.environ.get("TOKEN_ENCRYPTION_KEYS")), "TOKEN_ENCRYPTION_KEYS is set")
        for name in ("META_APP_ID", "META_APP_SECRET", "META_WEBHOOK_VERIFY_TOKEN"):
            check(bool(getattr(settings, name, "")), f"{name} is set")
        check(bool(os.environ.get("ANTHROPIC_API_KEY")), "ANTHROPIC_API_KEY is set")
        base = settings.PUBLIC_BASE_URL
        check(base.startswith("https://") and "localhost" not in base, "PUBLIC_BASE_URL is a public https address", base)
        check("smtp" in settings.EMAIL_BACKEND and bool(settings.EMAIL_HOST), "Email is sent by SMTP",
              settings.EMAIL_BACKEND.rsplit(".", 1)[-1])
        check(bool(settings.OPS_EMAILS), "OPS_EMAILS has at least one address")

        # Live switches
        check(True, "LIVE_ACTIONS_ENABLED", "on" if settings.LIVE_ACTIONS_ENABLED else "off (approved actions wait)")
        others = [s for s in settings.LIVE_WORKSPACES if s != workspace]
        live_detail = ", ".join(settings.LIVE_WORKSPACES) or "none"
        check(not others, "No other workspace is live", f"live: {live_detail}", warn=True)
        check(workspace in settings.LIVE_WORKSPACES, f"{workspace} is in LIVE_WORKSPACES", warn=True)

        # Workspace
        ws = Workspace.objects.filter(slug=workspace, is_active=True).first()
        if not ws:
            raise CommandError(f"No active workspace '{workspace}'. Run setup_workspace first.")
        conns = Connection.objects.filter(workspace=ws)
        check(conns.filter(status=ConnectionStatus.ACTIVE).exists(), "Meta connection is active",
              ", ".join(f"{c.label}: {c.status}" for c in conns) or "none: run connect_meta")
        assets = Asset.objects.filter(workspace=ws, is_active=True)
        check(assets.exists(), "Page / Instagram account connected", ", ".join(a.name for a in assets) or "none")
        check(all(a.webhooks_subscribed for a in assets.filter(kind="fb_page")) and assets.exists(),
              "Page webhooks subscribed", "run subscribe_webhooks once live is on", warn=True)
        members = Membership.objects.filter(workspace=ws).select_related("user")
        check(members.filter(role__in=[Role.ADMIN, Role.APPROVER]).exists(), "Someone can approve")
        esc = [m.user.email for m in members if m.receives_escalations and m.user.email]
        check(bool(esc), "Escalation contact with an email", ", ".join(esc) or "none")
        check(GuardrailDoc.objects.filter(workspace=ws, is_active=True).exists(), "Guardrail document loaded",
              "drafts will lack the brand voice: import_guardrail", warn=True)

        width = max(len(r[1]) for r in results)
        for status, label, detail in results:
            self.stdout.write(f"{status:4}  {label.ljust(width)}  {detail}")
        fails = [r for r in results if r[0] == "FAIL"]
        if fails:
            raise CommandError(f"{len(fails)} check(s) failed. Fix them before going live.")
        self.stdout.write(self.style.SUCCESS("Ready. Nothing was changed."))
