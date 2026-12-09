from django.urls import path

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
]
