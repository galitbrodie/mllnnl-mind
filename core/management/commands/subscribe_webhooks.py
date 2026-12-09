from django.core.management.base import BaseCommand, CommandError

from core.models import Asset, AssetKind, Workspace, audit
from meta.graph import GraphClient, LiveActionsDisabled


class Command(BaseCommand):
    help = "Subscribe a workspace's Facebook Pages to webhooks. Requires LIVE_ACTIONS_ENABLED and the workspace in LIVE_WORKSPACES."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)

    def handle(self, *args, workspace, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        for asset in Asset.objects.filter(workspace=ws, kind=AssetKind.FACEBOOK_PAGE, is_active=True):
            try:
                GraphClient(asset.access_token, workspace=ws.slug).subscribe_page(asset.external_id)
            except LiveActionsDisabled as exc:
                raise CommandError(str(exc))
            asset.webhooks_subscribed = True
            asset.save(update_fields=["webhooks_subscribed"])
            audit("webhooks.subscribed", workspace=ws, actor_label="cli", obj=asset)
            self.stdout.write(f"Subscribed {asset.name}")
