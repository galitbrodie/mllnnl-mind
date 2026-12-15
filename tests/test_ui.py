"""The redesigned inbox: decisions in place, keyboard-friendly JSON answers, two tabs, plain English."""

import pytest

from core import jobs
from core.models import Action, ActionStatus, Escalation, Workspace
from tests.test_phase1 import fake_ai, make_comment, people, ws  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def _base(settings):
    settings.LIVE_ACTIONS_ENABLED = False
    settings.LIVE_WORKSPACES = []


def _login(client):
    client.login(username="approver", password="pw-long-enough-1")


def test_todo_shows_draft_inline_and_approves_in_place(client, ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws, text="When does it open?")
    jobs.triage_pending()
    _login(client)
    page = client.get("/w/bri-10day/").content.decode()
    action = Action.objects.get()
    assert "When does it open?" in page and "Send reply" in page and action.draft.text in page
    r = client.post(f"/w/bri-10day/actions/{action.pk}/approve/", {"final_text": "Edited."}, HTTP_X_MIND="1")
    assert r.status_code == 200 and r.json() == {"ok": True, "message": "Reply approved. Test mode, so nothing posts."}
    action.refresh_from_db()
    assert action.status == ActionStatus.APPROVED and action.final_text == "Edited."
    assert "All clear" in client.get("/w/bri-10day/").content.decode()
    done = client.get("/w/bri-10day/?tab=done&show=replied").content.decode()
    assert "When does it open?" in done and "not posted, test mode" in done


def test_skip_and_back_to_inbox(client, ws, people, monkeypatch):
    fake_ai(monkeypatch)
    make_comment(ws)
    jobs.triage_pending()
    _login(client)
    action = Action.objects.get()
    r = client.post(f"/w/bri-10day/actions/{action.pk}/reject/", {"next": "/w/bri-10day/?tab=todo"})
    assert r.status_code == 302 and r["Location"] == "/w/bri-10day/?tab=todo"
    r = client.post(f"/w/bri-10day/actions/{action.pk}/reject/", {"next": "https://evil.example/"})
    assert r["Location"].startswith("/w/bri-10day/comments/")


def test_escalations_pinned_with_owner(client, ws, people, monkeypatch):
    fake_ai(monkeypatch, decision="escalate", category="safety", escalation_reason="Safety question")
    make_comment(ws, text="Is it safe?")
    jobs.triage_pending()
    _login(client)
    page = client.get("/w/bri-10day/").content.decode()
    assert "Escalated · needs a person" in page and "Is it safe?" in page and "ve got this" in page
    esc = Escalation.objects.get()
    r = client.post(f"/w/bri-10day/escalations/{esc.pk}/acknowledge/", HTTP_X_MIND="1")
    assert r.json()["ok"]


def test_old_tab_links_still_work(client, ws, people):
    _login(client)
    for tab in ("review", "escalated", "approved", "left", "all", "nonsense"):
        assert client.get(f"/w/bri-10day/?tab={tab}").status_code == 200


def test_one_client_goes_straight_to_its_inbox(client, ws, people):
    _login(client)
    r = client.get("/w/")
    assert r.status_code == 302 and r["Location"].endswith("/w/bri-10day/")
    Workspace.objects.create(name="JFNA", slug="jfna")
    from core.models import Membership, Role
    from django.contrib.auth import get_user_model
    Membership.objects.create(workspace=Workspace.objects.get(slug="jfna"),
                              user=get_user_model().objects.get(username="approver"), role=Role.APPROVER)
    assert client.get("/w/").status_code == 200


def test_empty_client_invites_connecting(client, people):
    from core.models import Membership, Role
    from django.contrib.auth import get_user_model
    w = Workspace.objects.create(name="JFNA", slug="jfna")
    Membership.objects.create(workspace=w, user=get_user_model().objects.get(username="approver"), role=Role.ADMIN)
    page = client.get("/w/jfna/") if client.login(username="approver", password="pw-long-enough-1") else None
    assert "Nothing connected yet" in page.content.decode() and "Connect accounts" in page.content.decode()


def test_history_is_plain_english(client, ws, people, monkeypatch):
    fake_ai(monkeypatch)
    c = make_comment(ws)
    jobs.triage_pending()
    _login(client)
    action = Action.objects.get()
    client.post(f"/w/bri-10day/actions/{action.pk}/approve/", {"final_text": "Hi"})
    page = client.get(f"/w/bri-10day/comments/{c.pk}/").content.decode()
    assert "approved it" in page and "action.approved" not in page


def test_connected_page_is_not_offered_again(client, ws, people, monkeypatch, settings):
    from core import connect as connect_lib
    from core.models import Asset, Membership, Role
    settings.META_SYSTEM_USER_TOKEN = "t"
    Membership.objects.filter(user=people.approver).update(role=Role.ADMIN)
    asset = Asset.objects.filter(workspace=ws, kind="fb_page").first()
    monkeypatch.setattr(connect_lib, "available_pages", lambda *a, **k: [
        {"id": asset.external_id, "name": asset.name, "instagram_business_account": None}])
    _login(client)
    page = client.get("/w/bri-10day/settings/connect/").content.decode()
    assert "already connected" in page and 'name="page"' not in page and ">Connect<" not in page
