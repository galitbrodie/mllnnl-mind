from django.core.management.base import BaseCommand, CommandError

from core.connect import turn_on_live_comments
from core.models import Workspace
from meta.graph import LiveActionsDisabled


class Command(BaseCommand):
    help = "Turn on live comments (webhooks) for a workspace's Pages. Needs LIVE_ACTIONS_ENABLED and the workspace in LIVE_WORKSPACES."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)

    def handle(self, *args, workspace, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        try:
            names = turn_on_live_comments(ws, actor_label="cli")
        except LiveActionsDisabled as exc:
            raise CommandError(str(exc))
        for n in names:
            self.stdout.write(f"Subscribed {n}")
