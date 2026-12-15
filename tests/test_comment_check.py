"""Comments come in for inbox workspaces before anything goes live: webhook subscription and the worker's check."""

from datetime import timedelta

import httpx
import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from core import jobs
from core.models import Asset, AssetKind, Comment, Connection, Membership, Platform, Post, Role, Workspace
from meta.graph import GraphClient, LiveActionsDisabled

PW = "a-long-test-password-1"


@pytest.fixture(autouse=True)
def base(settings):
    settings.LIVE_ACTIONS_ENABLED = False
    settings.LIVE_WORKSPACES = []
    settings.INBOX_WORKSPACES = []
    settings.META_APP_SECRET = "s"
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


@pytest.fixture
def two_ws(db):
    out = {}
    for slug, page, ig in [("mllnnl-test", "524083294368914", "IG77"), ("bri-10day", "PAGE1", "IG1")]:
        w = Workspace.objects.create(name=slug, slug=slug)
        conn = Connection.objects.create(workspace=w, platform=Platform.FACEBOOK, label="sys", access_token="t")
        Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.FACEBOOK_PAGE, external_id=page,
                             name=slug, access_token="page-tok")
        Asset.objects.create(workspace=w, connection=conn, kind=AssetKind.INSTAGRAM_ACCOUNT, external_id=ig,
                             name="@mllnnl" if slug == "mllnnl-test" else "@bri", access_token="page-tok")
        out[slug] = w
    return out


def _recording_client(calls):
    def handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"success": True})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_subscribe_needs_inbox_workspace_but_not_live_switches(settings):
    calls = []
    c = GraphClient("tok", workspace="mllnnl-test", http=_recording_client(calls))
    with pytest.raises(LiveActionsDisabled):
        c.subscribe_page("524083294368914")
    assert calls == []
    settings.INBOX_WORKSPACES = ["mllnnl-test"]
    c.subscribe_page("524083294368914")
    assert calls == [("POST", f"/{settings.META_GRAPH_VERSION}/524083294368914/subscribed_apps")]
    # Posting, hiding and deleting are still blocked: the inbox list doesn't make anything live.
    for write in (lambda: c.fb_reply("C1", "hi"), lambda: c.fb_set_hidden("C1", True), lambda: c.delete_comment("C1")):
        with pytest.raises(LiveActionsDisabled):
            write()
    assert len(calls) == 1


def test_other_workspaces_cannot_subscribe(settings):
    settings.INBOX_WORKSPACES = ["mllnnl-test"]
    with pytest.raises(LiveActionsDisabled):
        GraphClient("tok", workspace="bri-10day", http=_recording_client([])).subscribe_page("PAGE1")


class FakeReads:
    """Graph reads the comment check uses. Records who asked."""
    asked = []

    def __init__(self, token, workspace=None):
        self.workspace = workspace

    def page_feed_with_comments(self, page_id):
        FakeReads.asked.append(("fb", self.workspace))
        now = timezone.now()
        return [
            {"id": f"{page_id}_P1", "message": "Winter trip is open", "permalink_url": "https://fb.test/p1",
             "created_time": (now - timedelta(days=1)).isoformat(),
             "comments": {"data": [
                 {"id": "FBC1", "message": "Testing mind", "from": {"id": "U1", "name": "Galit"},
                  "created_time": (now - timedelta(minutes=5)).isoformat(), "is_hidden": False},
                 {"id": "FBC2", "message": "Hidden one", "from": {"id": "U2", "name": "X"},
                  "created_time": now.isoformat(), "is_hidden": True},
                 {"id": "FBC3", "message": "Very old", "from": {"id": "U3", "name": "Y"},
                  "created_time": (now - timedelta(days=40)).isoformat(), "is_hidden": False},
             ]}},
            {"id": f"{page_id}_P2", "message": "No comments", "created_time": now.isoformat()},
        ]

    def ig_media_with_comments(self, ig_id):
        FakeReads.asked.append(("ig", self.workspace))
        now = timezone.now().isoformat()
        return [{"id": "M1", "caption": "Reel", "permalink": "https://ig.test/m1", "timestamp": now,
                 "comments": {"data": [
                     {"id": "IGC1", "text": "Love this", "username": "someone", "timestamp": now, "hidden": False},
                     {"id": "IGC2", "text": "Thanks!", "username": "mllnnl", "timestamp": now, "hidden": False},
                 ]}}]


def test_check_reads_only_inbox_workspaces_and_adds_new_comments(two_ws, settings):
    settings.INBOX_WORKSPACES = ["mllnnl-test"]
    FakeReads.asked = []
    assert jobs.check_for_comments(client_factory=FakeReads) == 3
    assert {w for _, w in FakeReads.asked} == {"mllnnl-test"}  # the client workspace isn't read
    texts = set(Comment.objects.values_list("text", flat=True))
    assert texts == {"Testing mind", "Love this", "Thanks!"}  # hidden and 40-day-old comments skipped
    assert Comment.objects.get(external_id="IGC2").is_from_brand  # mllnnl's own reply isn't triaged
    post = Post.objects.get(external_id="524083294368914_P1")
    assert post.caption == "Winter trip is open" and post.permalink == "https://fb.test/p1"
    assert jobs.check_for_comments(client_factory=FakeReads) == 0  # nothing twice
    assert Comment.objects.count() == 3


def test_check_does_nothing_when_no_inbox_workspaces(two_ws):
    FakeReads.asked = []
    assert jobs.check_for_comments(client_factory=FakeReads) == 0
    assert FakeReads.asked == [] and not Comment.objects.exists()


def test_accounts_page_tells_the_truth(client, two_ws, settings):
    u = User.objects.create_user("galit", "g@m.test", PW)
    Membership.objects.create(workspace=two_ws["mllnnl-test"], user=u, role=Role.ADMIN)
    client.login(username="galit", password=PW)
    page = client.get("/w/mllnnl-test/settings/connect/").content.decode()
    assert "Not receiving comments yet" in page and "checked every few minutes" not in page
    assert "Turn on live comments" not in page
    settings.INBOX_WORKSPACES = ["mllnnl-test"]
    page = client.get("/w/mllnnl-test/settings/connect/").content.decode()
    assert "Comments are checked every few minutes" in page and "Turn on live comments" in page
    assert "nothing is posted, hidden or deleted" in page
