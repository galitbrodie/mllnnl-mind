# mllnnl mind

Comment triage and reply platform for mllnnl's clients (Facebook and Instagram first, TikTok later).
Test account: mllnnl's own Facebook Page and Instagram account (workspace `mllnnl-test`). All development, App Review
screencasts and first live tests run there. First client: Birthright Israel 10-Day, connected only after Galit's go-ahead.

## Ground rules

- **A person approves everything.** Nothing posts or hides without approval. Auto-approve is off for every workspace.
- **`LIVE_ACTIONS_ENABLED` stays `false`** until Galit gives the go-ahead for a specific client account.
- **Deploy window:** never deploy or switch anything on before 6:00 pm ET on a weekday. Weekends are fine. The one
  exception is something actively broken or losing data: it ships as soon as it's tested, and Galit is told.
- **Render auto-deploy is off.** Pushing code never puts it live.
- **No secrets in the repo.** Tokens are encrypted in the database; keys live in environment variables.

## Run locally

```bash
python3 -m pip install --user uv   # once
cp .env.example .env               # then fill SECRET_KEY and TOKEN_ENCRYPTION_KEYS
uv sync
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

Tests: `uv run pytest`

## Everyday commands

```bash
uv run python manage.py run_worker                     # triage, send approved actions, daily checks
uv run python manage.py setup_workspace --slug mllnnl-test --name "mllnnl (test)" --admin <user> --admin-email <email>
uv run python manage.py connect_meta --workspace mllnnl-test --list          # or the Connect Pages screen
uv run python manage.py meta_permission_check                              # one real read call per permission
uv run python manage.py preflight --workspace mllnnl-test
uv run python manage.py import_guardrail --workspace mllnnl-test --title "Brand voice" voice.md
uv run python manage.py import_examples --workspace mllnnl-test past_replies.csv   # columns: comment, reply
uv run python manage.py subscribe_webhooks --workspace mllnnl-test                 # needs LIVE_ACTIONS_ENABLED
```

The app is at `/w/` after signing in. Workspaces, members, rules and escalation topics are managed in `/admin/`.

## How a comment flows

1. Meta webhook arrives → signature checked → stored and turned into a Comment.
2. Worker asks Claude for a decision (reply, leave, hide, escalate) and a draft. Low confidence or an AI refusal becomes an escalation, which emails the workspace's escalation contacts.
3. A person approves, edits or rejects in the inbox. Every step is in the audit log.
4. Worker sends approved actions to Meta, only when `LIVE_ACTIONS_ENABLED` is on. Otherwise they wait, marked "live actions are off".

## Layout

- `config/`: settings and URLs
- `core/`: data model, AI triage (`ai.py`), the comment flow (`pipeline.py`), background jobs, inbox views, commands
- `meta/`: Graph client with the live-action guard, webhook ingest, deletion and deauthorize callbacks
- `templates/`: inbox and approval screens, public policy pages (drafts pending legal review)
- `docs/meta-app-review.md`: App Review checklist, permissions, screencast scripts

## Status

Phases 1 and 2 built and tested against fake Meta and AI responses. Not deployed, not connected to any account.

Phase 2 added: a Rules and settings screen per workspace (plain-English rules, always-escalate topics, escalation
contacts, reminder timing), a rule tester that runs a sample comment without saving or posting anything, rule
citations on every AI decision, "I've got this" and reassign on escalations, and reminder emails while one is open.
Auto-approve can only ever hide spam or scams at 90%+ confidence; replies and escalations always need a person.

Plan: `docs/plan.md`. Meta App Review status: `docs/meta-app-review.md`.
Ready for a test go-live on mllnnl's own accounts: see `docs/test-go-live.md`. Live sends need both
`LIVE_ACTIONS_ENABLED=true` and the workspace in `LIVE_WORKSPACES`; `manage.py preflight` checks readiness.

Not yet built: polling for ad comments that webhooks miss (needs the real app to test), DMs (Phase 3), TikTok (Phase 4).
