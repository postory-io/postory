"""What an in-chat card receives — an allowlist, never the tool's whole dict.

The card payload rides the result's ``_meta["postory.io/widget"]``
(``app/mcp/widgets/payloads.py``). It runs next to third-party text and a
bridge that can call tools, so each line here is a hole that would open
silently if it broke:

* every key is on the allowlist — a new field on a tool result reaches no card
  until someone names it;
* no confirmation / bulk token, idempotency key or approval URL at any depth,
  and a builder that leaks one gets NO payload rather than a scrubbed one;
* a link survives only when it lands where it claims (X for "View on X", a CSP
  origin for a thumbnail, ``links.calendar_url`` for the calendar);
* ``args`` are the call's own filters — "Load more" and the sort chips replay
  the same read with the same scope — and never its ``cursor``;
* the card names the X handle, never the Postory email in ``acting_as``;
* end to end, over a client: ``content`` is the model's full JSON as before,
  ``structuredContent`` stays None, and an error result carries no payload.
"""

from __future__ import annotations

import inspect
import json
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal, Optional, Union, get_args, get_origin, get_type_hints

import pytest
from fastmcp import Client, FastMCP

from app.mcp import links
from app.mcp.result_middleware import StructuredContentStrip
from app.mcp.widgets import PAYLOAD_KEY, widget_result
from app.mcp.widgets import payloads as P
from app.mcp.widgets.payloads_calendar import SLOT_KEYS
from app.mcp.widgets.payloads_replies import RECEIVED_ITEM_KEYS
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

PBS = "https://pbs.twimg.com/media/a.jpg"
ACTING = {"postory": "owner@example.com", "x": "me", "plan": "pro"}


def _post(**extra) -> dict:
    item = {
        "id": "1", "text": "hello", "timestamp": "2026-09-20T10:00:00Z",
        "permalink": "https://x.com/me/status/1", "views": 10, "likes": 2,
        "replies": 3, "reposts": 0, "quotes": 1, "media_urls": [PBS],
        "media_type": "IMAGE", "metrics_as_of": "2026-09-20T12:00:00Z",
        # Model-only fields a card must not receive.
        "media_view": {"tool": "get_post_media", "arguments": {"post_id": "1"}},
        "video_urls": ["https://video.twimg.com/v.mp4"],
    }
    item.update(extra)
    return item


def _scheduled(**extra) -> dict:
    item = {
        "id": "s1", "post_id": "p1", "text": "queued", "part_count": 2,
        "scheduled_at": "2026-09-25T09:00:00Z", "status": "pending",
        "mode": "auto", "created_via": "mcp", "connection_id": "c1",
        "last_error": None, "permalink": None,
    }
    item.update(extra)
    return item


# --------------------------------------------------------------------------- #
# The allowlists
# --------------------------------------------------------------------------- #
def test_a_posts_payload_holds_only_allowlisted_keys():
    body = {
        "items": [_post(), _post(id="2", similarity=0.87654, is_quote_post=True)],
        "has_more": True, "next_cursor": "abc", "total": 12,
        "freshness": {"stale": True, "last_refreshed_at": "2026-09-20T08:00:00Z",
                      "hint": "Archive refreshed …", "age_minutes": 99},
        "acting_as": ACTING, "media_note": "…", "unranked_without_metrics": 2,
    }
    payload = P.build_payload("list_posts", body, {"sort": "likes", "limit": 5})

    assert set(payload) <= {
        "v", "widget", "tool", "args", "account", "items", "has_more",
        "freshness", "sort", "next_cursor", "total", "limit_reached", "unranked",
        "import_needed", "importing",
    }
    assert payload["import_needed"] is False
    assert payload["widget"] == "posts" and payload["v"] == P.PAYLOAD_VERSION
    assert payload["sort"] == "likes" and payload["total"] == 12
    assert payload["unranked"] == 2 and payload["next_cursor"] == "abc"
    assert payload["freshness"] == {"stale": True, "as_of": "2026-09-20T08:00:00Z"}
    for item in payload["items"]:
        assert set(item) <= set(P.POST_ITEM_KEYS), set(item) - set(P.POST_ITEM_KEYS)
    assert payload["items"][1]["similarity"] == 0.877
    assert payload["items"][0]["created_at"] == "2026-09-20T10:00:00Z"


@pytest.mark.parametrize("tool", ["list_posts", "list_replies"])
@pytest.mark.parametrize("items", [[], [{"id": "1", "text": "hello", "views_available": False}]])
def test_bluesky_cards_hide_views_even_with_an_empty_page(tool, items):
    body = {"items": items, "acting_as": {"bluesky": "me.bsky.social"}}
    payload = P.build_payload(tool, body, {"sort": "views"})
    assert payload["views_available"] is False
    assert payload["args"]["sort"] == "views"  # do not rewrite a model's requested sort

    for platform in ("x", "threads"):
        other = P.build_payload(tool, {"items": items if not items else [{"id": "1", "text": "hello"}],
                                       "acting_as": {platform: "me"}}, {"sort": "views"})
        assert "views_available" not in other


def test_a_calendar_payload_holds_only_allowlisted_keys():
    """The calendar's own suite is ``test_widget_calendar.py``; here, the
    allowlist line every card keeps."""
    body = {"items": [_scheduled(), _scheduled(id="s2", status="failed",
                                               last_error="X said no", text_truncated=True)],
            "has_more": False, "account": {"id": "c1", "handle": "me"},
            "acting_as": ACTING}
    payload = P.build_payload("list_scheduled", body, {"status": "all", "connection_id": "c1"})

    assert payload["widget"] == "calendar" and payload["status"] == "all"
    assert payload["links"] == {"calendar": links.calendar_url()}
    for item in payload["items"]:
        assert set(item) <= set(SLOT_KEYS)
        # The delivery mode and the account id are not the card's to show.
        assert "mode" not in item and "connection_id" not in item
    assert payload["items"][1]["error"] == "X said no"
    assert payload["items"][1]["text_truncated"] is True
    assert P.find_forbidden(payload) == []


def test_no_forbidden_key_survives_and_a_leaking_builder_gets_nothing(monkeypatch):
    poisoned = _post(confirmation_token="t", approval_url="https://x.com/a",
                     idempotency_key="k")
    body = {"items": [poisoned], "confirmation_token": "t", "acting_as": ACTING}
    payload = P.build_payload("list_posts", body, {"idempotency_key": "k"})
    assert payload is not None and P.find_forbidden(payload) == []
    assert "confirmation_token" not in json.dumps(payload)

    # Defence in depth: a builder that copies one refuses the WHOLE payload.
    leaky = lambda tool, body, arguments: {"items": [{"confirmation_token": "t"}]}  # noqa: E731
    monkeypatch.setitem(P.BUILDERS, "list_posts", leaky)
    assert P.build_payload("list_posts", body, {}) is None
    assert widget_result("list_posts", body, {}) is None


def test_a_pending_refresh_does_not_render_an_empty_posts_card():
    pending = {"status": "pending", "freshness": {"refreshing": {"run_id": "r"}}}
    assert widget_result("list_posts", pending, {"refresh": True}) is None


def test_links_survive_only_where_they_claim_to_land(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "r2_public_url", None)
    items = [
        _post(id="a"),
        _post(id="b", media_urls=["https://evil.example/a.jpg"],
              permalink="https://x.com.evil.example/me/status/1"),
        _post(id="c", media_urls=["http://pbs.twimg.com/a.jpg"],
              permalink="javascript:alert(1)"),
        _post(id="d", media_urls=["https://media.postory.test/p.jpg"],
              permalink="http://x.com/me/status/1"),
        # urlsplit reads x.com; the browser (WHATWG: "\\" is "/") opens evil.com.
        _post(id="e", permalink="https://evil.com\\@x.com/me/status/1"),
        _post(id="f", permalink="https://user@x.com/me/status/1"),
        _post(id="g", permalink="https://x.com:8443/me/status/1"),
        _post(id="h", permalink="https://constructor/"),
        _post(id="i", permalink="https://x.com/me/status/1 https://evil.com"),
    ]
    rows = P.build_payload("list_posts", {"items": items}, {})["items"]
    assert rows[0]["thumbnail"] == PBS and rows[0]["permalink"].startswith("https://x.com/")
    for row in rows[1:4]:
        assert "thumbnail" not in row and "permalink" not in row
    for row in rows[4:]:
        assert "permalink" not in row, row["id"]

    # The R2 bucket joins the CSP — and so the thumbnail allowlist — when set.
    monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test/")
    rows = P.build_payload("list_posts", {"items": items}, {})["items"]
    assert rows[3]["thumbnail"] == "https://media.postory.test/p.jpg"

    # Threads media: any scontent-<pop> host under the CSP's *.cdninstagram.com,
    # never the bare suffix, a look-alike, a port or userinfo.
    threads = "https://scontent-cdg4-2.cdninstagram.com/v/t51/a.jpg?oh=1"
    rows = P.build_payload("list_posts", {"items": [
        _post(id=str(n), media_urls=[url]) for n, url in enumerate([
            threads,
            "https://cdninstagram.com/a.jpg",
            "https://scontent.evilcdninstagram.com/a.jpg",
            "https://scontent.cdninstagram.com:8443/a.jpg",
            "https://u@scontent.cdninstagram.com/a.jpg",
        ])
    ]}, {})["items"]
    assert rows[0]["thumbnail"] == threads
    assert all("thumbnail" not in row for row in rows[1:])

    cal = P.build_payload("list_scheduled", {"items": [
        _scheduled(permalink="https://twitter.com/me/status/9"),
        _scheduled(permalink="https://example.com/me/status/9"),
        # LinkedIn Personal: the URL publish builds. The
        # week card's slot names its network in `account`.
        _scheduled(permalink="https://www.linkedin.com/feed/update/urn:li:share:7",
                   platform="linkedin", handle="Ann Lee"),
        _scheduled(permalink="https://www.linkedin.com.evil.test/feed/update/urn:li:share:7"),
    ]}, {})["items"]
    assert cal[0]["permalink"] == "https://twitter.com/me/status/9"
    assert "permalink" not in cal[1]
    assert cal[2]["account"]["platform"] == "linkedin"
    assert cal[2]["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:7"
    assert "permalink" not in cal[3]


def test_an_archive_never_imported_says_so():
    """``initial_import_needed`` with nothing ``saved`` (archive_freshness) →
    the card's import hint, not "No posts in this range". An archive that holds
    posts but never ran a full import is no "not imported"."""
    never = {"items": [], "freshness": {"stale": False, "initial_import_needed": True,
                                        "missing_streams": ["posts"], "saved": {"posts": 0}, "hint": "…"}}
    held = {"items": [], "freshness": {**never["freshness"], "saved": {"posts": 212}}}
    partial = {"items": [], "freshness": {"stale": False, "initial_import_needed": False}}
    assert P.build_payload("list_posts", never, {})["import_needed"] is True
    assert P.build_payload("search_posts", never, {"query": "x"})["import_needed"] is True
    assert P.build_payload("list_posts", held, {"q": "tea"})["import_needed"] is False
    assert P.build_payload("list_posts", partial, {})["import_needed"] is False
    assert P.build_payload("list_posts", {"items": []}, {})["import_needed"] is False


def test_args_are_the_calls_own_filters_and_never_its_cursor():
    args = P._args("list_posts", {
        "sort": "views", "limit": 5, "days": 30, "include_total": True, "q": "x" * 200,
        "cursor": "abc", "confirm": True, "nested": {"a": 1}, "since": "",
    })
    assert args == {"sort": "views", "limit": 5, "days": 30,
                    "include_total": True, "q": "x" * 200, "refresh": False}
    assert P._args("search_posts", {"query": "hooks", "sort": "likes"}) == {"query": "hooks", "refresh": False}
    assert P._args("list_scheduled", {"status": "failed", "limit": 5, "cursor": "c"}) == {
        "status": "failed", "limit": 5}
    assert P._args("list_posts", None) == {"refresh": False}


def test_a_replayed_string_is_exactly_what_the_tool_accepted():
    # search_posts takes a 500-character query: a 300-character one must reach
    # "Load more" unchanged, or the card re-runs a different search.
    query = "why did my reach drop " * 13 + "q" * 14
    assert len(query) == 300
    payload = P.build_payload("search_posts", {"items": []}, {"query": query, "limit": 10})
    assert payload["args"] == {"query": query, "limit": 10, "refresh": False}
    # Over the tool's own limit: dropped whole, never cut to a different value.
    assert P._args("list_posts", {"q": "x" * 201, "limit": 5}) == {"limit": 5, "refresh": False}
    assert P._args("search_posts", {"query": "x" * 501}) == {"refresh": False}


def _schema_limit(hint) -> Optional[int]:
    """A parameter's string limit from its annotation: ``Field(max_length)``,
    or the longest value of a ``Literal``; None for a non-string."""
    origin = get_origin(hint)
    if origin is Annotated:
        base, *extras = get_args(hint)
        for extra in extras:
            for rule in getattr(extra, "metadata", ()):
                if getattr(rule, "max_length", None) is not None:
                    return rule.max_length
        return _schema_limit(base)
    if origin is Literal:
        return max(len(v) for v in get_args(hint) if isinstance(v, str))
    if origin is Union:
        limits = [_schema_limit(a) for a in get_args(hint) if a is not type(None)]
        return next((x for x in limits if x is not None), None)
    return None


def test_the_replay_limits_are_the_tools_own_schema_limits():
    from app.mcp.tools_content import list_posts, list_replies
    from app.mcp.tools_images import get_image_generation
    from app.mcp.tools_publish import list_scheduled
    from app.mcp.tools_received import list_received_replies
    from app.mcp.tools_search import search_posts
    from app.mcp.tools_videos import get_video_generation

    tools = {"list_posts": list_posts, "search_posts": search_posts,
             "list_scheduled": list_scheduled, "list_received_replies": list_received_replies,
             "list_replies": list_replies, "get_image_generation": get_image_generation,
             "get_video_generation": get_video_generation}
    assert set(tools) == set(P.ARG_KEYS) == set(P.ARG_MAX_LEN)
    for name, fn in tools.items():
        hints = get_type_hints(inspect.unwrap(fn), include_extras=True)
        schema = {k: _schema_limit(hints[k]) for k in P.ARG_KEYS[name]}
        strings = {k: v for k, v in schema.items() if v is not None}
        assert P.ARG_MAX_LEN[name] == strings, name


def test_the_card_names_the_handle_never_the_email():
    body = {"items": [], "acting_as": ACTING}
    payload = P.build_payload("search_posts", body, {"query": "q"})
    # No caller here (no request): the face is acting_as's alone.
    assert payload["account"] == {"handle": "me", "platform": "x"}
    assert "owner@example.com" not in json.dumps(payload)
    assert "sort" not in payload  # search is ranked by similarity, no chips
    # No handle at all → an empty account, not a guess.
    assert P.build_payload("list_posts", {"items": []}, {})["account"] == {}


def test_a_tool_without_a_card_or_a_non_dict_body_gets_nothing():
    assert P.build_payload("list_accounts", {"items": []}, {}) is None
    assert widget_result("list_accounts", {"items": []}, {}) is None
    # A card that reads the caller's rows is never built without a caller.
    assert widget_result("list_drafts", {"items": []}, {}) is None
    assert widget_result("list_posts", ["not", "a", "dict"], {}) is None


# --------------------------------------------------------------------------- #
# End to end, over a client, on the real tools
# --------------------------------------------------------------------------- #
@pytest.fixture()
def owner(db, monkeypatch):
    from tests.factories import make_user, make_x_connection
    from tests.unit.mcp._caller import as_caller

    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    connection.platform_display_name = "Me Myself"
    connection.platform_avatar_url = "https://pbs.twimg.com/profile_images/1/me_400x400.jpg"
    db.flush()
    as_caller(monkeypatch, db, user)
    return user, connection


def _server() -> FastMCP:
    from app.mcp.server import register_tools

    server = FastMCP("widget-payload-test", middleware=[StructuredContentStrip()])
    register_tools(server)
    return server


@pytest.mark.db
async def test_list_posts_over_the_wire(db, fake_redis, owner):
    from app.models.x_import import XImportedPost

    user, connection = owner
    at = datetime(2026, 9, 20, 10, tzinfo=timezone.utc)
    db.add_all([
        # A text post WITH replies: ``replies`` is an int on a post item, and
        # ``tools_post_media._has_media_view`` iterated it — list_posts raised
        # TypeError for every such page (found building this card).
        XImportedPost(user_id=user.id, social_connection_id=connection.id,
                      platform_post_id="10", text="just text", posted_at=at,
                      replies=3, likes=7, views=100,
                      permalink="https://x.com/me/status/10"),
        XImportedPost(user_id=user.id, social_connection_id=connection.id,
                      platform_post_id="11", text="<b>a photo</b>",
                      posted_at=at - timedelta(days=1), media_type="IMAGE",
                      media_urls=[PBS], permalink="https://x.com/me/status/11"),
    ])
    db.flush()

    args = {"limit": 5, "sort": "likes"}
    async with Client(_server()) as client:
        result = await client.call_tool("list_posts", args)
        refused = await client.call_tool(
            "list_posts", {"connection_id": "not-a-uuid"}, raise_on_error=False)

    assert result.is_error is False and result.structured_content is None
    body = json.loads(result.content[0].text)
    # The model's copy is the full tool dict, model-only fields included.
    assert body["acting_as"]["postory"] == user.email
    assert any("media_view" in item for item in body["items"])
    payload = result.meta[PAYLOAD_KEY]
    # The account's face from the caller's own connection row (payload_faces).
    assert payload["args"] == {**args, "refresh": False} and payload["account"] == {
        "handle": "me", "platform": "x", "name": "Me Myself",
        "avatar_url": "https://pbs.twimg.com/profile_images/1/me_400x400.jpg"}
    assert "avatar" not in result.content[0].text  # the model's copy did not grow
    assert [i["id"] for i in payload["items"]] == [i["id"] for i in body["items"]]
    by_id = {i["id"]: i for i in payload["items"]}
    assert by_id["10"]["replies"] == 3 and "thumbnail" not in by_id["10"]
    assert by_id["11"]["thumbnail"] == PBS and by_id["11"]["media_type"] == "IMAGE"
    assert by_id["11"]["text"] == "<b>a photo</b>"  # raw: the card sets textContent
    assert user.email not in json.dumps(payload)

    assert refused.is_error is True
    assert PAYLOAD_KEY not in (refused.meta or {})


@pytest.mark.db
async def test_list_scheduled_over_the_wire(db, fake_redis, owner):
    from tests.factories import make_post, make_scheduled_post

    user, connection = owner
    connection.platform_display_name = "Me Myself"
    connection.platform_avatar_url = "https://pbs.twimg.com/profile_images/1/me_400x400.jpg"
    post = make_post(db, user, content="going out soon", status="scheduled",
                     social_connection_id=connection.id)
    make_scheduled_post(db, user, post, connection,
                        scheduled_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.flush()

    async with Client(_server()) as client:
        result = await client.call_tool("list_scheduled", {"status": "active"})

    assert result.structured_content is None
    body = json.loads(result.content[0].text)
    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "calendar" and payload["status"] == "active"
    assert payload["links"] == {"calendar": links.calendar_url()}
    assert [i["id"] for i in payload["items"]] == [i["id"] for i in body["items"]]
    slot = payload["items"][0]
    assert slot["text"] == "going out soon" and slot["state"] == "scheduled"
    assert "mode" not in slot and "connection_id" not in slot
    # The face from the caller's own connection row (``payloads_calendar._lookup``).
    assert slot["account"] == {"platform": "x", "handle": "me", "name": "Me Myself",
                               "avatar_url": "https://pbs.twimg.com/profile_images/1/me_400x400.jpg"}
    assert "Me Myself" not in result.content[0].text  # the model's copy did not grow
    assert payload["week_starts_on"] == 1 and payload["tz"]
    assert P.find_forbidden(payload) == []


# --------------------------------------------------------------------------- #
# Widgets v2 — the reply cards and the scan cards
# --------------------------------------------------------------------------- #
def test_received_replies_keep_the_card_off_the_models_working_set():
    from app.mcp.widgets.dev import fixtures_replies as fr

    listing = P.build_payload("list_received_replies", fr.received_body(), {"days": 7})
    assert listing["controls"] is True and listing["unanswered_only"] is True
    assert listing["next_cursor"] and listing["total"] == 8
    assert P.build_payload("list_received_replies", fr.received_body(),
                           {"unanswered_only": False})["unanswered_only"] is False
    all_body = {**fr.received_body(), "unanswered_total": 2}
    assert P.build_payload("list_received_replies", all_body,
                           {"unanswered_only": False})["unanswered_total"] == 2
    zero_body = {**fr.received_body(), "unanswered_total": 0}
    assert P.build_payload("list_received_replies", zero_body,
                           {"unanswered_only": False})["unanswered_total"] == 0
    batch = P.build_payload("get_replies_to_answer", fr.to_answer_body(), {"limit": 3})
    # The drafting batch is the model's: no chips, no paging, no examples.
    assert batch["controls"] is False and batch["args"] == {}
    assert "examples" not in json.dumps(batch) and "never on the card" not in json.dumps(batch)
    for row in listing["items"] + batch["items"]:
        assert set(row) <= set(RECEIVED_ITEM_KEYS), set(row) - set(RECEIVED_ITEM_KEYS)
        assert row["permalink"].startswith("https://x.com/")
    assert batch["items"][0]["reply_url"].startswith("https://x.com/intent/")
    # An unsafe reply link is rebuilt from the status id, never copied.
    item = {**fr.to_answer_body()["items"][0], "reply_url": "https://evil.example/intent"}
    row = P.build_payload("get_replies_to_answer", {"items": [item]}, {})["items"][0]
    assert row["reply_url"].startswith("https://") and "evil" not in row["reply_url"]


def test_reply_cards_keep_valid_social_authors_and_drop_hostile_handles():
    from app.mcp.widgets.dev import fixtures_replies as fr
    from app.mcp.widgets.payload_common import _social_handle

    bluesky = fr.received_body()
    bluesky["acting_as"] = {"bluesky": "owner.bsky.social"}
    bluesky["items"][0].update({
        "permalink": "https://bsky.app/profile/accelerator-xyz.bsky.social/post/abc123",
        "reply_url": "https://bsky.app/profile/accelerator-xyz.bsky.social/post/abc123",
        "author": {"username": "accelerator-xyz.bsky.social"},
    })
    first = P.build_payload("list_received_replies", bluesky, {})["items"][0]
    assert first["platform"] == "bluesky"
    assert first["author"] == {"username": "accelerator-xyz.bsky.social"}
    assert first["reply_url"].startswith("https://bsky.app/")

    threads = fr.received_body()
    threads["acting_as"] = {"threads": "owner.name"}
    threads["items"][0].update({
        "permalink": "https://www.threads.net/@first.last_name/post/abc123",
        "author": {"username": "first.last_name", "display_name": None},
    })
    row = P.build_payload("list_received_replies", threads, {})["items"][0]
    assert row["platform"] == "threads" and row["author"]["username"] == "first.last_name"

    for bad in ("evil.com/x", "a b", "a..b", "-a.com", "x.123", "a" * 250 + ".com",
                "a.\u202eevil", "javascript:evil.com"):
        assert _social_handle(bad, "bluesky") is None
    assert _social_handle("first.last_name", "x") is None


def test_reply_plan_and_parent_handles_follow_account_platform():
    from app.mcp.widgets.dev import fixtures_replies as fr

    own = fr.list_replies_body()
    own["acting_as"] = {"bluesky": "owner.bsky.social"}
    own["items"][0]["permalink"] = "https://bsky.app/profile/owner.bsky.social/post/abc123"
    own["items"][0]["parent"]["author_username"] = "reader-name.bsky.social"
    row = P.build_payload("list_replies", own, {})["items"][0]
    assert row["parent"]["author_username"] == "reader-name.bsky.social"

    plan = fr.answer_plan_body(approval=False)
    plan["acting_as"] = {"bluesky": "owner.bsky.social"}
    plan["items"][0]["preview"]["reply_to"]["author"] = "reader-name.bsky.social"
    assert P.build_payload("answer_replies", plan, {})["lines"][0]["reply_to"]["author"] == "reader-name.bsky.social"


def test_my_replies_carry_search_notes_and_parent_groups():
    from app.mcp.widgets.dev import fixtures_replies as fr

    search = P.build_payload("search_replies", fr.search_replies_body(), {"query": "q"})
    assert search["limit_reached"] is True and search["coverage_note"].startswith("Searched")
    assert search["items"][0]["similarity"] == 0.83
    groups = P.build_payload("search_replies_by_parent", fr.by_parent_body(), {"query": "q"})
    assert "items" not in groups and groups["groups"][0]["more"] == 3
    assert P.build_payload("list_replies", fr.no_import_replies_body(), {})["import_needed"] is True


def test_the_reply_plan_card_carries_the_batch_price():
    from app.mcp.widgets.dev import fixtures_replies as fr

    chat = P.build_payload("answer_replies", fr.answer_plan_body(approval=False), {})
    assert chat["credits_total"] == 6 and chat["deliveries"] == 2
    assert chat["approval_required"] is False and chat["approval_status"] == "needs_chat_yes"
    body = fr.answer_plan_body(approval=False)
    for bad in (True, "6", -1, 10**9, float("nan")):
        body["cost"] = {"deliveries": 2, "credits_total": bad}
        assert "credits_total" not in P.build_payload("answer_replies", body, {}), bad
    body["cost"] = {"deliveries": 2, "credits_total": 4.5}
    assert P.build_payload("answer_replies", body, {})["credits_total"] == 4.5


def test_the_approve_link_is_rebuilt_never_copied(monkeypatch):
    from app.mcp.widgets.dev import fixtures_replies as fr

    body = fr.answer_plan_body(approval=True)
    payload = P.build_payload("answer_replies", body, {"confirm": False})
    assert payload["phase"] == "plan" and payload["approval_required"] is True
    assert payload["links"]["approve"] == body["approval_url"]
    assert payload["deliveries"] == 2 and payload["refused"] == 1
    assert P.find_forbidden(payload) == [] and "tok_never" not in json.dumps(payload)
    assert payload["args"] == {}

    good = body["approval_url"]
    proposal = good.split("proposal=", 1)[1]
    ours = links.approval_url(proposal)
    for bad in (
        ours.replace("/ai-apps/approve", "/ai-apps/approvex"),
        ours.replace(links.approval_url("x").split("/ai-apps")[0], "https://evil.example"),
        ours + "&next=https://evil.example",
        ours + "#frag",
        links.approval_url("short"),
        links.approval_url(proposal[:-1] + "/"),
        ours.replace("://", "://user@"),
        ours + "\\@evil.example",
        12,
    ):
        refused = P.build_payload("answer_replies", {**body, "approval_url": bad}, {})
        assert "links" not in refused, bad
    # No approval required → no link, even when a URL rides along.
    plain = P.build_payload("answer_replies", {**body, "approval_required": False}, {})
    assert "links" not in plain

    outcome = P.build_payload("answer_replies", fr.answer_outcome_body(), {"confirm": True})
    assert outcome["phase"] == "outcome" and (outcome["sent"], outcome["queued"], outcome["failed"]) == (1, 1, 1)
    assert outcome["lines"][0]["permalink"].startswith("https://x.com/")
    assert outcome["lines"][0]["reply_to"] == payload["lines"][0]["reply_to"]
    assert outcome["lines"][0]["parts"] == payload["lines"][0]["parts"]
    assert all("note" not in line for line in outcome["lines"])
    assert outcome["lines"][2]["error"]["message"] == "X refused this reply."








@pytest.mark.db
async def test_list_received_replies_over_the_wire(db, fake_redis, owner):
    async with Client(_server()) as client:
        result = await client.call_tool("list_received_replies", {"days": 7})

    assert result.is_error is False and result.structured_content is None
    body = json.loads(result.content[0].text)
    payload = result.meta[PAYLOAD_KEY]
    assert payload["widget"] == "received_replies" and payload["controls"] is True
    assert payload["args"] == {"days": 7, "refresh": False}
    assert len(payload["items"]) == len(body["items"])
    assert P.find_forbidden(payload) == []


def test_the_cards_networks_are_the_registrys():
    """The networks a card shows an account on are the ones the MCP surface
    publishes to, read from the network registry as ``accounts.py`` reads them
    (a paused network is not one) — no builder keeps its own copy."""
    import re
    from pathlib import Path

    from app.mcp.accounts import publish_platforms as surface
    from app.mcp.widgets import payload_common
    from app.services.networks.registry import publish_platforms

    # The card code reads the call's networks (``networks.publish_platforms``), as accounts do.
    assert surface() == tuple(publish_platforms())
    assert payload_common._acting_platform({"acting_as": {"postory": "a@b.c", "threads": "me"}}) == "threads"
    copy = re.compile(r"PLATFORMS = \(|for \w+ in \(\"x\", \"threads\", \"bluesky\"\)")
    for path in Path(payload_common.__file__).parent.glob("*.py"):
        assert not copy.search(path.read_text(encoding="utf-8")), path.name
