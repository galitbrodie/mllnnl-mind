"""Connecting a workspace to Facebook Pages and their linked Instagram accounts.

Shared by the Connect Pages screen and the connect_meta command. Reading the Page list
is a read call; turning on live comments (webhook subscription) is a write and goes
through the live switches like every other write.
"""

from django.db import transaction

from meta.graph import GraphClient

from .models import Asset, AssetKind, Connection, ConnectionStatus, Platform, Workspace, audit


class ConnectError(Exception):
    pass


def available_pages(token: str, client_factory=GraphClient) -> list[dict]:
    """Pages the system user can see, each with its linked Instagram account if any."""
    return client_factory(token).list_pages()


@transaction.atomic
def connect_pages(ws: Workspace, token: str, page_ids, *, actor=None, actor_label="",
                  label="mllnnl system user", client_factory=GraphClient) -> Connection:
    page_ids = {str(p) for p in page_ids}
    if not page_ids:
        raise ConnectError("Pick at least one Page.")
    pages = {p["id"]: p for p in available_pages(token, client_factory) if p["id"] in page_ids}
    missing = page_ids - set(pages)
    if missing:
        raise ConnectError(f"The system user can't see these Pages: {', '.join(sorted(missing))}")
    external = set(pages) | {p["instagram_business_account"]["id"] for p in pages.values()
                             if p.get("instagram_business_account")}
    taken = Asset.objects.filter(external_id__in=external, is_active=True).exclude(workspace=ws)
    if taken.exists():
        raise ConnectError("Already connected to another client: "
                           + ", ".join(f"{a.name} ({a.workspace.name})" for a in taken))

    conn = Connection.objects.filter(workspace=ws, platform=Platform.FACEBOOK, label=label).first()
    if conn:
        conn.access_token = token
        conn.status = ConnectionStatus.ACTIVE
        conn.last_error = ""
        conn.save()
    else:
        conn = Connection.objects.create(workspace=ws, platform=Platform.FACEBOOK, label=label, access_token=token)
    for p in pages.values():
        Asset.objects.update_or_create(kind=AssetKind.FACEBOOK_PAGE, external_id=p["id"], defaults=dict(
            workspace=ws, connection=conn, name=p["name"], access_token=p.get("access_token", ""), is_active=True))
        ig = p.get("instagram_business_account")
        if ig:
            Asset.objects.update_or_create(kind=AssetKind.INSTAGRAM_ACCOUNT, external_id=ig["id"], defaults=dict(
                workspace=ws, connection=conn, name=f"@{ig.get('username', ig['id'])}",
                access_token=p.get("access_token", ""), is_active=True))
    audit("connection.created", workspace=ws, actor=actor, actor_label=actor_label, obj=conn, pages=sorted(pages))
    return conn


def turn_on_live_comments(ws: Workspace, *, actor=None, actor_label="", client_factory=GraphClient) -> list[str]:
    """Subscribe the workspace's Pages to webhooks. Raises LiveActionsDisabled unless both switches allow it."""
    done = []
    for asset in Asset.objects.filter(workspace=ws, kind=AssetKind.FACEBOOK_PAGE, is_active=True):
        client_factory(asset.access_token, workspace=ws.slug).subscribe_page(asset.external_id)
        asset.webhooks_subscribed = True
        asset.save(update_fields=["webhooks_subscribed"])
        audit("webhooks.subscribed", workspace=ws, actor=actor, actor_label=actor_label, obj=asset)
        done.append(asset.name)
    return done
