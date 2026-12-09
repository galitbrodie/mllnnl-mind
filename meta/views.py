"""Endpoints Meta calls: webhooks, data deletion and deauthorize callbacks."""

import json
import logging
import secrets

from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.models import Comment, CommentState, DeletionRequest, audit

from .models import WebhookEvent
from .signing import parse_signed_request, verify_webhook_signature

log = logging.getLogger(__name__)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def webhook(request):
    if request.method == "GET":
        # Meta's one-time subscription check.
        token = settings.META_WEBHOOK_VERIFY_TOKEN
        if (
            request.GET.get("hub.mode") == "subscribe"
            and token
            and secrets.compare_digest(request.GET.get("hub.verify_token", ""), token)
        ):
            return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
        return HttpResponseForbidden("Verification failed")

    if not verify_webhook_signature(
        request.body, request.headers.get("X-Hub-Signature-256"), settings.META_APP_SECRET
    ):
        log.warning("Rejected webhook with bad signature")
        return HttpResponseForbidden("Bad signature")

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return HttpResponseBadRequest("Invalid JSON")

    WebhookEvent.objects.create(object_type=str(payload.get("object", ""))[:50], payload=payload)
    _apply_removals(payload)
    # Triage and drafting happen in the background worker (Phase 1), never here:
    # Meta expects a fast 200.
    return HttpResponse("ok")


def _apply_removals(payload: dict) -> None:
    """When a commenter deletes their comment, blank our copy right away."""
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            if value.get("item") == "comment" and value.get("verb") == "remove":
                comment_id = value.get("comment_id")
                for c in Comment.objects.filter(external_id=comment_id):
                    c.state = CommentState.DELETED
                    c.redact_commenter_data()
                    c.save()
                    audit("comment.deleted_by_author", workspace=c.post.asset.workspace,
                          actor_label="meta-webhook", obj=c)


def _status_url(code: str) -> str:
    return f"{settings.PUBLIC_BASE_URL}/meta/deletion-status/{code}/"


@csrf_exempt
@require_POST
def data_deletion(request):
    """Meta's data deletion callback. Must return a status URL and confirmation code."""
    data = parse_signed_request(request.POST.get("signed_request", ""), settings.META_APP_SECRET)
    if not data or not data.get("user_id"):
        return HttpResponseBadRequest("Invalid signed_request")

    user_id = str(data["user_id"])
    code = secrets.token_hex(10)
    req = DeletionRequest.objects.create(confirmation_code=code, platform_user_id=user_id)

    count = 0
    for c in Comment.objects.filter(author_external_id=user_id):
        c.redact_commenter_data()
        c.save()
        count += 1
    req.status = "completed"
    req.records_redacted = count
    req.completed_at = timezone.now()
    req.save()
    # The platform user ID itself is not written to the audit log.
    audit("privacy.data_deletion", actor_label="meta-callback", obj=req, records_redacted=count)
    return JsonResponse({"url": _status_url(code), "confirmation_code": code})


@require_GET
def deletion_status(request, code):
    req = get_object_or_404(DeletionRequest, confirmation_code=code)
    return render(request, "pages/deletion_status.html", {"req": req})


@csrf_exempt
@require_POST
def deauthorize(request):
    """Called when someone removes our app from their account."""
    data = parse_signed_request(request.POST.get("signed_request", ""), settings.META_APP_SECRET)
    if not data:
        return HttpResponseBadRequest("Invalid signed_request")
    audit("meta.app_deauthorized", actor_label="meta-callback")
    # Connections using this person's token will fail their next health check and
    # alert the team; the daily check (Phase 1) marks them expired.
    return HttpResponse("ok")
