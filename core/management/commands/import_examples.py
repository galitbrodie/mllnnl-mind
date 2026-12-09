import csv

from django.core.management.base import BaseCommand, CommandError

from core.models import ExampleReply, Workspace, audit


class Command(BaseCommand):
    help = "Import past comments and approved replies from a CSV with columns: comment, reply[, category, language]."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("file")

    def handle(self, *args, workspace, file, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        n = 0
        with open(file, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            cols = {c.lower().strip() for c in reader.fieldnames or []}
            if not {"comment", "reply"} <= cols:
                raise CommandError("The CSV needs 'comment' and 'reply' columns.")
            for row in reader:
                row = {k.lower().strip(): (v or "").strip() for k, v in row.items()}
                if row["comment"] and row["reply"]:
                    ExampleReply.objects.create(workspace=ws, comment_text=row["comment"], reply_text=row["reply"],
                                                category=row.get("category", ""), language=row.get("language", ""))
                    n += 1
        audit("examples.imported", workspace=ws, actor_label="cli", count=n, file=file.split("/")[-1])
        self.stdout.write(self.style.SUCCESS(f"Imported {n} example replies"))
