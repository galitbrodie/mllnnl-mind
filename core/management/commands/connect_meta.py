"""Connect a workspace to Facebook Pages (and their linked Instagram accounts).

Usage:
  uv run python manage.py connect_meta --workspace bri-10day --list
  uv run python manage.py connect_meta --workspace bri-10day --page <PAGE_ID>

The system user token is read from a hidden prompt (or META_SYSTEM_USER_TOKEN),
never from the command line, so it doesn't land in shell history.
"""

import getpass
import os

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Asset, AssetKind, Connection, Platform, Workspace, audit
from meta.graph import GraphClient


class Command(BaseCommand):
    help = "Connect a workspace to Facebook Pages and linked Instagram accounts using a system user token."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--list", action="store_true", help="Only list the Pages the token can see")
        parser.add_argument("--page", action="append", default=[], help="Page ID to connect (repeatable)")
        parser.add_argument("--label", default="mllnnl system user")

    def handle(self, *args, workspace, list, page, label, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        token = os.environ.get("META_SYSTEM_USER_TOKEN") or getpass.getpass("System user token: ")
        pages = GraphClient(token).list_pages()
        if list or not page:
            for p in pages:
                ig = p.get("instagram_business_account") or {}
                self.stdout.write(f"{p['id']}  {p['name']}" + (f"  (Instagram: @{ig.get('username')} {ig.get('id')})" if ig else ""))
            return
        wanted = {p["id"]: p for p in pages if p["id"] in set(page)}
        missing = set(page) - set(wanted)
        if missing:
            raise CommandError(f"Token can't see these Pages: {', '.join(missing)}")
        with transaction.atomic():
            conn = Connection.objects.create(workspace=ws, platform=Platform.FACEBOOK, label=label, access_token=token)
            for p in wanted.values():
                Asset.objects.update_or_create(kind=AssetKind.FACEBOOK_PAGE, external_id=p["id"], defaults=dict(
                    workspace=ws, connection=conn, name=p["name"], access_token=p.get("access_token", ""), is_active=True))
                ig = p.get("instagram_business_account")
                if ig:
                    Asset.objects.update_or_create(kind=AssetKind.INSTAGRAM_ACCOUNT, external_id=ig["id"], defaults=dict(
                        workspace=ws, connection=conn, name=f"@{ig.get('username', ig['id'])}",
                        access_token=p.get("access_token", ""), is_active=True))
            audit("connection.created", workspace=ws, actor_label="cli", obj=conn, pages=list_ids(wanted))
        self.stdout.write(self.style.SUCCESS(
            f"Connected {len(wanted)} Page(s) to {ws.name}. Webhooks are NOT subscribed: run subscribe_webhooks "
            "after Galit's go-ahead, outside the weekday deploy blackout."))


def list_ids(d):
    return sorted(d)
