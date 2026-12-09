"""Thin client for the Meta Graph API.

Read calls run whenever we hold a token. Every call that changes something on
Facebook or Instagram (reply, hide, subscribe) goes through `_write`, which
refuses unless settings.LIVE_ACTIONS_ENABLED is true. That switch is Galit's.
"""

import hashlib
import hmac
import logging

import httpx
from django.conf import settings

log = logging.getLogger(__name__)


class LiveActionsDisabled(Exception):
    """Raised when code tries to change something on Meta while the switch is off."""


class GraphError(Exception):
    def __init__(self, message, code=None, subcode=None, status=None):
        super().__init__(message)
        self.code, self.subcode, self.status = code, subcode, status

    @property
    def token_invalid(self) -> bool:
        # 190 = invalid/expired OAuth token; 102 = session problem.
        return self.code in (190, 102)


class GraphClient:
    def __init__(self, access_token: str, *, http: httpx.Client | None = None, workspace: str | None = None):
        self.token = access_token
        self.workspace = workspace  # slug; writes are allowed only for slugs in LIVE_WORKSPACES
        self.base = f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}"
        self.http = http or httpx.Client(timeout=20)

    # --- plumbing -------------------------------------------------------------

    def _params(self, extra=None):
        params = {"access_token": self.token}
        if settings.META_APP_SECRET:
            params["appsecret_proof"] = hmac.new(
                settings.META_APP_SECRET.encode(), self.token.encode(), hashlib.sha256
            ).hexdigest()
        params.update(extra or {})
        return params

    def _handle(self, resp: httpx.Response) -> dict:
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            raise GraphError(
                err.get("message", f"HTTP {resp.status_code}"),
                code=err.get("code"), subcode=err.get("error_subcode"), status=resp.status_code,
            )
        return data

    def get(self, path: str, **params) -> dict:
        return self._handle(self.http.get(f"{self.base}/{path.lstrip('/')}", params=self._params(params)))

    def _write(self, path: str, **data) -> dict:
        if not settings.LIVE_ACTIONS_ENABLED:
            raise LiveActionsDisabled(f"Blocked write to {path}: LIVE_ACTIONS_ENABLED is off")
        if not self.workspace or self.workspace not in settings.LIVE_WORKSPACES:
            raise LiveActionsDisabled(f"Blocked write to {path}: workspace '{self.workspace}' is not in LIVE_WORKSPACES")
        return self._handle(self.http.post(f"{self.base}/{path.lstrip('/')}", data=self._params(data)))

    # --- reads ------------------------------------------------------------------

    def debug_token(self, app_token: str) -> dict:
        """Check a token. Uses the app token (app_id|app_secret) as the caller."""
        resp = self.http.get(
            f"{self.base}/debug_token", params={"input_token": self.token, "access_token": app_token}
        )
        return self._handle(resp).get("data", {})

    def list_pages(self) -> list[dict]:
        data = self.get("me/accounts", fields="id,name,access_token,instagram_business_account{id,username}")
        return data.get("data", [])

    def fb_comment(self, comment_id: str) -> dict:
        return self.get(comment_id, fields="id,message,from,created_time,parent{id},is_hidden,permalink_url")

    def fb_post(self, post_id: str) -> dict:
        return self.get(post_id, fields="id,message,permalink_url,created_time")

    def ig_comment(self, comment_id: str) -> dict:
        return self.get(comment_id, fields="id,text,username,from,timestamp,hidden,media{id},parent_id")

    def ig_media(self, media_id: str) -> dict:
        return self.get(media_id, fields="id,caption,permalink,timestamp")

    # --- writes (guarded) ----------------------------------------------------

    def fb_reply(self, comment_id: str, message: str) -> dict:
        return self._write(f"{comment_id}/comments", message=message)

    def fb_set_hidden(self, comment_id: str, hidden: bool) -> dict:
        return self._write(comment_id, is_hidden="true" if hidden else "false")

    def ig_reply(self, comment_id: str, message: str) -> dict:
        return self._write(f"{comment_id}/replies", message=message)

    def ig_set_hidden(self, comment_id: str, hidden: bool) -> dict:
        return self._write(comment_id, hide="true" if hidden else "false")

    def subscribe_page(self, page_id: str) -> dict:
        return self._write(f"{page_id}/subscribed_apps", subscribed_fields="feed")


def app_access_token() -> str:
    return f"{settings.META_APP_ID}|{settings.META_APP_SECRET}"
