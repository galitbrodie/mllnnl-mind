"""The read-only AI accuracy check. Meta and the AI are faked; nothing touches the network."""

import json
from datetime import datetime, timedelta, timezone as dt_tz
from io import StringIO
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command

from core import accuracy, ai
from core.models import AccuracyRun, Action, Asset, AssetKind, Comment, Connection, Membership, Platform, Post, Role, Workspace

TEST_PAGE = "524083294368914"


@pytest.fixture(autouse=True)
def base_settings(settings):
    settings.META_TEST_PAGE_ID = TEST_PAGE
    settings.LIVE_ACTIONS_ENABLED = False
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


def _ws(slug, page_id):
    w = Workspace.objects.create(name=slug, slug=slug)
    conn = Connection.objects.create(workspace=w, platform=Platform.FACEBOOK, label="sys", access_token="t")
    Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.FACEBOOK_PAGE, external_id=page_id,
                         name="mllnnl", access_token="page-tok")
    Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.INSTAGRAM_ACCOUNT, external_id="IG9",
                         name="@mllnnl", access_token="page-tok")
    return w


@pytest.fixture
def own(db):
    return _ws("mllnnl-test", TEST_PAGE)


def _now(days_ago=1):
    return (datetime.now(dt_tz.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S+0000")


class FakeGraph:
    def __init__(self, token, workspace=None):
        pass

    def page_feed_with_comments(self, page_id, since=None, posts=25):
        return [{"id": "P1", "message": "Our new reel", "permalink_url": "https://fb/p1", "comments": {"data": [
            {"id": "c-reply", "message": "When's the next drop?", "from": {"id": "U1"}, "created_time": _now(),
             "comments": {"data": [{"from": {"id": page_id}}]}},
            {"id": "c-hidden", "message": "buy followers cheap", "from": {"id": "U2"}, "created_time": _now(),
             "is_hidden": True},
            {"id": "c-none", "message": "🔥🔥", "from": {"id": "U3"}, "created_time": _now()},
            {"id": "c-own", "message": "Thanks!", "from": {"id": page_id}, "created_time": _now()},
        ]}}]

    def ig_media_with_comments(self, ig_id, posts=25):
        return [{"id": "M1", "caption": "Studio day", "permalink": "https://ig/m1", "comments": {"data": [
            {"id": "ig-reply", "text": "love this", "username": "fan", "timestamp": _now(),
             "replies": {"data": [{"username": "mllnnl"}]}},
            {"id": "ig-old", "text": "old one", "username": "fan", "timestamp": _now(days_ago=90)},
        ]}}]


def fake_ai(monkeypatch, decide):
    """`decide(text)` returns the AI's decision for that comment."""
    def _call(model, system, user):
        text = user.split("<comment>")[1].split("</comment>")[0]
        d = decide(text)
        data = {"decision": d, "category": "test", "confidence": 0.95, "language": "en", "rationale": "because",
                "reply_draft": "Thanks!" if d == "reply" else ""}
        return SimpleNamespace(stop_reason="end_turn", model=model,
                               content=[SimpleNamespace(type="text", text=json.dumps(data))])
    monkeypatch.setattr(ai, "_call_model", _call)


DECISIONS = {"When's the next drop?": "reply", "buy followers cheap": "hide", "🔥🔥": "reply", "love this": "escalate"}


def test_check_reads_what_the_account_did_and_saves_nothing_else(own, monkeypatch):
    fake_ai(monkeypatch, DECISIONS.get)
    run = accuracy.run(own, client_factory=FakeGraph)

    by_id = {i["id"]: i for i in run.items}
    assert set(by_id) == {"c-reply", "c-hidden", "c-none", "ig-reply"}  # own comment and 90-day-old one left out
    assert by_id["c-reply"]["actual"] == "replied"
    assert by_id["c-hidden"]["actual"] == "hidden"
    assert by_id["c-none"]["actual"] == "none"
    assert by_id["ig-reply"]["actual"] == "replied"
    assert by_id["c-reply"]["ai"]["draft"] == "Thanks!"

    s = run.summary
    assert s["escalated"] == 1
    assert s["vs_account"] == {"count": 3, "agree": 2, "pct": 67}
    assert s["top_mismatches"] == [["reply→none", 1]] or s["top_mismatches"] == [("reply→none", 1)]
    # Read only: no comments, posts or actions were stored.
    assert (Comment.objects.count(), Post.objects.count(), Action.objects.count()) == (0, 0, 0)
    assert AccuracyRun.objects.count() == 1


def test_client_accounts_are_refused_unless_allowed(db, monkeypatch):
    client_ws = _ws("bri-10day", "999")
    with pytest.raises(accuracy.NotAllowed):
        accuracy.check_allowed(client_ws)
    assert accuracy.check_allowed(client_ws, allow_client=True)
    with pytest.raises(CommandError, match="isn't mllnnl's own test Page"):
        call_command("ai_accuracy_check", "bri-10day")


def test_command_prints_a_summary(own, monkeypatch):
    fake_ai(monkeypatch, DECISIONS.get)
    monkeypatch.setattr(accuracy, "GraphClient", FakeGraph)
    out = StringIO()
    call_command("ai_accuracy_check", "mllnnl-test", stdout=out)
    text = out.getvalue()
    assert "Checked 4 comments" in text and "2 of 3 (67%)" in text and "/w/mllnnl-test/accuracy/" in text


def test_unknown_workspace_lists_the_real_ones(own):
    with pytest.raises(CommandError, match="mllnnl-test"):
        call_command("ai_accuracy_check", "nope")


def test_threshold_needs_enough_right_answers():
    items = [{"ai": {"decision": "reply", "confidence": 0.92}, "actual": "replied", "label": "reply"}] * 12
    items += [{"ai": {"decision": "reply", "confidence": 0.85}, "actual": "none", "label": "leave"}] * 3
    s = accuracy.summarize(items)
    assert s["vs_labels"] == {"count": 15, "agree": 12, "pct": 80}
    assert s["suggested_threshold"] == 0.9  # 0.9 band: 12 of 12 right; 0.85 band: 12 of 15
    assert accuracy.summarize(items[:5])["suggested_threshold"] is None  # too few answers


@pytest.fixture
def admin_client(client, own):
    u = User.objects.create_user("galit", "g@mllnnl.test", "pw-long-enough-1")
    Membership.objects.create(workspace=own, user=u, role=Role.ADMIN)
    client.force_login(u)
    return client


def test_page_saves_labels_and_recomputes(admin_client, own, monkeypatch):
    fake_ai(monkeypatch, DECISIONS.get)
    run = accuracy.run(own, client_factory=FakeGraph)
    r = admin_client.get(f"/w/{own.slug}/accuracy/")
    assert r.status_code == 200 and "What would you have done?" in r.content.decode()

    r = admin_client.post(f"/w/{own.slug}/accuracy/{run.pk}/",
                          {"label_c-reply": "reply", "label_c-none": "leave", "label_c-hidden": "bogus"})
    assert r.status_code == 302
    run.refresh_from_db()
    labels = {i["id"]: i["label"] for i in run.items}
    assert labels == {"c-reply": "reply", "c-none": "leave", "c-hidden": "", "ig-reply": ""}
    assert run.summary["vs_labels"] == {"count": 2, "agree": 1, "pct": 50}


def test_page_is_admins_only(client, own):
    u = User.objects.create_user("ed", "e@mllnnl.test", "pw-long-enough-1")
    Membership.objects.create(workspace=own, user=u, role=Role.APPROVER)
    client.force_login(u)
    assert client.get(f"/w/{own.slug}/accuracy/").status_code == 403


def test_empty_page_explains_how_to_run(admin_client, own):
    r = admin_client.get(f"/w/{own.slug}/accuracy/")
    assert "ai_accuracy_check mllnnl-test" in r.content.decode()
