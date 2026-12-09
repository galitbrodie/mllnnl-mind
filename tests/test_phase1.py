"""Phase 1: ingest, triage, approval, execution, connections, UI. No network calls."""

import hashlib
import hmac
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.utils import timezone

from core import ai, jobs, pipeline
from core.models import (
    Action, ActionStatus, ActionType, Asset, AssetKind, AuditEvent, Comment, CommentState, Connection,
    ConnectionStatus, Escalation, ExampleReply, GuardrailDoc, Membership, Platform, Post, Role, Rule, Workspace,
)
from meta.graph import GraphClient, GraphError, LiveActionsDisabled

SECRET = "test-app-secret"


@pytest.fixture(autouse=True)
def base_settings(settings):
    settings.META_APP_SECRET = SECRET
    settings.LIVE_ACTIONS_ENABLED = False
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.OPS_EMAILS = ["ops@mllnnl.test"]
    settings.LIVE_WORKSPACES = []
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


@pytest.fixture
def ws(db):
    w = Workspace.objects.create(name="Birthright Israel 10-Day", slug="bri-10day", organization="Birthright Israel")
    conn = Connection.objects.create(workspace=w, platform=Platform.FACEBOOK, label="system user", access_token="sys-tok")
    Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.FACEBOOK_PAGE, external_id="PAGE1",
                         name="Birthright Israel", access_token="page-tok")
    Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.INSTAGRAM_ACCOUNT, external_id="IG1",
                         name="@birthrightisrael", access_token="page-tok")
    return w


@pytest.fixture
def people(ws):
    approver = User.objects.create_user("approver", "approver@mllnnl.test", "pw-long-enough-1")
    viewer = User.objects.create_user("viewer", "viewer@mllnnl.test", "pw-long-enough-1")
    senior = User.objects.create_user("senior", "senior@mllnnl.test", "pw-long-enough-1")
    Membership.objects.create(workspace=ws, user=approver, role=Role.APPROVER)
    Membership.objects.create(workspace=ws, user=viewer, role=Role.VIEWER)
    Membership.objects.create(workspace=ws, user=senior, role=Role.ADMIN, receives_escalations=True)
    return SimpleNamespace(approver=approver, viewer=viewer, senior=senior)


def fb_event(comment_id="C1", message="When does registration open?", sender=("U1", "Dana Levi"), verb="add"):
    return {"object": "page", "entry": [{"id": "PAGE1", "time": 1765200000, "changes": [{"field": "feed", "value": {
        "item": "comment", "verb": verb, "comment_id": comment_id, "post_id": "PAGE1_POST1",
        "message": message, "from": {"id": sender[0], "name": sender[1]}, "created_time": 1765200000}}]}]}


def post_webhook(client, payload):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/meta/webhook/", body, content_type="application/json", HTTP_X_HUB_SIGNATURE_256=sig)


def fake_ai(monkeypatch, **data):
    """Make the AI return `data` and record the prompts it was given."""
    base = dict(decision="reply", category="question", confidence=0.9, language="en", rationale="Simple question.",
                escalation_reason="", reply_draft="Registration opens in January. Check the FAQ for dates!")
    base.update(data)
    calls = []

    def _call(model, system, user):
        calls.append(SimpleNamespace(model=model, system=system, user=user))
        if base.get("refuse"):
            return SimpleNamespace(stop_reason="refusal", stop_details=SimpleNamespace(category="other"),
                                   content=[], model=model)
        return SimpleNamespace(stop_reason="end_turn", model=model,
                               content=[SimpleNamespace(type="thinking", thinking=""),
                                        SimpleNamespace(type="text", text=json.dumps(base))])
    monkeypatch.setattr(ai, "_call_model", _call)
    return calls


def make_comment(ws, text="When does registration open?", ext="C1"):
    post, _ = Post.objects.get_or_create(asset=Asset.objects.get(external_id="PAGE1"), external_id="PAGE1_POST1")
    return Comment.objects.create(post=post, external_id=ext, author_external_id="U1", author_name="Dana",
                                  text=text, commented_at=timezone.now())


class FakeGraph:
    calls = []

    def __init__(self, token, workspace=None):
        self.token = token

    def fb_reply(self, cid, msg):
        FakeGraph.calls.append(("fb_reply", cid, msg))
        return {"id": "REPLY1"}

    def fb_set_hidden(self, cid, hidden):
        FakeGraph.calls.append(("fb_hide", cid, hidden))
        return {"success": True}

    ig_reply = fb_reply
    ig_set_hidden = fb_set_hidden


# --- Ingest --------------------------------------------------------------------

def test_facebook_comment_ingested(client, ws):
    assert post_webhook(client, fb_event()).status_code == 200
    c = Comment.objects.get()
    assert (c.external_id, c.author_name, c.text, c.is_from_brand) == ("C1", "Dana Levi", "When does registration open?", False)
    assert AuditEvent.objects.filter(event="comment.received").count() == 1


def test_duplicate_webhook_is_idempotent(client, ws):
    post_webhook(client, fb_event())
    post_webhook(client, fb_event())
    assert Comment.objects.count() == 1


def test_brand_own_comment_not_triaged(client, ws, monkeypatch):
    calls = fake_ai(monkeypatch)
    post_webhook(client, fb_event(sender=("PAGE1", "Birthright Israel")))
    assert Comment.objects.get().is_from_brand
    jobs.triage_pending()
    assert calls == []


def test_instagram_comment_ingested(client, ws):
    payload = {"object": "instagram", "entry": [{"id": "IG1", "time": 1765200000, "changes": [{"field": "comments", "value": {
        "id": "IGC1", "text": "מתי ההרשמה נפתחת?", "from": {"id": "IGU1", "username": "noa"}, "media": {"id": "M1"}}}]}]}
    post_webhook(client, payload)
    c = Comment.objects.get()
    assert c.post.asset.kind == AssetKind.INSTAGRAM_ACCOUNT and c.author_name == "noa" and c.text.startswith("מתי")


def test_unknown_page_ignored(client, ws):
    payload = fb_event()
    payload["entry"][0]["id"] = "SOMEONE_ELSE"
    assert post_webhook(client, payload).status_code == 200
    assert Comment.objects.count() == 0


# --- Triage --------------------------------------------------------------------

def test_reply_creates_pending_draft(ws, monkeypatch):
    calls = fake_ai(monkeypatch)
    GuardrailDoc.objects.create(workspace=ws, title="Brand voice", content="Warm, brief, never political.")
    Rule.objects.create(workspace=ws, text="Never discuss trip pricing; link to the FAQ.")
    c = make_comment(ws)
    jobs.triage_pending()
    action = Action.objects.get()
    assert action.type == ActionType.REPLY and action.status == ActionStatus.PENDING
    assert action.draft.text.startswith("Registration opens")
    # Guardrails and rules are in the cached system prompt; the comment is wrapped as data.
    assert "Warm, brief, never political." in calls[0].system and "trip pricing" in calls[0].system
    assert "<comment>When does registration open?</comment>" in calls[0].user
    assert calls[0].model == "claude-opus-5-5"
    assert c.triages.get().decision == "reply"


def test_low_confidence_becomes_escalation_with_email(ws, people, monkeypatch, django_capture_on_commit_callbacks):
    fake_ai(monkeypatch, decision="reply", confidence=0.4)
    make_comment(ws)
    with django_capture_on_commit_callbacks(execute=True):
        jobs.triage_pending()
    esc = Escalation.objects.get()
    assert "Low confidence" in esc.reason and esc.assignee == people.senior
    assert Action.objects.count() == 0
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["senior@mllnnl.test"]
    assert esc.__class__.objects.get().notified_at is not None


def test_ai_refusal_escalates(ws, people, monkeypatch):
    fake_ai(monkeypatch, refuse=True)
    make_comment(ws, text="something difficult")
    jobs.triage_pending()
    assert Escalation.objects.get().reason == "AI declined to assess"


def test_hide_needs_approval(ws, monkeypatch):
    fake_ai(monkeypatch, decision="hide", category="spam", reply_draft="")
    make_comment(ws, text="Earn $$$ fast http://spam.example")
    jobs.triage_pending()
    assert Action.objects.get().status == ActionStatus.PENDING


def test_leave_creates_no_action(ws, monkeypatch):
    fake_ai(monkeypatch, decision="leave", category="praise", reply_draft="")
    make_comment(ws, text="Best trip ever ❤️")
    jobs.triage_pending()
    assert Action.objects.count() == 0 and Escalation.objects.count() == 0


def test_triage_error_leaves_comment_for_retry(ws, monkeypatch):
    def boom(*a):
        raise RuntimeError("API down")
    monkeypatch.setattr(ai, "_call_model", boom)
    c = make_comment(ws)
    assert jobs.triage_pending() == 0
    assert not c.triages.exists()


# --- Approval --------------------------------------------------------------------

def test_viewer_cannot_approve(ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws)
    jobs.triage_pending()
    with pytest.raises(Exception):
        pipeline.approve(Action.objects.get(), people.viewer)


def test_approve_with_edit_is_logged_and_learned(ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws)
    jobs.triage_pending()
    action = pipeline.approve(Action.objects.get(), people.approver, "Registration opens January 15. See the FAQ!")
    assert action.status == ActionStatus.APPROVED and action.was_edited
    ev = AuditEvent.objects.get(event="action.approved")
    assert ev.actor == people.approver and ev.data["edited"] is True
    assert ev.data["draft"].startswith("Registration opens in January")
    assert ExampleReply.objects.filter(source="approved_in_app").count() == 1


def test_nothing_auto_approved_by_default(ws, monkeypatch):
    fake_ai(monkeypatch, decision="hide", category="spam", reply_draft="")
    make_comment(ws)
    jobs.triage_pending()
    assert not Action.objects.get().auto_approved


# --- Execution -------------------------------------------------------------------

def _approved_reply(ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws)
    jobs.triage_pending()
    return pipeline.approve(Action.objects.get(), people.approver)


def test_live_off_blocks_real_client(ws, people, monkeypatch):
    action = _approved_reply(ws, people, monkeypatch)
    pipeline.execute_action(action)  # real GraphClient: must refuse before any network call
    action.refresh_from_db()
    assert action.status == ActionStatus.APPROVED and action.error == "Waiting: live actions are off"


def test_graph_write_guard(settings):
    settings.LIVE_ACTIONS_ENABLED = False
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok").fb_reply("C1", "hi")


def test_live_on_posts_reply(ws, people, monkeypatch, settings):
    action = _approved_reply(ws, people, monkeypatch)
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["bri-10day"]
    FakeGraph.calls = []
    pipeline.execute_action(action, client_factory=FakeGraph)
    action.refresh_from_db()
    assert action.status == ActionStatus.POSTED and action.platform_result_id == "REPLY1"
    assert FakeGraph.calls == [("fb_reply", "C1", action.final_text)]


def test_expired_token_marks_connection_and_emails(ws, people, monkeypatch, settings):
    action = _approved_reply(ws, people, monkeypatch)
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["bri-10day"]

    class Expired(FakeGraph):
        def fb_reply(self, cid, msg):
            raise GraphError("Session has expired", code=190)

    pipeline.execute_action(action, client_factory=Expired)
    action.refresh_from_db()
    assert action.status == ActionStatus.APPROVED  # retried after reconnect
    assert Connection.objects.get().status == ConnectionStatus.EXPIRED
    assert any("Connection" in m.subject for m in mail.outbox)


def test_check_connections_flags_expiring(ws, people):
    soon = int((timezone.now() + timedelta(days=3)).timestamp())

    class Debug:
        def __init__(self, token, workspace=None):
            pass

        def debug_token(self, app_token):
            return {"is_valid": True, "expires_at": soon, "scopes": ["pages_manage_engagement"]}

    assert jobs.check_connections(client_factory=Debug) == 1
    conn = Connection.objects.get()
    assert conn.status == ConnectionStatus.EXPIRING and conn.last_checked_at
    assert "ops@mllnnl.test" in mail.outbox[0].to


def test_retention_redacts_old_comments(ws, settings):
    settings.COMMENTER_DATA_RETENTION_DAYS = 30
    old = make_comment(ws, ext="OLD")
    Comment.objects.filter(pk=old.pk).update(commented_at=timezone.now() - timedelta(days=31))
    new = make_comment(ws, ext="NEW")
    assert jobs.apply_retention() == 1
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.text == "" and old.author_name == "" and new.text


# --- UI --------------------------------------------------------------------------

def test_inbox_requires_login(client, ws):
    assert client.get("/w/bri-10day/").status_code == 302


def test_non_member_gets_404(client, ws):
    User.objects.create_user("stranger", "s@x.test", "pw-long-enough-1")
    client.login(username="stranger", password="pw-long-enough-1")
    assert client.get("/w/bri-10day/").status_code == 404


def test_approve_through_ui(client, ws, people, monkeypatch):
    fake_ai(monkeypatch)
    c = make_comment(ws, text="מתי ההרשמה?")
    jobs.triage_pending()
    client.login(username="approver", password="pw-long-enough-1")
    page = client.get(f"/w/bri-10day/comments/{c.pk}/")
    assert page.status_code == 200 and "מתי ההרשמה?" in page.content.decode()
    assert "Test mode" in page.content.decode()
    action = Action.objects.get()
    r = client.post(f"/w/bri-10day/actions/{action.pk}/approve/", {"final_text": "ההרשמה נפתחת בינואר"})
    assert r.status_code == 302
    action.refresh_from_db()
    assert action.status == ActionStatus.APPROVED and action.final_text == "ההרשמה נפתחת בינואר"
    inbox = client.get("/w/bri-10day/?tab=approved")
    assert "מתי ההרשמה?" in inbox.content.decode()


def test_viewer_cannot_approve_through_ui(client, ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws)
    jobs.triage_pending()
    client.login(username="viewer", password="pw-long-enough-1")
    action = Action.objects.get()
    client.post(f"/w/bri-10day/actions/{action.pk}/approve/", {"final_text": "x"})
    action.refresh_from_db()
    assert action.status == ActionStatus.PENDING


def test_audit_export(client, ws, people, monkeypatch):
    _approved_reply(ws, people, monkeypatch)
    client.login(username="approver", password="pw-long-enough-1")
    r = client.get("/w/bri-10day/audit.csv")
    body = r.content.decode("utf-8")
    assert r.status_code == 200 and body.startswith("﻿")
    assert "action.approved" in body and "approver" in body
    client.login(username="viewer", password="pw-long-enough-1")
    assert client.get("/w/bri-10day/audit.csv").status_code == 403


def test_worker_single_pass(ws, monkeypatch):
    from django.core.management import call_command
    fake_ai(monkeypatch)
    make_comment(ws)
    call_command("run_worker", "--once")
    assert Action.objects.count() == 1
