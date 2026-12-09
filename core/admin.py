from django.contrib import admin

from . import models as m


@admin.register(m.Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ["name", "organization", "is_active"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(m.Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "workspace", "role", "receives_escalations"]
    list_filter = ["workspace", "role"]


@admin.register(m.Connection)
class ConnectionAdmin(admin.ModelAdmin):
    list_display = ["workspace", "platform", "label", "status", "token_expires_at", "last_checked_at"]
    list_filter = ["status", "platform"]
    # Never show tokens in the admin.
    exclude = ["access_token"]
    readonly_fields = ["last_checked_at", "last_error"]


@admin.register(m.Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "workspace", "webhooks_subscribed", "is_active"]
    exclude = ["access_token"]


for model in [
    m.WorkspaceSettings, m.Post, m.Comment, m.Triage, m.Draft, m.Action, m.Escalation,
    m.GuardrailDoc, m.ExampleReply, m.Rule, m.EscalationTopic, m.DeletionRequest,
]:
    admin.site.register(model)


@admin.register(m.AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ["at", "workspace", "actor", "actor_label", "event", "object_type", "object_id"]
    list_filter = ["event", "workspace"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
