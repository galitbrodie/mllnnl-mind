from django.db import models


class WebhookEvent(models.Model):
    """Raw webhook payloads, kept briefly so events can be replayed if processing fails."""

    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    object_type = models.CharField(max_length=50, blank=True, help_text="'page' or 'instagram'")
    payload = models.JSONField()
    processed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    def __str__(self):
        return f"{self.object_type} at {self.received_at:%Y-%m-%d %H:%M}"
