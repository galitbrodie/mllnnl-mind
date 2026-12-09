import base64
import hashlib
import hmac
import json

import pytest
from django.db import connection
from django.utils import timezone

from core.models import (
    Asset, AssetKind, AuditEvent, Comment, CommentState, Connection, DeletionRequest, Platform, Post, Workspace, audit,
)
from meta.models import WebhookEvent

SECRET = "test-app-secret"


@pytest.fixture(autouse=True)
def meta_settings(settings):
    settings.META_APP_SECRET = SECRET
    settings.META_WEBHOOK_VERIFY_TOKEN = "verify-me"
    settings.PUBLIC_BASE_URL = "https://comments.example.com"


@pytest.fixture
def comment(db):
    ws = Workspace.objects.create(name="Birthright Israel 10-Day", slug="bri-10day")
    conn = Connection.objects.create(workspace=ws, platform=Platform.FACEBOOK, label="system user", access_token="tok-123")
    asset = Asset.objects.create(workspace=ws, connection=conn, kind=AssetKind.FACEBOOK_PAGE, external_id="p1", name="10-Day")
    post = Post.objects.create(asset=asset, external_id="p1_1")
    return Comment.objects.create(
        post=post, external_id="c1", author_external_id="u42", author_name="Test Person",
        text="When does registration open?", commented_at=timezone.now(),
    )


def sign_body(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def signed_request(payload: dict, secret: str = SECRET) -> str:
    enc = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig = hmac.new(secret.encode(), enc.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode().rstrip("=") + "." + enc


# --- Webhook verification --------------------------------------------------------

def test_webhook_verify_ok(client):
    r = client.get("/meta/webhook/", {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "abc"})
    assert r.status_code == 200 and r.content == b"abc"


def test_webhook_verify_wrong_token(client):
    r = client.get("/meta/webhook/", {"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "abc"})
    assert r.status_code == 403


@pytest.mark.django_db
def test_webhook_rejects_bad_signature(client):
    body = json.dumps({"object": "page", "entry": []}).encode()
    r = client.post("/meta/webhook/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256="sha256=bad")
    assert r.status_code == 403
    assert WebhookEvent.objects.count() == 0


@pytest.mark.django_db
def test_webhook_stores_signed_event(client):
    body = json.dumps({"object": "page", "entry": []}).encode()
    r = client.post("/meta/webhook/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sign_body(body))
    assert r.status_code == 200
    assert WebhookEvent.objects.get().object_type == "page"


def test_webhook_removal_redacts_comment(client, comment):
    payload = {"object": "page", "entry": [{"id": "p1", "changes": [{"field": "feed", "value": {
        "item": "comment", "verb": "remove", "comment_id": "c1"}}]}]}
    body = json.dumps(payload).encode()
    client.post("/meta/webhook/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sign_body(body))
    comment.refresh_from_db()
    assert comment.state == CommentState.DELETED
    assert comment.text == "" and comment.author_name == "" and comment.author_external_id == ""
    assert AuditEvent.objects.filter(event="comment.deleted_by_author").exists()


# --- Data deletion callback --------------------------------------------------------

def test_data_deletion_valid(client, comment):
    sr = signed_request({"algorithm": "HMAC-SHA256", "user_id": "u42", "issued_at": 1})
    r = client.post("/meta/data-deletion/", {"signed_request": sr})
    assert r.status_code == 200
    data = r.json()
    assert data["url"].startswith("https://comments.example.com/meta/deletion-status/")
    req = DeletionRequest.objects.get(confirmation_code=data["confirmation_code"])
    assert req.status == "completed" and req.records_redacted == 1
    comment.refresh_from_db()
    assert comment.text == ""
    status = client.get(f"/meta/deletion-status/{data['confirmation_code']}/")
    assert status.status_code == 200 and b"Completed" in status.content


@pytest.mark.django_db
def test_data_deletion_rejects_forged_request(client):
    sr = signed_request({"algorithm": "HMAC-SHA256", "user_id": "u42"}, secret="wrong")
    r = client.post("/meta/data-deletion/", {"signed_request": sr})
    assert r.status_code == 400
    assert DeletionRequest.objects.count() == 0


@pytest.mark.django_db
def test_deauthorize(client):
    sr = signed_request({"algorithm": "HMAC-SHA256", "user_id": "u1"})
    assert client.post("/meta/deauthorize/", {"signed_request": sr}).status_code == 200
    assert client.post("/meta/deauthorize/", {"signed_request": "x.y"}).status_code == 400


# --- Tokens and audit ------------------------------------------------------------------

def test_tokens_encrypted_at_rest(comment):
    conn = Connection.objects.get()
    assert conn.access_token == "tok-123"
    with connection.cursor() as cur:
        cur.execute("SELECT access_token FROM core_connection WHERE id = %s", [conn.id])
        raw = cur.fetchone()[0]
    assert "tok-123" not in raw


@pytest.mark.django_db
def test_audit_events_cannot_change():
    ev = audit("test.event", actor_label="system")
    ev.event = "changed"
    with pytest.raises(ValueError):
        ev.save()
    with pytest.raises(ValueError):
        ev.delete()


def test_live_actions_off_by_default():
    from django.conf import settings
    assert settings.LIVE_ACTIONS_ENABLED is False


# --- Public pages ------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["/", "/privacy/", "/terms/", "/data-deletion/", "/healthz"])
def test_public_pages(client, url):
    assert client.get(url).status_code == 200
