"""Connect a workspace to Facebook Pages (and their linked Instagram accounts).

    uv run python manage.py connect_meta --workspace mllnnl-test --list
    uv run python manage.py connect_meta --workspace mllnnl-test --page 524083294368914

The same thing is on the Connect Pages screen. The token comes from META_SYSTEM_USER_TOKEN
or a hidden prompt, never the command line, so it doesn't land in shell history.
"""

import getpass

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.connect import ConnectError, available_pages, connect_pages
from core.models import Workspace


class Command(BaseCommand):
    help = "Connect a workspace to Facebook Pages and linked Instagram accounts using the system user token."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--list", action="store_true", help="Only list the Pages the token can see")
        parser.add_argument("--page", action="append", default=[], help="Page ID to connect (repeatable)")
        parser.add_argument("--label", default="mllnnl system user")

    def handle(self, *args, workspace, list, page, label, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        token = settings.META_SYSTEM_USER_TOKEN or getpass.getpass("System user token: ")
        if list or not page:
            for p in available_pages(token):
                ig = p.get("instagram_business_account") or {}
                self.stdout.write(f"{p['id']}  {p['name']}" + (f"  (Instagram: @{ig.get('username')} {ig.get('id')})" if ig else ""))
            return
        try:
            connect_pages(ws, token, page, actor_label="cli", label=label)
        except ConnectError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            f"Connected {len(page)} Page(s) to {ws.name}. Live comments are off until you turn them on "
            "(Connect Pages screen or subscribe_webhooks)."))
