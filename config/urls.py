from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views.generic import TemplateView

from core import google_auth


def health(request):
    return JsonResponse({"ok": True})


def page(template):
    return TemplateView.as_view(template_name=f"pages/{template}.html")


urlpatterns = [
    path("", page("home"), name="home"),
    path("privacy/", page("privacy"), name="privacy"),
    path("terms/", page("terms"), name="terms"),
    path("data-deletion/", page("data_deletion"), name="data_deletion_instructions"),
    path("healthz", health),
    path("meta/", include("meta.urls")),
    path("w/", include("core.urls")),
    path("accounts/google/", google_auth.start, name="google_start"),
    path("accounts/google/callback/", google_auth.callback, name="google_callback"),
    path("accounts/", include("django.contrib.auth.urls")),
    path("admin/", admin.site.urls),
]
