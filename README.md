# mllnnl Comments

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

## Layout

- `config/`: settings and URLs
- `core/`: data model (workspaces, connections, comments, decisions, actions, audit log), token encryption
- `meta/`: Meta webhooks, data deletion and deauthorize callbacks, signature checks
- `templates/pages/`: privacy policy, terms, data deletion instructions (drafts pending legal review)
- `docs/meta-app-review.md`: App Review checklist, permissions, screencast scripts

## Status

Phase 0 groundwork. Not deployed. See `docs/meta-app-review.md` for what's needed from the Meta Business Manager admin.
