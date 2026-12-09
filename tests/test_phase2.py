"""Phase 2: rules screen, rule tester, locked-down auto-approve, escalation flow."""

from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from core import jobs, pipeline
from core.models import (
    Action, ActionStatus, AuditEvent, Escalation, EscalationTopic, Membership, Role, Rule, Triage,
    WorkspaceSettings,
)
from tests.test_phase1 import base_settings, fake_ai, make_comment, people, ws  # noqa: F401  (fixtures)

PW = "pw-long-enough-1"


def _admin(people):
    return people.senior  # role ADMIN, receives escalations


def test_rules_numbered_and_resolved(ws, monkeypatch):
    Rule.objects.create(workspace=ws, text="Never discuss pricing.", order=1)
    r2 = Rule.objects.create(workspace=ws, text="Link the FAQ for dates.", order=2)
    calls = fake_ai(monkeypatch, rules_applied=["R2", "R9"])
    make_comment(ws)
    jobs.triage_pending()
    assert "R1: Never discuss pricing." in calls[0].system and "R2: Link the FAQ" in calls[0].system
    t = Triage.objects.get()
    assert t.rules_applied == [{"id": r2.id, "text": "Link the FAQ for dates."}]  # R9 doesn't exist, dropped


def test_admin_adds_edits_and_turns_off_rule(client, ws, people):
    client.login(username="senior", password=PW)
    client.post("/w/bri-10day/settings/rules/add/", {"text": "Keep replies under 2 sentences."})
    rule = Rule.objects.get()
    client.post(f"/w/bri-10day/settings/rules/{rule.pk}/", {"op": "edit", "text": "Keep replies short."})
    client.post(f"/w/bri-10day/settings/rules/{rule.pk}/", {"op": "toggle"})
    rule.refresh_from_db()
    assert rule.text == "Keep replies short." and not rule.is_active
    events = list(AuditEvent.objects.filter(event__startswith="rule.").values_list("event", flat=True))
    assert {"rule.added", "rule.edited", "rule.turned_off"} <= set(events)
    page = client.get("/w/bri-10day/settings/")
    assert page.status_code == 200 and "Keep replies short." in page.content.decode()


def test_reorder_rules(client, ws, people):
    a = Rule.objects.create(workspace=ws, text="A", order=1)
    b = Rule.objects.create(workspace=ws, text="B", order=2)
    client.login(username="senior", password=PW)
    client.post(f"/w/bri-10day/settings/rules/{b.pk}/", {"op": "up"})
    a.refresh_from_db(); b.refresh_from_db()
    assert b.order < a.order


def test_approver_can_view_not_edit(client, ws, people):
    client.login(username="approver", password=PW)
    assert client.get("/w/bri-10day/settings/").status_code == 200
    assert client.post("/w/bri-10day/settings/rules/add/", {"text": "x"}).status_code == 403
    assert Rule.objects.count() == 0


def test_viewer_cannot_see_settings(client, ws, people):
    client.login(username="viewer", password=PW)
    assert client.get("/w/bri-10day/settings/").status_code == 403


def test_rule_tester_saves_nothing(client, ws, people, monkeypatch):
    fake_ai(monkeypatch, decision="escalate", category="politics", confidence=0.95,
            escalation_reason="Mentions the war", reply_draft="")
    client.login(username="approver", password=PW)
    r = client.post("/w/bri-10day/settings/rules/test/", {"text": "What about the war?", "platform": "ig_account"})
    body = r.content.decode()
    assert r.status_code == 200 and "Mentions the war" in body
    from core.models import Comment, Post
    assert Comment.objects.count() == 0 and Post.objects.count() == 0 and Escalation.objects.count() == 0
    assert AuditEvent.objects.filter(event="rules.tested").count() == 1


def test_topics_add_remove(client, ws, people):
    client.login(username="senior", password=PW)
    client.post("/w/bri-10day/settings/topics/add/", {"name": "Hostages"})
    t = EscalationTopic.objects.get(workspace=ws)
    client.post(f"/w/bri-10day/settings/topics/{t.pk}/remove/")
    assert not EscalationTopic.objects.filter(workspace=ws).exists()


def test_escalation_contact_toggle(client, ws, people):
    client.login(username="senior", password=PW)
    m = Membership.objects.get(user=people.approver)
    client.post(f"/w/bri-10day/settings/members/{m.pk}/escalations/")
    m.refresh_from_db()
    assert m.receives_escalations


# --- Auto-approve lockdown -------------------------------------------------------

def test_settings_ignore_unsafe_auto_approve(client, ws, people):
    client.login(username="senior", password=PW)
    client.post("/w/bri-10day/settings/save/", {"auto_approve": ["spam", "question", "politics"],
                                                "escalation_reminder_hours": "6"})
    s = WorkspaceSettings.for_workspace(ws)
    assert s.auto_approve_categories == ["spam"] and s.escalation_reminder_hours == 6


def test_auto_hide_spam_only_when_confident(ws, monkeypatch):
    s = WorkspaceSettings.for_workspace(ws)
    s.auto_approve_categories = ["spam"]
    s.save()
    fake_ai(monkeypatch, decision="hide", category="spam", confidence=0.95, reply_draft="")
    make_comment(ws, ext="S1")
    jobs.triage_pending()
    assert Action.objects.get().status == ActionStatus.APPROVED and Action.objects.get().auto_approved
    fake_ai(monkeypatch, decision="hide", category="spam", confidence=0.8, reply_draft="")
    make_comment(ws, ext="S2")
    jobs.triage_pending()
    assert Action.objects.filter(status=ActionStatus.PENDING).count() == 1


def test_replies_never_auto_approved(ws, monkeypatch):
    s = WorkspaceSettings.for_workspace(ws)
    s.auto_approve_categories = ["spam", "question"]  # even if set directly in the database
    s.save()
    fake_ai(monkeypatch, decision="reply", category="spam", confidence=0.99)
    make_comment(ws)
    jobs.triage_pending()
    assert Action.objects.get().status == ActionStatus.PENDING


# --- Escalation flow -------------------------------------------------------------

def _escalation(ws, monkeypatch):
    fake_ai(monkeypatch, decision="escalate", category="antisemitism", confidence=0.9,
            escalation_reason="Hateful comment", reply_draft="")
    make_comment(ws, text="hateful text")
    jobs.triage_pending()
    return Escalation.objects.get()


def test_acknowledge_and_reassign(client, ws, people, monkeypatch, django_capture_on_commit_callbacks):
    esc = _escalation(ws, monkeypatch)
    client.login(username="approver", password=PW)
    client.post(f"/w/bri-10day/escalations/{esc.pk}/acknowledge/")
    esc.refresh_from_db()
    assert esc.status == "acknowledged" and esc.acknowledged_by == people.approver
    mail.outbox.clear()
    m = Membership.objects.get(user=people.senior)
    with django_capture_on_commit_callbacks(execute=True):
        client.post(f"/w/bri-10day/escalations/{esc.pk}/reassign/", {"member": m.pk})
    esc.refresh_from_db()
    assert esc.assignee == people.senior
    assert mail.outbox and mail.outbox[0].to == ["senior@mllnnl.test"]
    assert AuditEvent.objects.filter(event="escalation.reassigned").exists()


def test_viewer_cannot_acknowledge(client, ws, people, monkeypatch):
    esc = _escalation(ws, monkeypatch)
    client.login(username="viewer", password=PW)
    client.post(f"/w/bri-10day/escalations/{esc.pk}/acknowledge/")
    esc.refresh_from_db()
    assert esc.status == "open"


def test_reminders_after_window_once(ws, people, monkeypatch):
    esc = _escalation(ws, monkeypatch)
    Escalation.objects.filter(pk=esc.pk).update(created_at=timezone.now() - timedelta(hours=5))
    mail.outbox.clear()
    assert jobs.remind_escalations() == 1
    assert "open 5h" in mail.outbox[0].subject
    assert jobs.remind_escalations() == 0  # not again until another window passes


def test_no_reminder_when_resolved_or_off(ws, people, monkeypatch):
    esc = _escalation(ws, monkeypatch)
    Escalation.objects.filter(pk=esc.pk).update(created_at=timezone.now() - timedelta(hours=5))
    s = WorkspaceSettings.for_workspace(ws)
    s.escalation_reminder_hours = 0
    s.save()
    assert jobs.remind_escalations() == 0
    s.escalation_reminder_hours = 4
    s.save()
    pipeline.resolve_escalation(Escalation.objects.get(), people.senior, "Handled with client")
    assert jobs.remind_escalations() == 0


# --- Live allowlist --------------------------------------------------------------

def test_live_on_but_workspace_not_allowlisted_waits(ws, people, monkeypatch, settings):
    from tests.test_phase1 import FakeGraph, _approved_reply
    action = _approved_reply(ws, people, monkeypatch)
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["mllnnl-test"]
    FakeGraph.calls = []
    pipeline.execute_action(action, client_factory=FakeGraph)
    action.refresh_from_db()
    assert action.status == ActionStatus.APPROVED and FakeGraph.calls == []
    assert action.error == "Waiting: live actions are off for this workspace"


def test_graph_client_refuses_unlisted_workspace(settings):
    from meta.graph import GraphClient, LiveActionsDisabled
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["mllnnl-test"]
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok", workspace="bri-10day").fb_reply("C1", "hi")
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok").fb_reply("C1", "hi")


def test_setup_workspace_command(db):
    from django.core.management import call_command
    call_command("setup_workspace", "--slug", "mllnnl-test", "--name", "mllnnl (test)",
                 "--admin", "galit", "--admin-email", "g@mllnnl.test")
    call_command("setup_workspace", "--slug", "mllnnl-test", "--name", "mllnnl (test)",
                 "--admin", "galit", "--admin-email", "g@mllnnl.test")  # idempotent
    m = Membership.objects.get(workspace__slug="mllnnl-test")
    assert m.role == Role.ADMIN and m.receives_escalations and not m.user.has_usable_password()
    assert EscalationTopic.objects.filter(workspace__isnull=True).count() == 6


# --- Preflight -------------------------------------------------------------------

def test_deploy_window():
    from datetime import datetime
    from core.management.commands.preflight import ET, in_deploy_window
    assert not in_deploy_window(datetime(2026, 12, 8, 17, 59, tzinfo=ET))  # Tue 5:59 pm
    assert in_deploy_window(datetime(2026, 12, 8, 18, 0, tzinfo=ET))       # Tue 6:00 pm
    assert not in_deploy_window(datetime(2026, 12, 9, 1, 0, tzinfo=ET))    # Wed 1 am
    assert in_deploy_window(datetime(2026, 12, 12, 10, 0, tzinfo=ET))      # Sat morning


def test_preflight_fails_without_connection(db, settings):
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from io import StringIO
    call_command("setup_workspace", "--slug", "mllnnl-test", "--name", "mllnnl (test)",
                 "--admin", "galit", "--admin-email", "g@mllnnl.test")
    out = StringIO()
    with pytest.raises(CommandError):
        call_command("preflight", "--workspace", "mllnnl-test", "--urgent-fix", stdout=out)
    text = out.getvalue()
    assert "FAIL  Meta connection is active" in text and "PASS  Escalation contact" in text
    assert not Action.objects.exists()  # changes nothing


# --- Connect screen and permission check -------------------------------------------

class FakeMeta:
    """Fake Graph client covering the reads the connect screen and permission check use."""
    subscribed = []

    def __init__(self, token, workspace=None):
        self.token, self.workspace = token, workspace

    def list_pages(self):
        return [{"id": "524083294368914", "name": "mllnnl", "access_token": "page-tok",
                 "instagram_business_account": {"id": "IG77", "username": "mllnnl"}}]

    def get(self, path, **params):
        if path.endswith("/posts"):
            return {"data": [{"id": "P1"}]}
        if path.endswith("/comments"):
            return {"data": [{"id": "C1", "from": {"id": "U", "name": "Dana"}}]}
        if path.endswith("/subscribed_apps"):
            return {"data": []}
        if path.endswith("/media"):
            return {"data": [{"id": "M1"}]}
        if path == "IG77":
            return {"username": "mllnnl", "media_count": 12}
        return {"name": "mllnnl"}



@pytest.fixture
def test_ws(db, settings):
    from django.contrib.auth.models import User
    from core.models import Workspace
    settings.META_SYSTEM_USER_TOKEN = "sys-token"
    w = Workspace.objects.create(name="mllnnl (test)", slug="mllnnl-test")
    u = User.objects.create_user("galit", "g@mllnnl.test", PW)
    Membership.objects.create(workspace=w, user=u, role=Role.ADMIN, receives_escalations=True)
    return w


def test_connect_screen_lists_and_connects(client, test_ws, monkeypatch):
    from core import settings_views
    from core.models import Asset, Connection
    monkeypatch.setattr(settings_views, "GRAPH", FakeMeta)
    client.login(username="galit", password=PW)
    page = client.get("/w/mllnnl-test/settings/connect/").content.decode()
    assert "524083294368914" in page and "@mllnnl" in page
    client.post("/w/mllnnl-test/settings/connect/", {"page": ["524083294368914"]})
    assert set(Asset.objects.values_list("name", flat=True)) == {"mllnnl", "@mllnnl"}
    assert Connection.objects.get().access_token == "sys-token"  # stored encrypted
    client.post("/w/mllnnl-test/settings/connect/", {"page": ["524083294368914"]})  # reconnect: no duplicates
    assert Connection.objects.count() == 1 and Asset.objects.count() == 2


def test_connect_refuses_page_owned_by_other_client(client, test_ws, ws, monkeypatch):
    from core import settings_views
    from core.models import Asset
    monkeypatch.setattr(settings_views, "GRAPH", FakeMeta)
    Asset.objects.filter(external_id="PAGE1").update(external_id="524083294368914")  # bri-10day owns it
    client.login(username="galit", password=PW)
    client.post("/w/mllnnl-test/settings/connect/", {"page": ["524083294368914"]})
    assert Asset.objects.get(external_id="524083294368914").workspace == ws


def test_live_comments_blocked_until_allowlisted(client, test_ws, monkeypatch, settings):
    import httpx
    from core import settings_views
    from core.models import Asset
    from meta.graph import GraphClient
    posted = []

    def handler(request):
        posted.append(request.url.path)
        return httpx.Response(200, json={"success": True})

    def real_client_fake_network(token, workspace=None):
        return GraphClient(token, workspace=workspace, http=httpx.Client(transport=httpx.MockTransport(handler)))

    monkeypatch.setattr(settings_views, "GRAPH", FakeMeta)
    client.login(username="galit", password=PW)
    client.post("/w/mllnnl-test/settings/connect/", {"page": ["524083294368914"]})
    monkeypatch.setattr(settings_views, "GRAPH", real_client_fake_network)
    client.post("/w/mllnnl-test/settings/connect/live/")
    assert posted == []  # live off: the real guard stops it before any request
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["bri-10day"]
    client.post("/w/mllnnl-test/settings/connect/live/")
    assert posted == []  # live on, but this workspace isn't listed
    settings.LIVE_WORKSPACES = ["mllnnl-test"]
    client.post("/w/mllnnl-test/settings/connect/live/")
    assert posted and posted[0].endswith("/524083294368914/subscribed_apps")
    assert Asset.objects.get(kind="fb_page").webhooks_subscribed


def test_permission_check_reads_only(db, settings, monkeypatch):
    from io import StringIO
    from django.core.management import call_command
    from core.management.commands import meta_permission_check as cmd
    settings.META_SYSTEM_USER_TOKEN = "sys-token"
    settings.META_AD_ACCOUNT_ID = ""
    monkeypatch.setattr(cmd, "GRAPH", FakeMeta)
    out = StringIO()
    call_command("meta_permission_check", stdout=out)
    text = out.getvalue()
    for perm in ("pages_show_list", "business_management", "pages_read_engagement", "pages_read_user_content",
                 "pages_manage_metadata", "instagram_basic", "instagram_manage_comments"):
        assert f"OK    {perm}" in text, perm
    assert "SKIP  ads_read" in text and "SKIP  pages_manage_engagement" in text
    assert "sys-token" not in text and "page-tok" not in text


def test_policy_draft_banner_switch(client, settings, db):
    settings.POLICY_DRAFT = True
    assert "Draft for legal review" in client.get("/privacy/").content.decode()
    settings.POLICY_DRAFT = False
    for url in ("/privacy/", "/terms/", "/data-deletion/"):
        r = client.get(url)
        assert r.status_code == 200 and "Draft for legal review" not in r.content.decode() and "mllnnl mind" in r.content.decode()


def test_tokens_never_reach_logs(caplog):
    import logging
    from core.logredact import RedactSecrets, redact
    assert "EAAsecret" not in redact("GET https://graph.facebook.com/v24.0/me?access_token=EAAsecret&appsecret_proof=abc123 200")
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "url %s", ("https://x/?access_token=EAAsecret",), None)
    RedactSecrets().filter(rec)
    assert "EAAsecret" not in rec.getMessage() and "[redacted]" in rec.getMessage()
