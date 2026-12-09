from django.urls import path

from . import views

app_name = "meta"

urlpatterns = [
    path("webhook/", views.webhook, name="webhook"),
    path("data-deletion/", views.data_deletion, name="data_deletion"),
    path("deletion-status/<str:code>/", views.deletion_status, name="deletion_status"),
    path("deauthorize/", views.deauthorize, name="deauthorize"),
]
