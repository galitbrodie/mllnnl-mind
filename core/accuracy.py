"""Read-only check of the AI against comments an account has already dealt with.

It reads recent posts and comments from Meta, asks the AI what it would have done
with each one, and compares that with what the account actually did (replied,
hid, or left it). Nothing is posted, hidden or saved as a comment: the Post and
Comment objects handed to the AI are never saved. The only thing written is one
AccuracyRun row holding the results, so a person can label them in the app.

By default it only runs on mllnnl's own test Page and its linked Instagram.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone as dt_tz

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from meta.graph import GraphClient

from . import ai
from .models import AccuracyRun, Asset, AssetKind, Comment, Post, Workspace

# What the AI decided, matched to what the account did.
AI_TO_ACTUAL = {"reply": "replied", "hide": "hidden", "leave": "none"}
LABELS = {"reply": "Reply", "leave": "Leave it", "hide": "Hide", "person": "Send to a person"}
AI_TO_LABEL = {"reply": "reply", "leave": "leave", "hide": "hide", "escalate": "person"}


class NotAllowed(Exception):
    pass


def check_allowed(ws: Workspace, allow_client: bool = False) -> list[Asset]:
    assets = list(Asset.objects.filter(workspace=ws, is_active=True,
                                       kind__in=[AssetKind.FACEBOOK_PAGE, AssetKind.INSTAGRAM_ACCOUNT]))
    if not assets:
        raise NotAllowed(f"{ws.name} has no connected Facebook Page or Instagram account.")
    pages = [a for a in assets if a.kind == AssetKind.FACEBOOK_PAGE]
    if not allow_client and (len(pages) != 1 or pages[0].external_id != settings.META_TEST_PAGE_ID):
        raise NotAllowed(f"{ws.name} isn't mllnnl's own test Page. Use --allow-client only once the "
                         f"client has given the go-ahead.")
    return assets


def _when(value: str):
    return parse_datetime(value.replace("+0000", "+00:00")) if value else timezone.now()


def fetch(assets: list[Asset], *, days: int, limit: int, client_factory=None) -> list[dict]:
    """Recent top-level comments, newest first, with what the account did about each."""
    client_factory = client_factory or GraphClient
    since = datetime.now(dt_tz.utc) - timedelta(days=days)
    found = []
    for asset in assets:
        g = client_factory(asset.access_token)
        if asset.kind == AssetKind.FACEBOOK_PAGE:
            for post in g.page_feed_with_comments(asset.external_id, since=int(since.timestamp())):
                for c in (post.get("comments") or {}).get("data", []):
                    if (c.get("from") or {}).get("id") == asset.external_id or not c.get("message"):
                        continue
                    replied = any((r.get("from") or {}).get("id") == asset.external_id
                                  for r in (c.get("comments") or {}).get("data", []))
                    found.append({"asset": asset, "platform": "Facebook", "id": c["id"], "text": c["message"],
                                  "at": _when(c.get("created_time")), "caption": post.get("message", ""),
                                  "permalink": post.get("permalink_url", ""),
                                  "actual": "hidden" if c.get("is_hidden") else "replied" if replied else "none"})
        else:
            handle = asset.name.lstrip("@").lower()
            for post in g.ig_media_with_comments(asset.external_id):
                for c in (post.get("comments") or {}).get("data", []):
                    if (c.get("username") or "").lower() == handle or not c.get("text"):
                        continue
                    at = _when(c.get("timestamp"))
                    if at < since:
                        continue
                    replied = any((r.get("username") or "").lower() == handle
                                  for r in (c.get("replies") or {}).get("data", []))
                    found.append({"asset": asset, "platform": "Instagram", "id": c["id"], "text": c["text"],
                                  "at": at, "caption": post.get("caption", ""), "permalink": post.get("permalink", ""),
                                  "actual": "hidden" if c.get("hidden") else "replied" if replied else "none"})
    found.sort(key=lambda x: x["at"], reverse=True)
    return found[:limit]


def judge(found: list[dict]) -> list[dict]:
    """Ask the AI about each comment, without saving anything."""
    items = []
    for f in found:
        post = Post(asset=f["asset"], external_id="accuracy-check", caption=f["caption"] or "")
        comment = Comment(post=post, external_id=f["id"], text=f["text"], commented_at=f["at"])
        r = ai.triage(comment)
        items.append({
            "id": f["id"], "platform": f["platform"], "text": f["text"], "permalink": f["permalink"],
            "at": f["at"].isoformat(), "actual": f["actual"], "label": "",
            "ai": {"decision": r.decision, "category": r.category, "confidence": round(r.confidence, 2),
                   "draft": r.reply_draft, "rationale": r.rationale},
        })
    return items


def summarize(items: list[dict]) -> dict:
    """Agreement with what the account did, and with people's labels where given."""
    def pct(a, b):
        return round(100 * a / b) if b else None

    # Against what the account did. "Send to a person" is counted on its own, never as a miss.
    judged = [i for i in items if i["ai"]["decision"] in AI_TO_ACTUAL]
    agree = [i for i in judged if AI_TO_ACTUAL[i["ai"]["decision"]] == i["actual"]]
    labelled = [i for i in items if i.get("label")]
    label_agree = [i for i in labelled if AI_TO_LABEL.get(i["ai"]["decision"]) == i["label"]]

    # How often it's right at each confidence level, from labels: what a batch threshold would catch.
    bands = []
    for floor in (0.95, 0.9, 0.85, 0.8):
        sure = [i for i in labelled if i["ai"]["confidence"] >= floor]
        ok = [i for i in sure if AI_TO_LABEL.get(i["ai"]["decision"]) == i["label"]]
        bands.append({"floor": floor, "count": len(sure), "right": len(ok), "pct": pct(len(ok), len(sure))})

    mismatch = Counter(f'{i["ai"]["decision"]}→{i["actual"]}' for i in judged if i not in agree)
    return {
        "total": len(items),
        "escalated": len(items) - len(judged),
        "vs_account": {"count": len(judged), "agree": len(agree), "pct": pct(len(agree), len(judged))},
        "vs_labels": {"count": len(labelled), "agree": len(label_agree), "pct": pct(len(label_agree), len(labelled))},
        "bands": bands,
        "top_mismatches": mismatch.most_common(3),
        "suggested_threshold": next((b["floor"] for b in reversed(bands)
                                     if b["count"] >= 10 and b["pct"] is not None and b["pct"] >= 98), None),
    }


def run(ws: Workspace, *, days: int = 28, limit: int = 100, allow_client: bool = False,
        client_factory=None) -> AccuracyRun:
    assets = check_allowed(ws, allow_client)
    items = judge(fetch(assets, days=days, limit=limit, client_factory=client_factory))
    return AccuracyRun.objects.create(workspace=ws, params={"days": days, "limit": limit}, items=items,
                                      summary=summarize(items))
