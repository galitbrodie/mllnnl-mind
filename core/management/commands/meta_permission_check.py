"""Make one real Graph API call per permission, so Meta sees recent use before App Review.

    uv run python manage.py meta_permission_check
    uv run python manage.py meta_permission_check --include-writes --comment <FB_COMMENT_ID>

Reads only by default, against mllnnl's own Page (META_TEST_PAGE_ID) and its Instagram account.
--include-writes hides and then unhides one comment for pages_manage_engagement; that goes through
the live switches (LIVE_ACTIONS_ENABLED and mllnnl-test in LIVE_WORKSPACES). Never prints tokens.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from meta.graph import GraphClient, GraphError, LiveActionsDisabled

GRAPH = GraphClient  # tests swap this for a fake


class Command(BaseCommand):
    help = "One real Graph API call per permission (reads only unless --include-writes)."

    def add_arguments(self, parser):
        parser.add_argument("--page", default=None, help="Page ID (default META_TEST_PAGE_ID)")
        parser.add_argument("--ad-account", default=None, help="act_... (default META_AD_ACCOUNT_ID)")
        parser.add_argument("--include-writes", action="store_true")
        parser.add_argument("--comment", help="Facebook comment ID to hide and unhide (with --include-writes)")
        parser.add_argument("--workspace", default="mllnnl-test", help="Workspace slug the write runs as")

    def handle(self, *args, page, ad_account, include_writes, comment, workspace, **opts):
        token = settings.META_SYSTEM_USER_TOKEN
        if not token:
            raise CommandError("META_SYSTEM_USER_TOKEN isn't set.")
        page = page or settings.META_TEST_PAGE_ID
        ad_account = ad_account or settings.META_AD_ACCOUNT_ID
        system = GRAPH(token)
        rows = []
        state = {}

        def call(permission, what, fn):
            try:
                detail = fn()
                rows.append(("OK", permission, what, detail or ""))
            except (GraphError, LiveActionsDisabled) as exc:
                rows.append(("FAIL", permission, what, str(exc)[:160]))
            except Exception as exc:  # missing prerequisite from an earlier failed call
                rows.append(("SKIP", permission, what, str(exc)[:160]))

        def show_list():
            pages = system.list_pages()
            match = next((p for p in pages if p["id"] == page), None)
            if not match:
                raise GraphError(f"Page {page} not in the {len(pages)} Page(s) the system user can see")
            state["page_token"] = match.get("access_token", "")
            state["ig"] = (match.get("instagram_business_account") or {}).get("id")
            return f"{len(pages)} Page(s); found {match['name']}"
        call("pages_show_list", "GET me/accounts", show_list)

        call("business_management", f"GET {settings.META_BUSINESS_ID}",
             lambda: system.get(settings.META_BUSINESS_ID, fields="id,name").get("name"))

        pg = lambda: GRAPH(state["page_token"])  # noqa: E731

        def engagement():
            posts = pg().get(f"{page}/posts", fields="id,message,created_time", limit=1).get("data", [])
            state["post"] = posts[0]["id"] if posts else None
            return f"{len(posts)} post(s) read"
        call("pages_read_engagement", f"GET {page}/posts", engagement)

        def user_content():
            if not state.get("post"):
                raise RuntimeError("no post to read comments from")
            data = pg().get(f"{state['post']}/comments", fields="id,message,from{id,name}", limit=5).get("data", [])
            named = sum(1 for c in data if c.get("from"))
            return f"{len(data)} comment(s), {named} with commenter name (Business Asset User Profile Access)"
        call("pages_read_user_content", "GET <post>/comments", user_content)

        call("pages_manage_metadata", f"GET {page}/subscribed_apps",
             lambda: f"{len(pg().get(f'{page}/subscribed_apps').get('data', []))} app(s) subscribed")

        def ig_basic():
            if not state.get("ig"):
                raise RuntimeError("no Instagram account linked to the Page")
            info = pg().get(state["ig"], fields="id,username,media_count")
            media = pg().get(f"{state['ig']}/media", fields="id,caption,timestamp", limit=1).get("data", [])
            state["media"] = media[0]["id"] if media else None
            return f"@{info.get('username')}, {info.get('media_count')} posts"
        call("instagram_basic", "GET <ig-user>, <ig-user>/media", ig_basic)

        def ig_comments():
            if not state.get("media"):
                raise RuntimeError("no Instagram post to read comments from")
            data = pg().get(f"{state['media']}/comments", fields="id,text,username", limit=5).get("data", [])
            return f"{len(data)} comment(s) read"
        call("instagram_manage_comments", "GET <ig-media>/comments", ig_comments)

        if ad_account:
            call("ads_read", f"GET {ad_account}/ads",
                 lambda: f"{len(system.get(f'{ad_account}/ads', fields='id,name,effective_status', limit=5).get('data', []))} ad(s) read")
        else:
            rows.append(("SKIP", "ads_read", "GET act_.../ads", "set META_AD_ACCOUNT_ID once an ad account is assigned"))

        if include_writes:
            if not comment:
                raise CommandError("--include-writes needs --comment <FB comment ID> on the mllnnl Page")

            def hide_unhide():
                c = GRAPH(state["page_token"], workspace=workspace)
                c.fb_set_hidden(comment, True)
                c.fb_set_hidden(comment, False)
                return f"hid and unhid {comment}"
            call("pages_manage_engagement", "POST <comment> is_hidden", hide_unhide)
        else:
            rows.append(("SKIP", "pages_manage_engagement", "POST <comment> is_hidden",
                         "write: rerun with --include-writes --comment <ID>"))

        w = max(len(r[1]) for r in rows)
        for status, perm, what, detail in rows:
            self.stdout.write(f"{status:4}  {perm.ljust(w)}  {what:32}  {detail}")
        fails = sum(r[0] == "FAIL" for r in rows)
        if fails:
            raise CommandError(f"{fails} call(s) failed.")
