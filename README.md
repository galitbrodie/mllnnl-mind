# mllnnl mind

Comment triage and reply platform for mllnnl's clients (Facebook and Instagram first, TikTok later).
First client and test account: Birthright Israel 10-Day.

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
uv run python manage.py connect_meta --workspace bri-10day --list
uv run python manage.py connect_meta --workspace bri-10day --page <PAGE_ID>
uv run python manage.py import_guardrail --workspace bri-10day --title "Brand voice" voice.md
uv run python manage.py import_examples --workspace bri-10day past_replies.csv   # columns: comment, reply
uv run python manage.py subscribe_webhooks --workspace bri-10day                 # needs LIVE_ACTIONS_ENABLED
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

Phase 1 built and tested against fake Meta and AI responses. Not deployed, not connected to any account.
Not yet built: polling for ad comments that webhooks miss (needs the real app to test), Phase 2 rules UI.
