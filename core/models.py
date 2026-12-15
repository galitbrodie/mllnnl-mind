"""Data model for the comment platform.

Layout:
  Workspace -> Membership (people and roles)
            -> Connection -> Asset (Facebook Page, Instagram account, TikTok later)
            -> Post -> Comment -> Triage, Draft, Action, Escalation
            -> GuardrailDoc, ExampleReply, Rule, EscalationTopic (client knowledge)
  AuditEvent records every change and is never edited.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from .crypto import EncryptedTextField


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Platform(models.TextChoices):
    FACEBOOK = "facebook", "Facebook"
    INSTAGRAM = "instagram", "Instagram"
    TIKTOK = "tiktok", "TikTok"


# --- Tenancy ----------------------------------------------------------------


class Workspace(TimeStamped):
    """One client program, e.g. Birthright Israel 10-Day."""

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    organization = models.CharField(max_length=200, blank=True, help_text="Parent org, e.g. Birthright Israel")
    is_active = models.BooleanField(default=True)
    # Billing placeholders for self-serve later. Not used yet.
    billing_customer_id = models.CharField(max_length=100, blank=True)
    plan = models.CharField(max_length=50, blank=True)

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    APPROVER = "approver", "Approver"
    EDITOR = "editor", "Editor (can edit drafts, cannot approve)"
    VIEWER = "viewer", "Viewer"


class Membership(TimeStamped):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    receives_escalations = models.BooleanField(default=False)

    class Meta:
        unique_together = [("workspace", "user")]

    @property
    def can_approve(self) -> bool:
        return self.role in {Role.ADMIN, Role.APPROVER}

    def __str__(self):
        return f"{self.user} in {self.workspace} ({self.role})"


class WorkspaceSettings(TimeStamped):
    workspace = models.OneToOneField(Workspace, on_delete=models.CASCADE, related_name="settings")
    languages = models.JSONField(default=list, help_text='e.g. ["en", "he"]')
    # Categories that may skip human approval. Empty by default: everything needs a person.
    auto_approve_categories = models.JSONField(default=list, blank=True)
    ai_model = models.CharField(max_length=100, blank=True, help_text="Blank = platform default")
    escalation_reminder_hours = models.PositiveIntegerField(
        default=4, help_text="Email again if an escalation is still open after this many hours. 0 = never.")
    notes = models.TextField(blank=True)

    @classmethod
    def for_workspace(cls, workspace):
        obj, _ = cls.objects.get_or_create(workspace=workspace, defaults={"languages": ["en", "he"]})
        return obj


# --- Connections --------------------------------------------------------------


class ConnectionStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    EXPIRING = "expiring", "Expiring soon"
    EXPIRED = "expired", "Expired or revoked"
    DISCONNECTED = "disconnected", "Disconnected"


class Connection(TimeStamped):
    """A token that lets us act for a workspace on one platform."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="connections")
    platform = models.CharField(max_length=20, choices=Platform.choices)
    label = models.CharField(max_length=200, help_text="e.g. mllnnl system user")
    access_token = EncryptedTextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True, help_text="Null = no expiry reported")
    scopes = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=ConnectionStatus.choices, default=ConnectionStatus.ACTIVE)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    def __str__(self):
        return f"{self.workspace} / {self.get_platform_display()} / {self.label}"


class AssetKind(models.TextChoices):
    FACEBOOK_PAGE = "fb_page", "Facebook Page"
    INSTAGRAM_ACCOUNT = "ig_account", "Instagram account"
    TIKTOK_ACCOUNT = "tt_account", "TikTok account"
    AD_ACCOUNT = "ad_account", "Ad account"


class Asset(TimeStamped):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="assets")
    connection = models.ForeignKey(Connection, on_delete=models.PROTECT, related_name="assets")
    kind = models.CharField(max_length=20, choices=AssetKind.choices)
    external_id = models.CharField(max_length=100)
    name = models.CharField(max_length=200)
    # Page tokens are per page, so they live here, encrypted.
    access_token = EncryptedTextField(blank=True)
    webhooks_subscribed = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("kind", "external_id")]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"


# --- Content ------------------------------------------------------------------


class Post(TimeStamped):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="posts")
    external_id = models.CharField(max_length=100)
    is_ad = models.BooleanField(default=False)
    ad_id = models.CharField(max_length=100, blank=True)
    campaign_name = models.CharField(max_length=300, blank=True)
    permalink = models.URLField(max_length=1000, blank=True)
    caption = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("asset", "external_id")]


class CommentState(models.TextChoices):
    VISIBLE = "visible", "Visible"
    HIDDEN = "hidden", "Hidden"
    DELETED = "deleted", "Deleted"


class Comment(TimeStamped):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    external_id = models.CharField(max_length=100)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="replies")
    # Commenter data. Blanked by `redact_commenter_data` on deletion or after retention.
    author_external_id = models.CharField(max_length=100, blank=True)
    author_name = models.CharField(max_length=300, blank=True)
    text = models.TextField(blank=True)
    language = models.CharField(max_length=10, blank=True)
    commented_at = models.DateTimeField()
    state = models.CharField(max_length=20, choices=CommentState.choices, default=CommentState.VISIBLE)
    is_from_brand = models.BooleanField(default=False, help_text="Posted by the client account itself")
    redacted_at = models.DateTimeField(null=True, blank=True)
    # Handing a comment to a teammate to approve ("Ask to approve"). An escalation is the urgent version.
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="assigned_comments")
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    assign_note = models.TextField(blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("post", "external_id")]
        indexes = [models.Index(fields=["commented_at"])]

    @property
    def latest_triage(self):
        triages = list(self.triages.all())  # uses prefetch when present
        return max(triages, key=lambda t: t.created_at) if triages else None

    def redact_commenter_data(self):
        self.author_external_id = ""
        self.author_name = ""
        self.text = ""
        self.redacted_at = timezone.now()


# --- Decisions and actions ----------------------------------------------------


class Decision(models.TextChoices):
    REPLY = "reply", "Reply"
    LEAVE = "leave", "Leave alone"
    HIDE = "hide", "Hide"
    ESCALATE = "escalate", "Escalate"


class Triage(TimeStamped):
    """The AI's call on a comment. A comment can be re-triaged; latest wins."""

    comment = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name="triages")
    decision = models.CharField(max_length=20, choices=Decision.choices)
    category = models.CharField(max_length=100, blank=True, help_text="e.g. question, spam, politics, antisemitism")
    confidence = models.FloatField(null=True, blank=True)
    rationale = models.TextField(blank=True)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.CharField(max_length=50, blank=True)
    rules_applied = models.JSONField(default=list, blank=True)


class Draft(TimeStamped):
    comment = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name="drafts")
    triage = models.ForeignKey(Triage, null=True, blank=True, on_delete=models.SET_NULL)
    text = models.TextField()
    language = models.CharField(max_length=10, blank=True)
    sources = models.JSONField(default=list, blank=True, help_text="Guardrail docs and examples used")
    model = models.CharField(max_length=100, blank=True)


class ActionType(models.TextChoices):
    REPLY = "reply", "Reply"
    HIDE = "hide", "Hide"
    UNHIDE = "unhide", "Unhide"
    DELETE = "delete", "Delete"
    SKIP = "skip", "Skip"


class ActionStatus(models.TextChoices):
    PENDING = "pending", "Waiting for approval"
    APPROVED = "approved", "Approved, not yet sent"
    POSTED = "posted", "Done on platform"
    FAILED = "failed", "Failed"
    REJECTED = "rejected", "Rejected"


class Action(TimeStamped):
    """Something we would do on the platform. Nothing happens until approved."""

    comment = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name="actions")
    type = models.CharField(max_length=20, choices=ActionType.choices)
    status = models.CharField(max_length=20, choices=ActionStatus.choices, default=ActionStatus.PENDING)
    draft = models.ForeignKey(Draft, null=True, blank=True, on_delete=models.SET_NULL)
    final_text = models.TextField(blank=True, help_text="What was actually posted, after edits")
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="approved_actions"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    auto_approved = models.BooleanField(default=False)
    executed_at = models.DateTimeField(null=True, blank=True)
    platform_result_id = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)
    batch = models.CharField(max_length=40, blank=True, db_index=True, help_text="Set when approved as part of a batch")

    @property
    def was_edited(self) -> bool:
        return bool(self.draft and self.final_text and self.final_text.strip() != self.draft.text.strip())


class EscalationStatus(models.TextChoices):
    OPEN = "open", "Open"
    ACKNOWLEDGED = "acknowledged", "Acknowledged"
    RESOLVED = "resolved", "Resolved"


class Escalation(TimeStamped):
    comment = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name="escalations")
    reason = models.CharField(max_length=200)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=EscalationStatus.choices, default=EscalationStatus.OPEN)
    notified_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.TextField(blank=True)


# --- Client knowledge ---------------------------------------------------------


class GuardrailDoc(TimeStamped):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="guardrail_docs")
    title = models.CharField(max_length=300)
    version = models.PositiveIntegerField(default=1)
    content = models.TextField(help_text="Extracted text the AI reads")
    source_filename = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)


class ExampleReply(TimeStamped):
    """A real comment and the reply a person approved. Used as a drafting example."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="examples")
    comment_text = models.TextField()
    reply_text = models.TextField()
    language = models.CharField(max_length=10, blank=True)
    category = models.CharField(max_length=100, blank=True)
    source = models.CharField(max_length=50, default="import", help_text="import or approved_in_app")


class Rule(TimeStamped):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="rules")
    text = models.TextField(help_text="Plain English, e.g. 'Never discuss trip pricing; link to the FAQ.'")
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "id"]


class EscalationTopic(TimeStamped):
    """Topics that always escalate. Applies to one workspace, or all if workspace is null."""

    workspace = models.ForeignKey(Workspace, null=True, blank=True, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)


# --- Audit --------------------------------------------------------------------


class AuditEvent(models.Model):
    """Append-only record of everything that happens. Never updated or deleted."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    workspace = models.ForeignKey(Workspace, null=True, blank=True, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    actor_label = models.CharField(max_length=100, blank=True, help_text="'system', 'ai', 'meta-webhook' when no user")
    event = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=100, blank=True)
    data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("AuditEvent rows cannot be changed")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("AuditEvent rows cannot be deleted")


def audit(event: str, *, workspace=None, actor=None, actor_label="", obj=None, **data) -> AuditEvent:
    return AuditEvent.objects.create(
        event=event,
        workspace=workspace,
        actor=actor,
        actor_label=actor_label,
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        data=data,
    )


# --- Meta data deletion -------------------------------------------------------


class DeletionRequest(TimeStamped):
    """A data deletion request from Meta's callback. The confirmation code is public."""

    confirmation_code = models.CharField(max_length=40, unique=True)
    platform_user_id = models.CharField(max_length=100)
    status = models.CharField(max_length=20, default="received")
    completed_at = models.DateTimeField(null=True, blank=True)
    records_redacted = models.PositiveIntegerField(default=0)


# --- AI accuracy check ----------------------------------------------------------


class AccuracyRun(TimeStamped):
    """One read-only check of the AI against comments a workspace already handled.

    items: one dict per comment: platform, text, permalink, ai {decision, category,
    confidence, draft, rationale}, actual ("replied" | "hidden" | "none": what the
    account itself did), label (what a person says should have happened, or "").
    """

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="accuracy_runs")
    params = models.JSONField(default=dict)
    items = models.JSONField(default=list)
    summary = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at"]
