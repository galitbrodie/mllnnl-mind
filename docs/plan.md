# mllnnl mind: plan

Comment moderation and reply platform for Facebook, Instagram and later TikTok, run by mllnnl for its clients.
Updated December 8, 2026.

## Ground rules
- A person approves everything. Auto-approve is off by default and can only ever hide spam or scams.
- Nothing runs live against a client account without Galit's go-ahead.
- No deploys or switch-ons before 6:00 pm ET on weekdays; weekends are fine. Actively broken or
  losing data: ship once tested, and tell Galit.
- Secrets and tokens stay out of the repo and out of chat.
- Build and test on mllnnl's own accounts: the mllnnl Page (`524083294368914`) and @mllnnl.

## Status

| Phase | What | Status |
|---|---|---|
| 0 | Meta app, data model, Meta callbacks, policy pages | **Done.** App *mllnnl mind* (`1486100836809972`) created, verified, permissions added, system user and token ready. |
| 1 | Webhooks, AI sorting and drafts, approval queue, client workspaces | **Built and tested** (fake Meta and AI). |
| 2 | Plain-English rules, hide with approval, escalation emails and reminders | **Built and tested.** |
| Go-live prep | Two live switches, preflight, runbook, connect screen, permission check | **Built.** Web service and database on Render; live actions off. |
| App Review | Policy pages live, test calls, icon, screencasts | **In progress**: see `meta-app-review.md` section 2. |
| 3 | DMs (Instagram and Messenger) | Not started. Separate App Review. |
| 4 | TikTok | Not started. |
| Later | Reporting, self-serve sign-up, Stripe billing | Designed for, not built. |

## Next
1. ~~Deploy to Render~~ Done Dec 8: live at https://mllnnl-mind-02a0.onrender.com. Point `mind.mlln.nl` at it
   (CNAME at iwantmyname + custom domain in Render).
2. Run `meta_permission_check`; assign an ad account to the system user for `ads_read`.
3. Connect the mllnnl Page in the app, turn on live comments for `mllnnl-test` only, run the test script in
   `test-go-live.md`.
4. App icon, screencasts, submit App Review.
5. After review: partner request to Birthright Israel 10-Day, then connect it with Galit's go-ahead.
