from django.urls import path

from . import settings_views as sv
from . import views

urlpatterns = [
    path("", views.workspaces, name="workspaces"),
    path("<slug:slug>/", views.inbox, name="inbox"),
    path("<slug:slug>/comments/<int:pk>/", views.comment_detail, name="comment"),
    path("<slug:slug>/comments/<int:pk>/propose/", views.action_propose, name="action_propose"),
    path("<slug:slug>/actions/<int:pk>/approve/", views.action_approve, name="action_approve"),
    path("<slug:slug>/actions/<int:pk>/reject/", views.action_reject, name="action_reject"),
    path("<slug:slug>/escalations/<int:pk>/resolve/", views.escalation_resolve, name="escalation_resolve"),
    path("<slug:slug>/audit.csv", views.audit_export, name="audit_export"),
    path("<slug:slug>/escalations/<int:pk>/acknowledge/", views.escalation_acknowledge, name="escalation_acknowledge"),
    path("<slug:slug>/escalations/<int:pk>/reassign/", views.escalation_reassign, name="escalation_reassign"),
    path("<slug:slug>/settings/", sv.workspace_settings, name="workspace_settings"),
    path("<slug:slug>/settings/rules/add/", sv.rule_add, name="rule_add"),
    path("<slug:slug>/settings/rules/<int:pk>/", sv.rule_update, name="rule_update"),
    path("<slug:slug>/settings/rules/test/", sv.rule_test, name="rule_test"),
    path("<slug:slug>/settings/topics/add/", sv.topic_add, name="topic_add"),
    path("<slug:slug>/settings/topics/<int:pk>/remove/", sv.topic_remove, name="topic_remove"),
    path("<slug:slug>/settings/members/<int:pk>/escalations/", sv.member_escalations, name="member_escalations"),
    path("<slug:slug>/settings/save/", sv.settings_save, name="settings_save"),
    path("<slug:slug>/settings/connect/", sv.connect_screen, name="connect_screen"),
    path("<slug:slug>/settings/connect/live/", sv.live_comments_on, name="live_comments_on"),
]
