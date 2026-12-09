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

### A1. mllnnl test accounts (Galit or a Business Manager admin)
- [ ] Decide which mllnnl Facebook Page to test on. Replies we approve will be **public on that Page**,
      so use a dedicated test post and delete the test replies afterwards.
- [ ] Make sure its Instagram account is a **Professional** account linked to that Page.
- [ ] Both are owned by, or shared with, mllnnl's Business Manager.

### A2. Meta app (developers.facebook.com, as a Business Manager admin)
- [ ] Create an app, type **Business**, owned by mllnnl's Business Manager. Name: "mllnnl mind".
- [ ] Add products: **Webhooks** and **Facebook Login for Business**.
- [ ] Leave it in **Development mode**. In Development mode, Meta only sends webhooks and allows
      actions for people with a role on the app. Add everyone who will post test comments as
      **Testers** under App roles, and they accept the invite in their Facebook settings.
      (Comments from the public need Advanced Access, which needs App Review. That comes later.)
- [ ] Note the App ID and App Secret (Settings → Basic). They go into Render, not anywhere else.

### A3. System user and token (Business Manager → Users → System users)
- [ ] Create a system user, role **Admin**, named "mllnnl mind".
- [ ] Assign it the app (full control), the test Page (full control) and the Instagram account.
- [ ] Generate a token for the app with: `pages_show_list`, `business_management`,
      `pages_read_engagement`, `pages_read_user_content`, `pages_manage_engagement`,
      `pages_manage_metadata`, `instagram_basic`, `instagram_manage_comments`.
      Choose "Never" for expiry. Keep it in your password manager until step B4.

### A4. Other services
- [ ] **Anthropic API key** from the Claude Console, for an mllnnl workspace with a spend limit set.
- [ ] **Email**: an SMTP provider (e.g. Postmark) with `mind@mllnnl.com` (or another sender) verified.
      Note host, username, password.
- [ ] **Domain**: pick an address, e.g. `mind.mllnnl.com`.

### A5. Render (dashboard)
- [ ] New → Blueprint → connect the repo → it reads `render.yaml`: one web service, one worker,
      one Postgres database, and the `mllnnl-mind-shared` environment group. Auto-deploy is off.
- [ ] **Don't click Deploy yet** unless it's a weekend or after 6:00 pm ET on a weekday.
- [ ] Fill in the environment group:

| Variable | Value |
|---|---|
| `ALLOWED_HOSTS` | `mind.mllnnl.com` |
| `CSRF_TRUSTED_ORIGINS` | `https://mind.mllnnl.com` |
| `PUBLIC_BASE_URL` | `https://mind.mllnnl.com` |
| `TOKEN_ENCRYPTION_KEYS` | generate locally: `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `META_APP_ID`, `META_APP_SECRET` | from A2 |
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
   Check `https://mind.mllnnl.com/healthz` returns `ok` and `/privacy/` loads.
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
   - Settings → Basic: Privacy Policy URL `https://mind.mllnnl.com/privacy/`, Terms URL `/terms/`,
     User data deletion → Data deletion callback URL `https://mind.mllnnl.com/meta/data-deletion/`.
   - Facebook Login for Business → Settings: Deauthorize callback `https://mind.mllnnl.com/meta/deauthorize/`.
   - Webhooks → **Page**: callback `https://mind.mllnnl.com/meta/webhook/`, verify token from A5,
     subscribe to the `feed` field. Webhooks → **Instagram**: same callback and token, subscribe to `comments`.
4. **Connect the test Page.** The prompt asks for the system-user token from A3; it isn't echoed or saved anywhere but encrypted in the database.
   ```bash
   uv run python manage.py connect_meta --workspace mllnnl-test --list
   ```
   ```bash
   uv run python manage.py connect_meta --workspace mllnnl-test --page <PAGE_ID> --label "mllnnl system user"
   ```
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
8. **Subscribe the Page to webhooks.**
   ```bash
   uv run python manage.py subscribe_webhooks --workspace mllnnl-test
   ```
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
