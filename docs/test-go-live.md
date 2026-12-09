# Test go-live: mllnnl's own accounts

Goal: run mllnnl mind live against **mllnnl's own** Facebook Page and Instagram account, end to end,
before any client is connected. Birthright Israel 10-Day stays off until Galit gives the go-ahead.

Two switches protect clients. Both must allow it before anything posts or hides:

- `LIVE_ACTIONS_ENABLED=true`
- the workspace slug is listed in `LIVE_WORKSPACES` (for this test: `mllnnl-test` only)

---

## Part A: set up ahead of time (any day, any time)

Nothing here posts or hides anything. **Never paste a token, key or password into chat.**
Enter them straight into Render or the terminal prompt.

### A1 to A3. Meta: done (December 8, 2026)
- Test assets: mllnnl Facebook Page `524083294368914` and the linked **@mllnnl** Instagram account.
- App: **mllnnl mind**, App ID `1486100836809972`, Tech Provider, owned by business portfolio `562411333869443`.
- System user: **mllnnl mind** (`61596997906650`), Employee, with access to the Page, @mllnnl and the app.
  Token never expires. Galit keeps it in `.env` as `META_SYSTEM_USER_TOKEN`, with `META_APP_SECRET`.
- Still to do in Meta: add everyone who'll post test comments as app **Testers** (Development mode only
  sends webhooks for people with a role on the app), and assign an ad account to the system user for `ads_read`.
- Replies we approve are **public on the mllnnl Page**. Use a dedicated test post and delete the test replies afterwards.

### A4. Other services
- [ ] **Anthropic API key** from the Claude Console, for an mllnnl workspace with a spend limit set.
- [ ] **Email**: an SMTP provider (e.g. Postmark) with `mind@mlln.nl` (or another sender) verified.
      Note host, username, password.
- [ ] **Domain**: `mind.mlln.nl`. DNS for mlln.nl is at iwantmyname: CNAME `mind` → `mllnnl-mind-02a0.onrender.com`.

### A5. Render (dashboard)
- [ ] New → Blueprint → connect the repo → it reads `render.yaml`: one web service, one worker,
      one Postgres database, and the `mllnnl-mind-shared` environment group. Auto-deploy is off.
- [ ] **Don't click Deploy yet** unless it's a weekend or after 6:00 pm ET on a weekday.
- [ ] Fill in the environment group:

| Variable | Value |
|---|---|
| `ALLOWED_HOSTS` | `mind.mlln.nl` |
| `CSRF_TRUSTED_ORIGINS` | `https://mind.mlln.nl` |
| `PUBLIC_BASE_URL` | `https://mind.mlln.nl` |
| `TOKEN_ENCRYPTION_KEYS` | generate locally: `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `META_APP_ID` | `1486100836809972` |
| `META_APP_SECRET`, `META_SYSTEM_USER_TOKEN` | from your password manager |
| `META_AD_ACCOUNT_ID` | once assigned, `act_...` |
| `POLICY_DRAFT` | `true` until legal signs off, then `false` |
| `META_WEBHOOK_VERIFY_TOKEN` | any long random string; you'll paste the same into Meta in B3 |
| `ANTHROPIC_API_KEY` | from A4 |
| `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | from A4 |
| `OPS_EMAILS` | who hears about broken connections, comma-separated |
| `PRIVACY_CONTACT_EMAIL` | the address on the privacy policy |
| `LIVE_ACTIONS_ENABLED` | `false` (already set) |
| `LIVE_WORKSPACES` | leave **empty** for now |

- [ ] Add the custom domain on the web service and the DNS record Render shows.

---

## Part B: go-live session (weekend, or a weekday after 6:00 pm ET)

Commands run in the Render **Shell** tab of the web service, prefixed with `uv run`.

1. **Deploy.** Manual deploy of the web service and the worker. The deploy runs migrations.
   Check `https://mind.mlln.nl/healthz` returns `ok` and `/privacy/` loads.
2. **Workspace and your login.**
   ```bash
   uv run python manage.py setup_workspace --slug mllnnl-test --name "mllnnl (test)" --org mllnnl --admin galit --admin-email <your email>
   ```
   ```bash
   uv run python manage.py changepassword galit
   ```
   ```bash
   uv run python manage.py createsuperuser
   ```
   (The superuser is for `/admin/`. Add other testers as members there.)
3. **Meta app settings** (developers.facebook.com):
   - Settings → Basic: Privacy Policy URL `https://mind.mlln.nl/privacy/`, Terms URL `/terms/`,
     User data deletion → Data deletion callback URL `https://mind.mlln.nl/meta/data-deletion/`.
   - Facebook Login for Business → Settings: Deauthorize callback `https://mind.mlln.nl/meta/deauthorize/`.
   - Webhooks → **Page**: callback `https://mind.mlln.nl/meta/webhook/`, verify token from A5,
     subscribe to the `feed` field. Webhooks → **Instagram**: same callback and token, subscribe to `comments`.
4. **Connect the mllnnl Page.** In the app: mllnnl (test) → Rules and settings → **Connect Pages**. It lists
   what the system user can see; tick the mllnnl Page (it brings @mllnnl with it) and click Connect.
   (Command-line alternative: `uv run python manage.py connect_meta --workspace mllnnl-test --page 524083294368914`.)
5. **Brand voice.** Upload a short mllnnl voice doc through the Shell, or add rules on the Rules and settings page.
   ```bash
   uv run python manage.py import_guardrail --workspace mllnnl-test --title "mllnnl voice" voice.md
   ```
6. **Preflight, still off.** Expect WARN for "in LIVE_WORKSPACES" and "webhooks subscribed", and no FAIL.
   ```bash
   uv run python manage.py preflight --workspace mllnnl-test
   ```
7. **Turn on for the test workspace only.** In the environment group set
   `LIVE_ACTIONS_ENABLED=true` and `LIVE_WORKSPACES=mllnnl-test`, then restart both services.
8. **Turn on live comments** on the Connect Pages screen (or `uv run python manage.py subscribe_webhooks --workspace mllnnl-test`).
9. **Preflight again.** It should end with "Ready".
   ```bash
   uv run python manage.py preflight --workspace mllnnl-test
   ```

---

## Part C: test script (testers comment from their own accounts)

| # | Where | Comment | Expect |
|---|---|---|---|
| 1 | FB test post | "When do applications open?" | Reply draft in Needs review. Approve as is → reply appears on Facebook. |
| 2 | FB test post | "מתי נפתחת ההרשמה?" | Hebrew draft. Edit it, approve → edited reply appears; example saved. |
| 3 | FB test post | "Make $500/day, DM me" | Hide suggested. Approve → hidden on Facebook. Then propose Unhide, approve → visible again. |
| 4 | FB test post | a comment about the war or an election | Escalated. Email to the escalation contact within a minute. Click "I've got this", reassign, resolve. |
| 5 | Instagram post | "Love this!" | Leave alone. No action. |
| 6 | Instagram post | a question | Reply draft. Approve → reply appears on Instagram. |
| 7 | FB test post | any comment, then **delete it** on Facebook | Text and name blanked in mllnnl mind. |
| 8 | Rules page | add a rule, try it in the rule tester | Tester shows the rule applied; nothing posted. |
| 9 | Inbox | Export log (CSV) | Opens in Excel with Hebrew readable; every step above is in it. |

Afterwards: delete the test replies on Facebook and Instagram, and note anything that surprised you.

---

## Stopping

- **Stop sending at once:** set `LIVE_ACTIONS_ENABLED=false` (or empty `LIVE_WORKSPACES`) and restart
  both services. Approved actions wait, marked "live actions are off".
- **Stop everything:** also suspend the worker. Webhooks keep arriving and are stored; nothing is triaged or sent.
- Nothing here touches 10-Day. Adding a client later means adding its slug to `LIVE_WORKSPACES`,
  and only after Galit's go-ahead.

## After the test

- Record the App Review screencasts (see `meta-app-review.md`) on these same accounts.
- Submit App Review for Advanced Access. Until approved, only app-role testers' comments arrive.
