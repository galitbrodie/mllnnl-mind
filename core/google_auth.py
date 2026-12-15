"""Sign in with Google, for people who already have an account in mind.

Nobody can create an account this way: Google only proves which email
address someone owns, and we let them in only if an active user here has
that email. Admins add people in /admin as before.

The ID token comes straight from Google's token endpoint over HTTPS, using
our client secret, so (per Google's OpenID Connect docs) its claims can be
read without checking the signature. We still check audience, issuer,
expiry and email_verified.
"""

import base64
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


def enabled() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def redirect_uri() -> str:
    return f"{settings.PUBLIC_BASE_URL}/accounts/google/callback/"


def start(request):
    if not enabled():
        return redirect("login")
    state = secrets.token_urlsafe(24)
    nxt = request.GET.get("next", "")
    request.session["google_state"] = state
    request.session["google_next"] = nxt if url_has_allowed_host_and_scheme(nxt, {request.get_host()}) else ""
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": "openid email",
        "state": state,
        "prompt": "select_account",
    }
    return redirect(f"{AUTH_URL}?{urlencode(params)}")


def _claims(id_token: str) -> dict:
    payload = id_token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def _fail(request, text):
    messages.error(request, text)
    return redirect("login")


def callback(request):
    if not enabled():
        return redirect("login")
    state = request.session.pop("google_state", None)
    nxt = request.session.pop("google_next", "") or "/w/"
    if not state or request.GET.get("state") != state:
        return _fail(request, "That sign-in link had expired. Try again.")
    if request.GET.get("error") or not request.GET.get("code"):
        return _fail(request, "Google sign-in was cancelled.")
    try:
        r = httpx.post(TOKEN_URL, data={
            "code": request.GET["code"],
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code",
        }, timeout=10)
        r.raise_for_status()
        claims = _claims(r.json()["id_token"])
    except Exception:
        log.warning("Google token exchange failed", exc_info=False)
        return _fail(request, "Google didn't confirm the sign-in. Try again in a minute.")
    if (claims.get("aud") != settings.GOOGLE_CLIENT_ID or claims.get("iss") not in ISSUERS
            or int(claims.get("exp", 0)) < time.time() or not claims.get("email_verified")):
        return _fail(request, "Google didn't confirm that email address.")
    email = claims.get("email", "").strip().lower()
    users = list(get_user_model().objects.filter(email__iexact=email, is_active=True)[:2])
    if len(users) != 1:
        log.info("Google sign-in refused: no single active user for that email")
        return _fail(request, f"There's no mind account for {email}. Ask an admin to add you, using that email.")
    login(request, users[0], backend="django.contrib.auth.backends.ModelBackend")
    return redirect(nxt)
