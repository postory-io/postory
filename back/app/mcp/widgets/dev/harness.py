"""Open a card in a plain browser — a dev-only stand-in for the MCP Apps host.

    docker compose exec -T wt-back python -m app.mcp.widgets.dev.harness posts \
        > <scratchpad>/mcpW-harness-posts.html
    docker compose exec -T wt-back python -m app.mcp.widgets.dev.harness calendar \
        --live <email> > <scratchpad>/mcpW-harness-calendar.html

Writes ONE self-contained HTML page to stdout: the built card (exactly what
``resources/read`` serves) in a sandboxed ``srcdoc`` iframe under the CSP its
``_meta.ui.csp`` asks for, driven by ``dev/host.html``, which speaks the host
half of the protocol — ``ui/initialize`` with a host context, ``tool-input``,
``tool-result``, ``host-context-changed`` (the Light/Dark buttons), canned
``tools/call`` pages for the sort chips and "Load more", and a log of every
``ui/open-link``. ``?theme=dark`` and ``?state=<name>`` preselect;
``?noinit=1`` makes the host refuse ``ui/initialize`` (a card that cannot call
tools); ``?w=390`` sets the card's frame to that many CSS px (a phone's chat
column) and ``?shot=1`` drops the harness's own header, bubble and log, so a
page screenshot is the card alone on the host's ground.

Every result is built by the REAL payload builder (``widgets.widget_result``)
from a raw tool dict: ``dev/fixtures.py`` by default, or with ``--live EMAIL``
the account's own rows, read through the unwrapped ``list_posts`` /
``list_scheduled`` (read-only: no grant, no audit row, no rate bucket —
``search_posts`` stays on fixtures, it needs an embeddings call). The reply
cards (``dev/cards_v2.py``) run on fixtures only.
The generation card (``dev/cards_generation.py``: an AI image or video priced,
being made — the host answers the card's own reads — made or failed), the
voice card (``dev/cards_voice.py``: a hero's voice asked, made, or where to connect) and the
media card (``dev/cards_media.py``: the library grid, a saved file, a post's
image) run on fixtures;
``--media-url`` puts a public image on its post-image state rather than
keeping a real social account's DID or post URL in a tracked file. The upload
card (``media_upload``) carries a placeholder upload token — no Redis — so its
uploads reach ``--upload-url`` (default: this stack's ``/api/mcp/uploads``,
which answers "link expired" to it); the host grants the card's
``connectDomains``, advertises ``updateModelContext`` and logs each silent
``ui/update-model-context`` the card sends after an upload. ``--upload-token``
puts a real dev token there instead, so the card's GET/POST/DELETE run against
this stack — a token minted for a card several drafts joined draws
the multi-draft card. ``three accounts`` is one draft for X, Threads and
Bluesky; the ``shared`` state is what a separate call that joined
another call's card shows.

``--saved FILE`` (repeatable) adds a real call — ``{"tool", "args",
"result"}``, the ``CallToolResult`` the MCP HTTP path returned, its ``_meta``
too — as the card's first state, so a live answer renders exactly as a host
gets it. Without ``--live`` the account's face and the posts' thumbnails are
the kit gallery's images (``_fixture_faces``).

``--new-network`` registers a made-up registry entry (``dev/cards_post.py``
``NewNetwork``: no icon in the kit) before anything is built, as a new
network's entry would arrive; ``post_cards`` then has its states (the
network's initial on a plain tile), and every card's ``NETWORKS`` names it.

``kit`` is no served card: ``dev/kit.html`` draws every v3 kit component
(``_kit.js``: post cards in each state, 1 vs 3 vs 6 networks, with and without
an image, a blocked image and avatar, long text, thread / first-comment /
own-text tags, the strip, a lone card, empty, error, loading) from
``dev/cards_kit.py``, with the same CSS, bridge and kit a card gets.

Screenshots (light + dark, desktop + 390px) with playwright-cli in a clean
session — never the main logged-in profile. playwright-cli refuses file://, so
serve the page from a temp dir of your own (stop the server by its PID after);
the frame lays out at ``w`` and the viewport is set to the page's full height
(a full-page shot of a tall srcdoc iframe paints only the first screen):

    D=$(mktemp -d) && mkdir -p "$D/shots"
    docker compose exec -T wt-back python -m app.mcp.widgets.dev.harness kit > "$D/kit.html"
    python3 -m http.server 8765 --bind 127.0.0.1 --directory "$D" &   # note its PID
    S=kit-shots; U=http://127.0.0.1:8765/kit.html
    playwright-cli -s=$S open "$U?shot=1"
    for t in light dark; do for w in 720 390; do
      playwright-cli -s=$S resize $((w + 32)) 900
      playwright-cli -s=$S goto "$U?shot=1&theme=$t&w=$w"
      H=$(playwright-cli -s=$S eval "document.documentElement.scrollHeight" | grep -E '^[0-9]+$')
      playwright-cli -s=$S resize $((w + 32)) "$H"
      playwright-cli -s=$S screenshot --filename="$D/shots/kit-$t-$w.png"
    done; done
    playwright-cli -s=$S close

(``&state=chatgpt`` / ``claude`` / ``empty`` / ``error`` / ``loading`` for one
state; any other card the same way, by its name.)

Not served by anything: no route imports this package; it is a CLI.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from app.mcp.widgets import TOOL_WIDGET, WIDGETS, widget_result
from app.mcp.widgets.build import connect_domains, render_html, resource_domains
from app.mcp.widgets.dev import cards_calendar, cards_kit, cards_performance, cards_post, cards_v2, fixtures
from app.mcp.widgets.dev import cards_elements, cards_generation, cards_media, cards_voice

HOST = Path(__file__).resolve().parent / "host.html"
SORTS = ("recent", "views", "likes", "replies", "reposts", "engagement")


def call_result(tool: str, body: dict, args: dict, *, with_meta: bool = True) -> dict:
    """The ``CallToolResult`` a host would receive for ``body`` — the same
    ``content`` JSON the model reads, plus the card's ``_meta``."""
    result: dict = {
        "content": [{"type": "text", "text": json.dumps(body)}],
        "isError": False,
    }
    card = widget_result(tool, body, args) if with_meta else None
    if card:
        additions, structured = card
        if additions:
            result["_meta"] = additions
        if structured is not None:
            result["structuredContent"] = structured
    return result


def error_result() -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(fixtures.error_body())}],
        "isError": True,
    }


def _key(tool: str, args: dict, page: int) -> str:
    return f"{tool}|{args.get('sort', '')}|p{page}|{args.get('limit', '')}"


# --------------------------------------------------------------------------- #
# Data sources
# --------------------------------------------------------------------------- #
class _Fixtures:
    live = False

    def list_posts(self, args: dict, cursor: Optional[str]) -> dict:
        return fixtures.list_posts_body(sort=args.get("sort", "recent"), page=2 if cursor else 1)


class _Live:
    """The account's own rows through the UNWRAPPED read tools."""

    live = True

    def __init__(self, email: str):
        from fastmcp.server.auth import AccessToken

        from app.database import SessionLocal
        from app.mcp import auth as auth_mod
        from app.models.user import User

        db = SessionLocal()
        try:
            user = db.query(User).filter(User.email == email).one_or_none()
            if user is None:
                sys.exit(f"no user {email!r} in this database")
            claims = {"user_id": str(user.id), "is_admin": False, "email": user.email,
                      "plan": user.plan, "scopes": []}
        finally:
            db.close()
        token = AccessToken(token="harness", client_id="harness", scopes=[],
                            expires_at=None, claims=claims)
        # Only the caller lookup is faked; the tool body below it is the real one.
        auth_mod.get_access_token = lambda: token

    def _run(self, fn: Callable, **kwargs: Any) -> dict:
        from app.mcp import identity
        from app.mcp.auth import resolve_caller

        async def call() -> dict:
            # Inside one task: the handle the tool notes is a contextvar.
            identity.begin()
            body = await fn.__wrapped__(**kwargs)
            return identity.stamp(body, resolve_caller())

        return asyncio.run(call())

    def list_posts(self, args: dict, cursor: Optional[str]) -> dict:
        from app.mcp.tools_content import list_posts

        return self._run(list_posts, cursor=cursor, **args)

    def list_scheduled(self, args: dict, cursor: Optional[str]) -> dict:
        from app.mcp.tools_publish import list_scheduled

        return self._run(list_scheduled, cursor=cursor, **args)


# --------------------------------------------------------------------------- #
# Per-card states and canned pages
# --------------------------------------------------------------------------- #
def _posts(src) -> tuple[dict, dict]:
    base = {"limit": 5, "include_total": True}
    states: dict = {}
    calls: dict = {}
    for sort in SORTS:
        args = {**base, "sort": sort}
        first = src.list_posts(args, None)
        calls[_key("list_posts", args, 1)] = call_result("list_posts", first, args)
        if first.get("next_cursor"):
            second = src.list_posts(args, first["next_cursor"])
            calls[_key("list_posts", args, 2)] = call_result("list_posts", second, args)
        if sort == "recent":
            states["full"] = {"tool": "list_posts", "args": args,
                              "result": call_result("list_posts", first, args)}
            states["raw fallback (no _meta)"] = {
                "tool": "list_posts", "args": args,
                "result": call_result("list_posts", first, args, with_meta=False)}
    search = {"query": "hooks that work", "limit": 5}
    states["search"] = {"tool": "search_posts", "args": search,
                        "result": call_result("search_posts", fixtures.search_posts_body(limit=5), search)}
    more = {**search, "limit": 15}
    calls[_key("search_posts", more, 1)] = call_result(
        "search_posts", fixtures.search_posts_body(limit=15), more)
    empty = {"days": 1}
    states["empty"] = {"tool": "list_posts", "args": empty,
                       "result": call_result("list_posts", fixtures.empty_posts_body(), empty)}
    states["no import"] = {"tool": "list_posts", "args": base,
                           "result": call_result("list_posts", fixtures.no_import_posts_body(), base)}
    states["importing"] = {"tool": "list_posts", "args": base,
                           "result": call_result("list_posts", fixtures.importing_posts_body(), base)}
    tea = {**base, "q": "tea"}
    states["no match (q, partly imported)"] = {"tool": "list_posts", "args": tea,
                                               "result": call_result("list_posts", fixtures.no_match_posts_body(), tea)}
    if not src.live:
        states["every account"] = {"tool": "list_posts", "args": base,
                                   "result": call_result("list_posts", fixtures.merged_posts_body(), base)}
        states["search, every account"] = {"tool": "search_posts", "args": search, "result": call_result(
            "search_posts", fixtures.merged_posts_body(search=True), search)}
    if not src.live:
        for label, body in (("three networks", fixtures.three_networks_body()),
                            ("Bluesky (no views)", fixtures.bluesky_posts_body()),
                            ("Threads (old post, no counts)", fixtures.threads_old_posts_body()),
                            ("no thumbnails", fixtures.text_only_posts_body())):
            states[label] = {"tool": "list_posts", "args": base,
                             "result": call_result("list_posts", body, base)}
    states["loading"] = {"tool": "list_posts", "args": base, "result": None}
    states["error"] = {"tool": "list_posts", "args": base, "result": error_result()}
    return states, calls


#: The upload card fixture whose token "cannot be minted" (the unavailable state).
UNMINTABLE = "00000000-0000-4000-8000-00000000dead"


def _media_upload(upload_url: Optional[str], upload_token: Optional[str] = None) -> tuple[dict, dict]:
    """The upload card's states from fixture tool dicts, through the REAL
    builder; only the token mint is replaced (no Redis in a CLI)."""
    from app.mcp.widgets import payloads_media_upload as pmu

    url = upload_url or pmu.upload_url()
    minted = {"url": url, "token": upload_token or "harness-not-a-token", "expires_in": 3600}
    pmu._mint = lambda post_id, part, folder=None: None if post_id == UNMINTABLE else minted
    args = {"post_id": "00000000-0000-4000-8000-000000000001", "part": 1}
    from app.mcp.media_chat_ops import rules_for

    landed = {"id": "00000000-0000-4000-8000-0000000000aa", "type": "image", "mime_type": "image/png",
              "size_bytes": 182_000, "file_name": "chart.png"}
    base = {"post_id": args["post_id"], "part": 1, "platform": "x", "handle": "postory_demo",
            "rules": rules_for("x")}
    waiting = {**base, "status": "awaiting_upload", "attached": [], "failed": [], "upload_card": True}
    # One draft for three accounts: one card naming each account.
    accounts = [{"platform": "x", "handle": "postory_demo", "label": "@postory_demo · X"},
                {"platform": "threads", "handle": "postory_demo", "label": "@postory_demo · Threads"},
                {"platform": "bluesky", "handle": "postory-demo.bsky.social",
                 "label": "@postory-demo.bsky.social · Bluesky"}]
    three = {**waiting, "accounts": accounts, "rules": rules_for("x", "threads", "bluesky")}
    partial = {**base, "status": "awaiting_upload", "attached": [landed], "upload_card": True, "failed": [
        {"index": 1, "code": "file_not_received", "message": "No file came through for item 2."}]}
    done = {**base, "status": "attached", "attached": [landed], "failed": [], "upload_card": False}
    shared = {**base, "status": "awaiting_upload", "upload_card": False,
              "upload_card_in_other_call": True, "upload_card_post_id": UNMINTABLE}
    tool = "attach_media_from_chat"
    # No draft: the files go to the media library (``library_files_ops``).
    from app.mcp import library_files_ops as library

    to_library = {"status": "awaiting_upload", "destination": "library", "upload_card": True,
                  "rules": library.RULES, "rule_lines": [library.RULES]}
    saved = {"status": "attached", "destination": "library", "attached": [
        {"asset_id": landed["id"], "type": "image", "mime_type": "image/png", "size_bytes": 182_000,
         "file_name": "my-product.png", "url": None}]}
    states = {
        "full": {"tool": tool, "args": args, "result": call_result(tool, waiting, args)},
        "three accounts": {"tool": tool, "args": args, "result": call_result(tool, three, args)},
        "partial": {"tool": tool, "args": args, "result": call_result(tool, partial, args)},
        "done": {"tool": tool, "args": args, "result": call_result(tool, done, args)},
        "into the library": {"tool": tool, "args": {}, "result": call_result(tool, to_library, {})},
        "saved to the library": {"tool": tool, "args": {}, "result": call_result(tool, saved, {})},
        # Another call of this request shows the card.
        "shared": {"tool": tool, "args": args, "result": call_result(tool, shared, args)},
        "shared raw": {"tool": tool, "args": args,
                       "result": call_result(tool, shared, args, with_meta=False)},
        # Redis down at mint time: the card says so instead of a dead drop zone.
        "unavailable": {"tool": tool, "args": args, "result": call_result(
            tool, {**waiting, "post_id": UNMINTABLE}, args)},
        "raw fallback (no _meta)": {"tool": tool, "args": args,
                                    "result": call_result(tool, waiting, args, with_meta=False)},
        "loading": {"tool": tool, "args": args, "result": None},
        "error": {"tool": tool, "args": args, "result": error_result()},
    }
    return states, {}


@contextmanager
def _fixture_faces():
    """Fixtures carry no user, so no connection row: while the fixture states
    are built, the account's face and the posts' thumbnails are the kit
    gallery's own images (``data:``, which the harness CSP allows; a real
    payload only ever holds https URLs on the card's CSP origins). Restored
    after, so nothing else in the process sees them."""
    from app.mcp.widgets import payload_faces, payloads

    photos = ("spring-1", "glaze-tiles", "spring-2", "glaze-dip", "spring-3")
    saved = payload_faces.connection_face, payloads._thumbnail
    # The second merged account shows its own face.
    payload_faces.connection_face = lambda platform, handle, cid: (
        {"name": "Postory Studio", "avatar_url": cards_kit.image("glaze-dip")} if handle == "postory_studio"
        else {"name": "Postory Demo", "avatar_url": cards_kit.image("avatar")})
    payloads._thumbnail = lambda item: (
        cards_kit.image(photos[sum(map(ord, str(item.get("id")))) % len(photos)])
        if item.get("media_urls") else None)
    try:
        yield
    finally:
        payload_faces.connection_face, payloads._thumbnail = saved


def _saved(path: str) -> tuple[str, dict]:
    """``--saved FILE``: a real call's ``{"tool", "args", "result"}`` (the
    ``CallToolResult`` as the MCP HTTP path returned it, its ``_meta`` too)."""
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    return TOOL_WIDGET[saved["tool"]].name, {
        "tool": saved["tool"], "args": saved.get("args") or {}, "result": saved["result"]}


BUILDERS = {"posts": _posts, "calendar": lambda src: cards_calendar.states(src, call_result, error_result), **cards_v2.builders(call_result, error_result),
            "performance": lambda _src: cards_performance.states(call_result, error_result),
            **{n: (lambda _src, fn=fn: fn(call_result, error_result)) for n, fn in cards_post.CARDS.items()}}
#: Cards whose states come from fixtures only (``dev/cards_v2.py``).
FIXTURE_ONLY = frozenset((*cards_v2.CARDS, *cards_post.CARDS, "media", "elements", "generation", "voice", "media_upload", "kit", "performance"))
#: The harness-only gallery of the kit's components (module docstring).
KIT = "kit"


def page(name: str, live_email: Optional[str] = None, media_url: Optional[str] = None,
         upload_url: Optional[str] = None, upload_token: Optional[str] = None,
         saved: Optional[list[str]] = None) -> str:
    if live_email and name in FIXTURE_ONLY:
        sys.exit(f"--live is not supported for the {name} card; it runs on fixtures only")
    src = _Live(live_email) if live_email else _Fixtures()
    with nullcontext() if live_email else _fixture_faces():
        return _page(name, src, media_url, upload_url, upload_token, saved)


def _page(name: str, src, media_url: Optional[str], upload_url: Optional[str],
          upload_token: Optional[str], saved: Optional[list[str]]) -> str:
    if name == KIT:
        uri, connect = cards_kit.URI, False
        html = render_html(cards_kit.KIT_PAGE.read_text(encoding="utf-8"), "kit.html")
    else:
        spec = WIDGETS[name]
        uri, html, connect = spec.uri, spec.html, spec.connect
    if name == KIT:
        states, calls = cards_kit.states(error_result), {}
    elif name == "media":
        states, calls = cards_media.states(call_result, error_result, media_url)
    elif name == "elements":
        states, calls = cards_elements.states(call_result, error_result)
    elif name == "generation":
        states, calls = cards_generation.states(call_result, error_result)
    elif name == "voice":
        states, calls = cards_voice.states(call_result, error_result)
    elif name == "media_upload":
        states, calls = _media_upload(upload_url, upload_token)
    else:
        states, calls = BUILDERS[name](src)
    for path in saved or ():
        card, state = _saved(path)
        if card == name:
            states = {f"saved {Path(path).stem}": state, **states}
    upload_origin = None
    if name == "media_upload" and upload_url:
        parts = urlsplit(upload_url)
        upload_origin = f"{parts.scheme}://{parts.netloc}"
    data = {
        "name": name,
        "uri": uri,
        "html": html,
        "live": src.live,
        "default_state": next(iter(states)) if saved else "full",
        "states": states,
        "calls": calls,
        "resource_domains": resource_domains(),
        "connect_domains": ([upload_origin] if upload_origin else connect_domains(connect)),
    }
    blob = json.dumps(data).replace("</", "<\\/")
    return HOST.read_text(encoding="utf-8").replace("/*@DATA@*/null", blob)


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("card", choices=sorted((*WIDGETS, KIT)))
    parser.add_argument("--live", metavar="EMAIL", help="read this dev account's rows")
    parser.add_argument("--media-url", metavar="HTTPS_URL", help="a public image for the media card's post-image state")
    parser.add_argument("--upload-url", metavar="URL", help="where the upload card posts (a mock)")
    parser.add_argument("--upload-token", metavar="TOKEN", help="a real dev upload token for the card")
    parser.add_argument("--saved", metavar="FILE", action="append",
                        help='a real call saved as {"tool", "args", "result"}: its own state, shown first')
    parser.add_argument("--new-network", action="store_true",
                        help="register a made-up network with no kit icon first (dev/cards_post.NewNetwork)")
    args = parser.parse_args(argv)
    if args.new_network:
        cards_post.register_new_network()
    if args.card != KIT:
        assert all(TOOL_WIDGET[t].name == args.card for t in WIDGETS[args.card].tools)
    sys.stdout.write(page(args.card, args.live, args.media_url, args.upload_url, args.upload_token,
                          args.saved))


if __name__ == "__main__":
    main()
