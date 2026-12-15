"""Sign in with Google: existing users only, and only with a verified email Google vouches for."""

import base64
import json
import time

import pytest
from django.contrib.auth import get_user_model

from core import google_auth


@pytest.fixture(autouse=True)
def _google(settings):
    settings.GOOGLE_CLIENT_ID = "cid.apps.googleusercontent.com"
    settings.GOOGLE_CLIENT_SECRET = "test-secret"
    settings.PUBLIC_BASE_URL = "https://mind.example"


def _token(**over):
    claims = {"aud": "cid.apps.googleusercontent.com", "iss": "https://accounts.google.com",
              "exp": int(time.time()) + 300, "email": "Galit@Example.com", "email_verified": True, **over}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"x.{body}.sig"


class FakeResp:
    def __init__(self, token):
        self.token = token

    def raise_for_status(self):
        pass

    def json(self):
        return {"id_token": self.token}


def _run(client, monkeypatch, token, state_ok=True):
    sent = {}

    def fake_post(url, data, timeout):
        sent.update(data)
        return FakeResp(token)

    monkeypatch.setattr(google_auth.httpx, "post", fake_post)
    r = client.get("/accounts/google/?next=/w/")
    assert r.status_code == 302 and r["Location"].startswith(google_auth.AUTH_URL)
    state = client.session["google_state"]
    r = client.get("/accounts/google/callback/", {"state": state if state_ok else "nope", "code": "abc"})
    return r, sent


@pytest.mark.django_db
def test_existing_user_signs_in(client, monkeypatch):
    get_user_model().objects.create_user("galit", "galit@example.com", "pw-long-enough-1")
    r, sent = _run(client, monkeypatch, _token())
    assert r.status_code == 302 and r["Location"] == "/w/"
    assert sent["redirect_uri"] == "https://mind.example/accounts/google/callback/"
    assert client.session.get("_auth_user_id")


@pytest.mark.django_db
def test_unknown_email_is_refused_and_no_account_made(client, monkeypatch):
    r, _ = _run(client, monkeypatch, _token(email="stranger@gmail.com"))
    assert r["Location"] == "/accounts/login/" and not client.session.get("_auth_user_id")
    assert get_user_model().objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [{"email_verified": False}, {"aud": "someone-else"},
                                 {"iss": "evil.example"}, {"exp": 1}])
def test_unconfirmed_tokens_are_refused(client, monkeypatch, bad):
    get_user_model().objects.create_user("galit", "galit@example.com", "pw-long-enough-1")
    r, _ = _run(client, monkeypatch, _token(**bad))
    assert not client.session.get("_auth_user_id")


@pytest.mark.django_db
def test_wrong_state_is_refused(client, monkeypatch):
    get_user_model().objects.create_user("galit", "galit@example.com", "pw-long-enough-1")
    r, sent = _run(client, monkeypatch, _token(), state_ok=False)
    assert not client.session.get("_auth_user_id") and not sent


@pytest.mark.django_db
def test_button_shows_only_when_configured(client, settings):
    assert "Sign in with Google" in client.get("/accounts/login/").content.decode()
    settings.GOOGLE_CLIENT_SECRET = ""
    assert "Sign in with Google" not in client.get("/accounts/login/").content.decode()
