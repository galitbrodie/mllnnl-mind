"""Check the AI against comments an account already handled. Read only: nothing is posted or hidden.

    uv run python manage.py ai_accuracy_check <workspace-slug> [--days 28] [--limit 100]

Runs only on mllnnl's own test Page (META_TEST_PAGE_ID) and its Instagram unless
--allow-client is given, which needs the client's go-ahead. One AI call per comment.
"""

from django.core.management.base import BaseCommand, CommandError

from core import accuracy
from core.models import Workspace


class Command(BaseCommand):
    help = "Read-only check of the AI's sorting against what the account actually did."

    def add_arguments(self, parser):
        parser.add_argument("slug")
        parser.add_argument("--days", type=int, default=28)
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--allow-client", action="store_true")

    def handle(self, slug, days, limit, allow_client, **_):
        ws = Workspace.objects.filter(slug=slug).first()
        if not ws:
            names = ", ".join(Workspace.objects.values_list("slug", flat=True)) or "none"
            raise CommandError(f"No workspace '{slug}'. Workspaces: {names}")
        try:
            run = accuracy.run(ws, days=days, limit=limit, allow_client=allow_client)
        except accuracy.NotAllowed as exc:
            raise CommandError(str(exc))
        s = run.summary
        out = self.stdout.write
        out(f"Checked {s['total']} comments from the last {days} days on {ws.name}.")
        if not s["total"]:
            out("No comments to check in that window. Try a longer --days.")
            return
        va = s["vs_account"]
        out(f"Matched what the account did: {va['agree']} of {va['count']}" + (f" ({va['pct']}%)" if va["pct"] is not None else ""))
        out(f"Sent to a person (not counted either way): {s['escalated']}")
        for pair, n in s["top_mismatches"]:
            ai_said, did = pair.split("→")
            out(f"  AI said {ai_said}, the account {'did nothing' if did == 'none' else did}: {n}")
        out(f"Label them at /w/{ws.slug}/accuracy/{run.pk}/ to see how far the AI can be trusted with batches.")
