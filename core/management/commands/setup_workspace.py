"""Create (or update) a workspace and its first admin. Safe to run more than once.

    manage.py setup_workspace --slug mllnnl-test --name "mllnnl (test)" --admin galit --admin-email you@mlln.nl

Also adds the platform-wide always-escalate topics if none exist yet. Never sets passwords:
for a new user, run `manage.py changepassword <username>` afterwards.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import EscalationTopic, Membership, Role, Workspace, WorkspaceSettings, audit

GLOBAL_TOPICS = [
    ("Politics", "Elections, parties, politicians, government policy, in Israel or anywhere else."),
    ("The war and the conflict", "Gaza, Hamas, Hezbollah, Iran, hostages, the IDF, ceasefires, casualties, protests."),
    ("Safety and security", "Threats, violence, participant safety, emergencies, anything that suggests someone is at risk."),
    ("Antisemitism and hate", "Antisemitic, racist or hateful comments, slurs, Holocaust denial, conspiracy theories."),
    ("Press and media", "Journalists, media requests, or comments that look like they could become a news story."),
    ("Legal and complaints", "Refund disputes, legal threats, formal complaints, discrimination claims."),
]


class Command(BaseCommand):
    help = "Create or update a workspace, its settings and first admin, and the global escalation topics."

    def add_arguments(self, parser):
        parser.add_argument("--slug", required=True)
        parser.add_argument("--name", required=True)
        parser.add_argument("--org", default="")
        parser.add_argument("--admin", required=True, help="Username of the first admin")
        parser.add_argument("--admin-email", required=True)

    @transaction.atomic
    def handle(self, *args, slug, name, org, admin, admin_email, **opts):
        ws, created = Workspace.objects.update_or_create(slug=slug, defaults={"name": name, "organization": org})
        WorkspaceSettings.for_workspace(ws)
        User = get_user_model()
        user, new_user = User.objects.get_or_create(username=admin, defaults={"email": admin_email})
        if new_user:
            user.set_unusable_password()
            user.save()
        Membership.objects.update_or_create(
            workspace=ws, user=user, defaults={"role": Role.ADMIN, "receives_escalations": True})
        if not EscalationTopic.objects.filter(workspace__isnull=True).exists():
            for topic, desc in GLOBAL_TOPICS:
                EscalationTopic.objects.create(workspace=None, name=topic, description=desc)
            self.stdout.write(f"Added {len(GLOBAL_TOPICS)} always-escalate topics for every client.")
        audit("workspace.created" if created else "workspace.updated", workspace=ws, actor_label="cli",
              obj=ws, admin=admin)
        self.stdout.write(f"{'Created' if created else 'Updated'} workspace {slug}; {admin} is admin and gets escalations.")
        if new_user:
            self.stdout.write(f"New user {admin} has no password yet. Run: manage.py changepassword {admin}")
