# Checking how good the AI is (read only)

The check reads the last few weeks of comments on mllnnl's own Facebook Page and @mllnnl,
asks the AI what it would have done with each one, and compares that with what the account
actually did (replied, hid, or left it). Nothing is posted, hidden or saved as a comment.
The only thing it stores is the result, so you can mark up the answers in the app.

It only runs on mllnnl's own test Page (524083294368914) and its Instagram. A client account
is refused unless `--allow-client` is added, which needs that client's go-ahead first.

## Running it

It has to run on Render, because the Meta token and the Anthropic key live there, not on a laptop.
It can only run once this code is deployed. Deploys happen after 6 pm ET on a weekday, or at the weekend.

1. Render dashboard → mllnnl-mind → **Shell**.
2. Run:

   ```
   uv run python manage.py ai_accuracy_check mllnnl-test
   ```

   If `mllnnl-test` isn't the right name, the command says so and lists the real ones
   (look for the "mllnnl (test)" workspace). Options: `--days 28` (how far back) and
   `--limit 100` (most comments to check). Each comment is one AI call.

3. It prints how often the AI matched what the account did, and a link like
   `/w/mllnnl-test/accuracy/1/`. Open it on mind.mlln.nl (also under **AI check** in the
   left rail, for admins).

## Marking it up

For each comment, pick **What would you have done?** and press **Save my answers**.
The page then shows how often the AI is right at each confidence level (95%, 90%, 85%, 80%).
Once a level has 10 or more answers and 98% of them right, the page suggests it as the level
at which batches could pre-tick comments. Until then the new inbox pre-ticks nothing.

"What the account did" is only a rough guide: a comment nobody replied to isn't always one
that should have been left alone. Your answers are what count.
