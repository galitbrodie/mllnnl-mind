import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core import jobs

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Background worker: triage new comments, send approved actions, check connections."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one pass and exit")
        parser.add_argument("--interval", type=int, default=10, help="Seconds between passes")

    def handle(self, *args, once=False, interval=10, **opts):
        last_daily = None
        last_check = None
        while True:
            started = timezone.now()
            counts = {"webhooks_retried": jobs.retry_failed_webhooks()}
            if last_check is None or (started - last_check).total_seconds() >= settings.COMMENT_CHECK_MINUTES * 60:
                counts["comments_found"] = jobs.check_for_comments()
                last_check = started
            counts |= {
                "triaged": jobs.triage_pending(),
                "executed": jobs.execute_approved(),
                "escalation_reminders": jobs.remind_escalations(),
            }
            if last_daily is None or (started - last_daily).total_seconds() > 6 * 3600:
                counts["connection_problems"] = jobs.check_connections()
                counts["redacted"] = jobs.apply_retention()
                last_daily = started
            if any(counts.values()):
                log.info("worker pass: %s", counts)
            if once:
                self.stdout.write(str(counts))
                return
            time.sleep(interval)
