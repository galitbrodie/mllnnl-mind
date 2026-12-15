"""The two-pane inbox behind its switch: hand-offs, batches, delete, pacing. No network calls."""

import json

import httpx
import pytest
from django.contrib.auth.models import User

from core import jobs, pipeline
from core.models import (
    Action, ActionStatus, ActionType, AuditEvent, Comment, CommentState, Connection, ConnectionStatus, Escalation,
    Membership, Role,
)
from meta.graph import GraphClient, LiveActionsDisabled, usage_percent
from tests.test_phase1 import base_settings, make_comment, people, ws  # noqa: F401  (fixtures)


@pytest.fixture
def editor(ws):
    u = User.objects.create_user("eli", "eli@mllnnl.test", "pw-long-enough-1", first_name="Eli")
    Membership.objects.create(workspace=ws, user=u, role=Role.EDITOR)
    return u


def pending_reply(ws, text="When does registration open?", ext="C1", draft="Registration opens in January."):
    c = make_comment(ws, text, ext)
    pipeline.create_manual_action(c, User.objects.filter(is_superuser=False).first() or _admin(), ActionType.REPLY, draft)
    return c


def _admin():
    return User.objects.create_superuser("root", "root@mllnnl.test", "pw-long-enough-1")


def new_inbox(client, user, slug="bri-10day", **params):
    client.force_login(user)
    return client.get(f"/w/{slug}/", {"inbox": "new", **params})


# --- the switch ---------------------------------------------------------------------

def test_switch_is_off_by_default(client, ws, people):
    client.force_login(people.approver)
    assert b'id="ib2"' not in client.get("/w/bri-10day/").content


def test_switch_by_username_and_by_link(client, ws, people, settings):
    settings.NEW_INBOX_USERS = ["approver"]
    client.force_login(people.approver)
    assert b'id="ib2"' in client.get("/w/bri-10day/").content
    client.get("/w/bri-10day/", {"inbox": "classic"})
    assert b'id="ib2"' not in client.get("/w/bri-10day/").content  # the choice sticks for the session


def test_two_panes_with_short_times_and_no_red(client, ws, people):
    pending_reply(ws)
    html = new_inbox(client, people.approver).content.decode()
    assert "Replies" in html and "Registration opens in January." in html
    assert "· now" in html
    assert "--bad" not in html.split("<style>")[-1].split("</style>")[0]
    assert "I sent" not in html and "Shorter" not in html and "other clients" not in html


def test_why_shown_only_when_unsure(client, ws, people):
    from core.models import Triage
    c = pending_reply(ws)
    Triage.objects.create(comment=c, decision="reply", category="dates", confidence=0.95, rationale="SURE-RATIONALE")
    client.force_login(people.approver)
    assert "SURE-RATIONALE" not in client.get(f"/w/bri-10day/inbox/{c.pk}/").content.decode()
    Triage.objects.create(comment=c, decision="reply", category="dates", confidence=0.6, rationale="UNSURE-RATIONALE")
    assert "UNSURE-RATIONALE" in client.get(f"/w/bri-10day/inbox/{c.pk}/").content.decode()


# --- hand-off ----------------------------------------------------------------------

def test_editor_asks_to_approve_and_it_lands_on_the_approver(client, ws, people, editor):
    c = pending_reply(ws)
    html = new_inbox(client, editor, c=c.pk).content.decode()
    assert "Ask to approve" in html and 'data-key="a"' not in html  # editors can't send

    approver_m = Membership.objects.get(workspace=ws, user=people.approver)
    r = client.post(f"/w/bri-10day/inbox/{c.pk}/assign/",
                    {"member": approver_m.pk, "note": "Check the date", "final_text": "Registration opens Jan 5!"},
                    HTTP_X_MIND="1")
    assert r.json()["ok"]
    c.refresh_from_db()
    assert (c.assigned_to, c.assigned_by, c.assign_note) == (people.approver, editor, "Check the date")
    assert c.actions.get(status=ActionStatus.PENDING).draft.text == "Registration opens Jan 5!"  # their edit is kept

    mine = new_inbox(client, people.approver, tab="mine").content.decode()
    assert "asked you" in mine and f'data-pk="{c.pk}"' in mine

    # approving clears the hand-off
    a = c.actions.get(status=ActionStatus.PENDING)
    pipeline.approve(a, people.approver)
    c.refresh_from_db()
    assert c.assigned_to is None


def test_cannot_ask_someone_who_cannot_approve(client, ws, people, editor):
    c = pending_reply(ws)
    viewer_m = Membership.objects.get(workspace=ws, user=people.viewer)
    client.force_login(editor)
    r = client.post(f"/w/bri-10day/inbox/{c.pk}/assign/", {"member": viewer_m.pk}, HTTP_X_MIND="1")
    assert r.status_code == 403


def test_waiting_a_while_is_flagged(client, ws, people, editor):
    from datetime import timedelta
    from django.utils import timezone
    c = pending_reply(ws)
    pipeline.ask_to_approve(c, editor, people.approver)
    Comment.objects.filter(pk=c.pk).update(assigned_at=timezone.now() - timedelta(hours=6))
    html = new_inbox(client, people.senior, c=c.pk).content.decode()
    assert "Waiting on approver" in html and "hasn't got to this in 6h" in html and "dot outline" in html


# --- batches -----------------------------------------------------------------------

def test_batch_approve_hide_and_skip(client, ws, people):
    a1, a2, a3 = (pending_reply(ws, f"q{i}", f"C{i}") for i in range(3))
    client.force_login(people.approver)
    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "approve", "ids": [a1.pk, a2.pk]}, HTTP_X_MIND="1").json()
    assert r["ok"] and sorted(r["done"]) == sorted([a1.pk, a2.pk]) and "Test mode" in r["message"]
    batch = Action.objects.filter(comment=a1).get().batch
    assert batch and Action.objects.filter(batch=batch, status=ActionStatus.APPROVED).count() == 2

    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "hide", "ids": [a3.pk]}, HTTP_X_MIND="1").json()
    assert r["done"] == [a3.pk]
    assert set(a3.actions.values_list("type", "status")) == {("reply", "rejected"), ("hide", "approved")}
    assert AuditEvent.objects.filter(event="batch.approved").count() == 2


def test_batches_are_approvers_only(client, ws, people, editor):
    c = pending_reply(ws)
    client.force_login(editor)
    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "approve", "ids": [c.pk]}, HTTP_X_MIND="1")
    assert r.status_code == 403
    assert c.actions.get().status == ActionStatus.PENDING


def test_delete_needs_the_confirmation_step(client, ws, people):
    c = pending_reply(ws)
    client.force_login(people.approver)
    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "delete", "ids": [c.pk]}, HTTP_X_MIND="1")
    assert r.status_code == 400 and not c.actions.filter(type=ActionType.DELETE).exists()
    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "delete", "ids": [c.pk], "confirm": "delete"}, HTTP_X_MIND="1")
    assert r.json()["ok"]
    assert c.actions.get(type=ActionType.DELETE).status == ActionStatus.APPROVED


def test_comments_from_another_client_are_ignored(client, ws, people):
    c = pending_reply(ws)
    client.force_login(people.approver)
    r = client.post("/w/bri-10day/inbox/batch/", {"verb": "approve", "ids": [c.pk + 999]}, HTTP_X_MIND="1").json()
    assert r["done"] == []


# --- sending: delete, pacing, back-off -------------------------------------------------

class PacedGraph:
    calls, usage = [], 0

    def __init__(self, token, workspace=None):
        self.last_usage = PacedGraph.usage

    def fb_reply(self, cid, msg):
        PacedGraph.calls.append(("reply", cid))
        return {"id": "R"}

    def fb_set_hidden(self, cid, hidden):
        PacedGraph.calls.append(("hide", cid))
        return {"success": True}

    def delete_comment(self, cid):
        PacedGraph.calls.append(("delete", cid))
        return {"success": True}


@pytest.fixture
def live(settings):
    settings.LIVE_ACTIONS_ENABLED = True
    settings.LIVE_WORKSPACES = ["bri-10day"]
    PacedGraph.calls, PacedGraph.usage = [], 0
    jobs._paused_until = None
    yield
    jobs._paused_until = None


def _approved(ws, people, n, verb="hide"):
    cs = [make_comment(ws, f"spam {i}", f"S{i}") for i in range(n)]
    pipeline.batch_act(ws, people.approver, cs, verb)
    return cs


def test_worker_sends_one_every_two_seconds(ws, people, live):
    cs = _approved(ws, people, 3, "delete")
    waits = []
    assert jobs.execute_approved(sleep=waits.append, client_factory=PacedGraph) == 3
    assert [c[0] for c in PacedGraph.calls] == ["delete"] * 3
    assert waits == [2.0, 2.0, 2.0]
    assert all(Comment.objects.get(pk=c.pk).state == CommentState.DELETED for c in cs)


def test_worker_backs_off_when_meta_says_slow_down(ws, people, live):
    _approved(ws, people, 3)
    PacedGraph.usage = 90
    assert jobs.execute_approved(sleep=lambda s: None, client_factory=PacedGraph) == 1
    assert jobs.execute_approved(sleep=lambda s: None, client_factory=PacedGraph) == 0  # paused
    assert AuditEvent.objects.filter(event="pacing.paused").exists()
    assert Action.objects.filter(status=ActionStatus.APPROVED).count() == 2  # still queued, not lost


def test_worker_does_not_wait_in_test_mode(ws, people, settings):
    settings.LIVE_ACTIONS_ENABLED = False
    _approved(ws, people, 3)
    waits = []
    assert jobs.execute_approved(sleep=waits.append, client_factory=PacedGraph) == 0
    assert waits == []


def test_graph_delete_is_guarded_by_the_live_switches(settings):
    settings.LIVE_ACTIONS_ENABLED = False
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok", workspace="bri-10day").delete_comment("C1")
    settings.LIVE_ACTIONS_ENABLED, settings.LIVE_WORKSPACES = True, []
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok", workspace="bri-10day").delete_comment("C1")


def test_graph_delete_sends_a_delete_and_reads_usage(settings):
    settings.LIVE_ACTIONS_ENABLED, settings.LIVE_WORKSPACES = True, ["bri-10day"]
    seen = {}

    def handler(request):
        seen["method"], seen["path"] = request.method, request.url.path
        return httpx.Response(200, json={"success": True},
                              headers={"x-app-usage": json.dumps({"call_count": 12, "total_time": 40})})
    g = GraphClient("tok", workspace="bri-10day", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert g.delete_comment("C1") == {"success": True}
    assert seen["method"] == "DELETE" and seen["path"].endswith("/C1")
    assert g.last_usage == 40


def test_usage_headers():
    assert usage_percent({}) == 0
    assert usage_percent({"x-business-use-case-usage": json.dumps({"123": [{"call_count": 81, "total_time": 3}]})}) == 81
    assert usage_percent({"x-page-usage": "not json"}) == 0


# --- failure states ------------------------------------------------------------------

def test_failed_action_shows_and_can_be_retried(client, ws, people):
    c = make_comment(ws)
    a = Action.objects.create(comment=c, type=ActionType.HIDE, status=ActionStatus.FAILED, error="(#200) Permissions error")
    html = new_inbox(client, people.approver, c=c.pk).content.decode()
    assert "go through" in html and "Permissions error" in html
    assert client.post(f"/w/bri-10day/inbox/actions/{a.pk}/retry/", HTTP_X_MIND="1").json()["ok"]
    a.refresh_from_db()
    assert (a.status, a.error) == (ActionStatus.APPROVED, "")


def test_expired_connection_banner(client, ws, people):
    Connection.objects.filter(workspace=ws).update(status=ConnectionStatus.EXPIRED)
    html = new_inbox(client, people.approver).content.decode()
    assert "connection has expired" in html and "Reconnect" in html


def test_escalation_is_urgent_and_counts_as_mine(client, ws, people):
    c = make_comment(ws, "My son hasn't called in two days")
    Escalation.objects.create(comment=c, reason="Safety", assignee=people.senior)
    html = new_inbox(client, people.senior, tab="mine").content.decode()
    assert "Needs a person now" in html and "You have it" in html and " keep\"" in html


def test_phone_view_keeps_only_mine_and_urgent(client, ws, people):
    pending_reply(ws)
    html = new_inbox(client, people.approver).content.decode()
    assert ".li:not(.keep){display:none}" in html and "On the phone you see what's yours" in html
