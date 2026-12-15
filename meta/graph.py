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


def inbox_allowed(slug: str) -> bool:
    """May this workspace receive comments (webhook subscription and the worker's check)?"""
    return bool(slug) and (slug in settings.INBOX_WORKSPACES
                           or (settings.LIVE_ACTIONS_ENABLED and slug in settings.LIVE_WORKSPACES))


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


def usage_percent(headers) -> int:
    """The highest rate-limit use Meta reports in its usage headers, 0-100."""
    import json
    worst = 0
    for name in ("x-app-usage", "x-page-usage", "x-business-use-case-usage", "x-ad-account-usage"):
        raw = headers.get(name)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        blocks = [b for v in data.values() for b in (v if isinstance(v, list) else [v])] \
            if name == "x-business-use-case-usage" else [data]
        for b in blocks:
            if isinstance(b, dict):
                for k in ("call_count", "total_cputime", "total_time"):
                    if isinstance(b.get(k), (int, float)):
                        worst = max(worst, int(b[k]))
    return worst


class GraphClient:
    last_usage = 0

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
        self.last_usage = usage_percent(resp.headers)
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

    def _write(self, path: str, method: str = "post", **data) -> dict:
        if not settings.LIVE_ACTIONS_ENABLED:
            raise LiveActionsDisabled(f"Blocked write to {path}: LIVE_ACTIONS_ENABLED is off")
        if not self.workspace or self.workspace not in settings.LIVE_WORKSPACES:
            raise LiveActionsDisabled(f"Blocked write to {path}: workspace '{self.workspace}' is not in LIVE_WORKSPACES")
        url = f"{self.base}/{path.lstrip('/')}"
        if method == "delete":
            return self._handle(self.http.delete(url, params=self._params(data)))
        return self._handle(self.http.post(url, data=self._params(data)))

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

    def page_feed_with_comments(self, page_id: str, *, since: int | None = None, posts: int = 25) -> list[dict]:
        """Recent Page posts with their top-level comments and who replied to each (read only)."""
        params = {"fields": "id,message,permalink_url,created_time,"
                            "comments.limit(100){id,message,from,created_time,is_hidden,comments.limit(25){from}}",
                  "limit": posts}
        if since:
            params["since"] = since
        return self.get(f"{page_id}/feed", **params).get("data", [])

    def ig_media_with_comments(self, ig_id: str, *, posts: int = 25) -> list[dict]:
        """Recent Instagram posts with their comments and who replied to each (read only)."""
        return self.get(f"{ig_id}/media", fields="id,caption,permalink,timestamp,"
                        "comments.limit(100){id,text,username,timestamp,hidden,replies{username}}",
                        limit=posts).get("data", [])

    # --- writes (guarded) ----------------------------------------------------

    def fb_reply(self, comment_id: str, message: str) -> dict:
        return self._write(f"{comment_id}/comments", message=message)

    def fb_set_hidden(self, comment_id: str, hidden: bool) -> dict:
        return self._write(comment_id, is_hidden="true" if hidden else "false")

    def ig_reply(self, comment_id: str, message: str) -> dict:
        return self._write(f"{comment_id}/replies", message=message)

    def ig_set_hidden(self, comment_id: str, hidden: bool) -> dict:
        return self._write(comment_id, hide="true" if hidden else "false")

    def delete_comment(self, comment_id: str) -> dict:
        """Delete a Facebook or Instagram comment. Can't be undone."""
        return self._write(comment_id, method="delete")

    def subscribe_page(self, page_id: str) -> dict:
        """Ask Meta to send this Page's comments to mind. Changes nothing anyone sees on the Page,
        so it needs only the workspace in INBOX_WORKSPACES (or fully live), not the live switches."""
        if not inbox_allowed(self.workspace or ""):
            raise LiveActionsDisabled(f"Blocked subscribe for {page_id}: workspace '{self.workspace}' "
                                      "is not in INBOX_WORKSPACES or LIVE_WORKSPACES")
        return self._handle(self.http.post(f"{self.base}/{page_id}/subscribed_apps",
                                           data=self._params({"subscribed_fields": "feed"})))


def app_access_token() -> str:
    return f"{settings.META_APP_ID}|{settings.META_APP_SECRET}"
