"""Checks that requests really come from Meta."""

import base64
import hashlib
import hmac
import json


def verify_webhook_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """Check the X-Hub-Signature-256 header Meta sends with every webhook."""
    if not header or not app_secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def parse_signed_request(signed_request: str, app_secret: str) -> dict | None:
    """Decode the signed_request Meta posts to deletion and deauthorize callbacks.

    Returns the payload, or None if the signature is missing or wrong.
    """
    if not signed_request or not app_secret or "." not in signed_request:
        return None
    encoded_sig, payload = signed_request.split(".", 1)
    try:
        sig = _b64url_decode(encoded_sig)
        data = json.loads(_b64url_decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if str(data.get("algorithm", "")).upper() != "HMAC-SHA256":
        return None
    expected = hmac.new(app_secret.encode(), payload.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    return data
