from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.models import GuardrailDoc, Workspace, audit


class Command(BaseCommand):
    help = "Add or update a guardrail document (plain text or Markdown) for a workspace."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--title", required=True)
        parser.add_argument("file")

    def handle(self, *args, workspace, title, file, **opts):
        ws = Workspace.objects.filter(slug=workspace).first()
        if not ws:
            raise CommandError(f"No workspace '{workspace}'")
        path = Path(file)
        if path.suffix.lower() not in (".txt", ".md"):
            raise CommandError("Export the document to .txt or .md first (from Google Docs: File → Download).")
        content = path.read_text(encoding="utf-8").strip()
        prev = GuardrailDoc.objects.filter(workspace=ws, title=title, is_active=True).order_by("-version").first()
        if prev:
            prev.is_active = False
            prev.save(update_fields=["is_active"])
        doc = GuardrailDoc.objects.create(workspace=ws, title=title, content=content, source_filename=path.name,
                                          version=(prev.version + 1) if prev else 1)
        audit("guardrail.imported", workspace=ws, actor_label="cli", obj=doc, title=title, version=doc.version)
        self.stdout.write(self.style.SUCCESS(f"{title} v{doc.version}: {len(content):,} characters"))
