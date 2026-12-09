# Meta App Review prep

Status: draft, December 8, 2026. Nothing has been submitted.

App Review is the slowest part of the project. The aim is to submit at the end of
week 1 and build Phase 1 while it is pending.

## 1. Checklist for the Meta Business Manager admin

- [ ] Confirm mllnnl's business verification is current (Business Settings → Security Center).
- [ ] Create the app at developers.facebook.com: type **Business**, owned by mllnnl's Business Manager.
      Name suggestion: "mllnnl mind". Contact email: the privacy address on the site.
- [ ] Add Galit and the developers as app **Developers** or **Admins** (App roles).
- [ ] Add products: **Facebook Login for Business**, **Webhooks**, **Instagram** (Instagram API with Facebook Login).
- [ ] App settings → Basic: set Privacy Policy URL `https://<domain>/privacy/`, Terms URL `https://<domain>/terms/`,
      User data deletion → Data deletion callback URL `https://<domain>/meta/data-deletion/`,
      Deauthorize callback URL `https://<domain>/meta/deauthorize/`, app icon (1024×1024), category "Business and pages".
- [ ] Create a **System User** (Admin) in Business Settings → Users → System users, and assign the app to it.
- [ ] Start **Access Verification** (required for apps that act on other businesses' accounts).
- [ ] **Test account (needed first):** an mllnnl-owned Facebook Page, a Professional Instagram account linked to it,
      and an ad account with a small test ad, all in mllnnl's Business Manager. All testing and screencasts use these.
- [ ] Later, for the first client (only after Galit's go-ahead): ask Birthright to add mllnnl as a **Partner** on the
      10-Day Facebook Page (full control, or at least Content, Messages, Community activity), the 10-Day Instagram
      account (a Professional account linked to the Page), and the ad account (view performance).
- [ ] Assign those assets to the system user once the partner access arrives.
- [ ] Send Galit (not by email or Slack: use 1Password or another password manager) the App ID and App Secret.
      They go only into Render environment variables and the local `.env`.

## 2. Permissions to request (Phase 1 and 2)

| Permission | Why we need it | What the screencast shows |
|---|---|---|
| `pages_show_list` | List the Pages a client has shared with mllnnl so a staff member can pick which ones to connect. | Connect screen listing the mllnnl test Page; staff selects it. |
| `business_management` | Pages and Instagram accounts are shared with mllnnl's Business Manager by the client; the system user needs this to see them. | Same connect flow, showing assets that come from the partner share. |
| `pages_read_engagement` | Read the Page's posts so each comment is shown with the post it belongs to. | Inbox card showing post preview next to a comment. |
| `pages_read_user_content` | Read comments people leave on the Page's posts and ads. | New comment arriving in the inbox. |
| `pages_manage_engagement` | Post an approved reply as the Page, and hide a comment after a person approves it. | Approver edits a draft, clicks Approve, reply appears on Facebook as the Page. Hide shown the same way. |
| `pages_manage_metadata` | Subscribe the Page to webhooks so new comments arrive without polling. | Connect step "Turn on live comments"; then a test comment appears in the inbox. |
| `instagram_basic` | Read the Instagram account's profile and media so comments show with their post. | Inbox card for an Instagram comment with post thumbnail. |
| `instagram_manage_comments` | Read, reply to and hide comments on the client's Instagram posts and ads; receive comment webhooks. | Approve a reply and a hide on Instagram; show them on the app. |
| `ads_read` | Find the posts behind running ads so comments on ads (which do not appear in the Page feed) can be read. | Inbox filtered to "Ads", comment on the mllnnl test ad. |

Phase 3 adds `pages_messaging` and `instagram_manage_messages` (and possibly the Human Agent feature). Submit those
separately later; adding them now would slow the first review.

## 3. Use case description (paste into each permission's "How will you use it")

> mllnnl is a brand studio that manages social media for nonprofit and mission-driven organizations. mllnnl
> Comments is our internal tool for handling comments on our clients' Facebook Pages and Instagram accounts,
> including comments on their ads. Our clients share their Pages and Instagram accounts with mllnnl's Business
> Manager as a partner. The tool reads new comments, suggests whether each one needs a reply, should be left
> alone, hidden, or escalated to a senior person, and drafts a reply based on the client's brand guidelines.
> A person on the client's team or mllnnl's team reviews every suggestion. Nothing is posted or hidden unless a
> person approves it. Every action is logged with who approved it and when.

Then one sentence per permission, from the table above.

## 4. Screencast scripts

Record at 1080p, no audio needed, captions on screen. Each video starts logged out and shows the full flow.
Use mllnnl's own test Page, Instagram account and test ad, never a client account. Steps that post or hide still
go live on Facebook and Instagram, so do them after 6:00 pm ET on a weekday or on a weekend, with Galit's go-ahead.

1. **Connect**: sign in → Workspaces → mllnnl test → Connect Facebook → Login for Business dialog →
   pick the Page and Instagram account → back in the app, both show "Connected" and "Live comments on".
2. **Read and reply (Facebook)**: a test comment is posted on a Page post from a personal test account → it appears
   in the inbox with a suggested category and a draft → approver edits one word → Approve → switch to Facebook,
   refresh, reply is there from the Page.
3. **Hide (Facebook)**: test comment with spam → suggested "Hide" → approver clicks Approve hide → Facebook shows it hidden.
4. **Instagram reply and hide**: same as 2 and 3 on Instagram.
5. **Ads**: inbox filtered to Ads → comment on the mllnnl test ad → reply approved → visible on the ad.
6. **Data deletion**: show the privacy policy and data deletion pages; remove the app in Facebook settings; show the
   confirmation page.

## 5. Open questions

- Decided Dec 8, 2026: testing uses mllnnl-owned accounts, not 10-Day.
- Standard Access might be enough for in-house testing while review is pending, if the people connecting have app
  roles. To be confirmed once the app exists; it does not replace review.
- Instagram ad comments: check whether the `comments` webhook fires for ads. If not, the worker polls active ads.
