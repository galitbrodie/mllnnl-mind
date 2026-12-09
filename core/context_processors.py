from django.conf import settings


def site(request):
    return {
        "PRIVACY_CONTACT_EMAIL": settings.PRIVACY_CONTACT_EMAIL,
        "RETENTION_DAYS": settings.COMMENTER_DATA_RETENTION_DAYS,
        "POLICY_UPDATED": "December 8, 2026",
        "LIVE_ACTIONS_ENABLED": settings.LIVE_ACTIONS_ENABLED,
        "POLICY_DRAFT": settings.POLICY_DRAFT,
    }
