# Meta App Review prep: mllnnl mind

Status: updated December 8, 2026. Nothing has been submitted.

## 1. Done

| Item | Detail |
|---|---|
| App | **mllnnl mind**, App ID `1486100836809972`, Tech Provider app |
| Owner | mllnnl's business portfolio `562411333869443`, business verification complete |
| Use cases | Manage everything on your Page · Manage messaging and content on Instagram · Measure ad performance data with Marketing API |
| Permissions added, ready for testing | `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_engagement`, `pages_manage_metadata`, `business_management`, `instagram_basic`, `instagram_manage_comments`, `ads_read`, plus the **Business Asset User Profile Access** feature |
| Not requested | `ads_management`: Meta added it automatically. We don't use it. **Leave it out of App Review.** |
| System user | **mllnnl mind**, ID `61596997906650`, Employee role. Content, Community activity and Insights on the mllnnl Page and @mllnnl; Develop app on the mllnnl mind app |
| Token | Never-expiring system user token with the nine permissions (Business Asset User Profile Access is a feature, not a token permission). Galit keeps it in the local `.env` as `META_SYSTEM_USER_TOKEN`; App Secret as `META_APP_SECRET`. Never in chat, email, Slack or the repo. |
| Test assets | mllnnl Facebook Page `524083294368914` and the linked **@mllnnl** Instagram account. Used for building, testing and the screencasts. |

## 2. Still needed before submitting

Priority order. The first two unblock Meta.

1. [ ] **Policy pages live at mind.mlln.nl**: `/privacy/`, `/terms/`, `/data-deletion/`. Deployed Dec 8 and
   reachable at `https://mllnnl-mind-02a0.onrender.com` meanwhile. Needs: DNS for `mind.mlln.nl` (CNAME `mind`
   → `mllnnl-mind-02a0.onrender.com` at iwantmyname, plus the custom domain in Render), and legal sign-off so the "Draft for legal review"
   banner can be switched off (`POLICY_DRAFT=false`). Then enter in App settings → Basic:
   - Privacy Policy URL `https://mind.mlln.nl/privacy/`
   - Terms of Service URL `https://mind.mlln.nl/terms/`
   - Data deletion callback `https://mind.mlln.nl/meta/data-deletion/`
   - Deauthorize callback `https://mind.mlln.nl/meta/deauthorize/`
2. [ ] **Connect flow**: built. Rules and settings → *Connect Pages* lists the Pages and Instagram accounts the
   system user can see; an admin picks which to connect, then turns on live comments. This is the screen
   the `pages_show_list`, `business_management` and `pages_manage_metadata` screencasts show.
3. [ ] **One real API call per permission.** Meta wants recent successful calls before review. Run
   `uv run python manage.py meta_permission_check` once the token is in `.env`. It makes read calls only
   and prints one line per permission. `pages_manage_engagement` needs a write; add `--include-writes
   --comment <ID>` to hide and unhide one test comment (needs the live switches on for `mllnnl-test`,
   weekend or weekday after 6 pm ET).
4. [ ] **`ads_read` needs an ad account.** The system user has no ad account yet. Assign mllnnl's ad account to
   it (View performance), put the ID in `.env` as `META_AD_ACCOUNT_ID` (format `act_123...`), and run one small
   test ad on the Page for screencast 5.
5. [ ] **App icon**, 1024×1024, category "Business and pages". Needs a design from mllnnl.
6. [ ] **Webhooks**: in the app dashboard, Page → `feed`, Instagram → `comments`, callback
   `https://mind.mlln.nl/meta/webhook/` with `META_WEBHOOK_VERIFY_TOKEN`. Needs item 1 deployed.
7. [ ] **Screencasts** (section 4), on the mllnnl Page and @mllnnl.
8. [ ] Check in the App Dashboard whether Access Verification is still listed as required for the Tech
   Provider app, and complete it if so.

**Held until after review:** the partner request to Birthright Israel 10-Day (Page, Instagram, ad account
shared with mllnnl's business portfolio). 10-Day is the first client once review passes.

## 3. Permissions to request (Phase 1 and 2)

| Permission | Why we need it | What the screencast shows |
|---|---|---|
| `pages_show_list` | List the Pages shared with mllnnl so a staff member can choose which to connect. | Connect Pages screen listing the mllnnl Page; admin selects it. |
| `business_management` | Clients share their Pages and Instagram accounts with mllnnl's business portfolio; the system user reads them from there. | Same screen; assets come from the business portfolio. |
| `pages_read_engagement` | Read the Page's posts so each comment is shown with the post it belongs to. | Inbox card with the post next to the comment. |
| `pages_read_user_content` | Read comments people leave on the Page's posts and ads. | A new comment arriving in the inbox. |
| `pages_manage_engagement` | Post an approved reply as the Page, and hide a comment after a person approves it. | Approver edits a draft, approves; the reply appears on Facebook as the Page. Hide shown the same way. |
| `pages_manage_metadata` | Subscribe the Page to webhooks so new comments arrive without polling. | "Turn on live comments" on the Connect Pages screen; a test comment then appears. |
| `instagram_basic` | Read the Instagram account's profile and media so comments show with their post. | Instagram comment card with its post. |
| `instagram_manage_comments` | Read, reply to and hide comments on Instagram posts and ads; receive comment webhooks. | Approve a reply and a hide on Instagram; show them in the Instagram app. |
| `ads_read` | Find the posts behind running ads, since ad comments don't appear in the Page feed. | Inbox filtered to Ads; a comment on the mllnnl test ad. |
| Business Asset User Profile Access | Show the commenter's public name or username next to their comment, so reviewers know who they're replying to. | Commenter names in the inbox. |

Not requested: `ads_management`. Phase 3 (DMs) adds `pages_messaging` and `instagram_manage_messages` as a
separate submission later.

## 4. Use case description (paste into each permission's "How will you use it")

> mllnnl is a New York brand studio that manages social media for nonprofit and mission-driven
> organizations. mllnnl mind is our tool for handling comments on our clients' Facebook Pages and Instagram
> accounts, including comments on their ads. Clients share their Pages and Instagram accounts with mllnnl's
> business portfolio as a partner. The tool reads new comments, suggests whether each one needs a reply,
> should be left alone, hidden, or escalated to a senior person, and drafts a reply based on the client's
> brand guidelines. A person reviews every suggestion. Nothing is posted or hidden unless a person approves
> it, and every action is logged with who approved it and when.

Then one sentence per permission, from the table above.

## 5. Screencast scripts

Record at 1080p, captions on screen, no audio. Each starts signed out and shows the whole flow. Use the
mllnnl Page and @mllnnl only. Steps that post or hide go live, so record on a weekend or a weekday after
6:00 pm ET, with Galit's go-ahead, and delete test replies afterwards.

1. **Connect**: sign in → Workspaces → mllnnl (test) → Rules and settings → Connect Pages → the mllnnl Page
   and @mllnnl are listed from mllnnl's business portfolio → select → Connect → "Turn on live comments" →
   both show Connected and Live comments on.
2. **Read and reply (Facebook)**: a tester comments on a Page post → it appears in the inbox with a category
   and a draft → approver edits one word → Approve → on Facebook, the reply is there from the Page.
3. **Hide (Facebook)**: a spam comment → suggested Hide → Approve → Facebook shows it hidden.
4. **Instagram reply and hide**: same as 2 and 3 on @mllnnl.
5. **Ads**: inbox filtered to Ads → a comment on the mllnnl test ad → reply approved → visible on the ad.
6. **Data deletion**: the privacy policy and data deletion pages; remove the app in Facebook settings; the
   confirmation page.

## 6. Open questions

- In Development mode, Meta only sends webhooks for people with a role on the app. Add testers as app
  Testers before recording.
- Instagram ad comments: check whether the `comments` webhook fires for ads. If not, the worker polls active ads.
