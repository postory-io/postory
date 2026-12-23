"""Comments and numbers of every account at once.

``list_received_replies``, ``get_replies_to_answer`` and
``get_performance_summary`` asked "which account?" first. With two or more
accounts, none named and no default they answer over all of them now:

* one page, newest first across the accounts, with one cursor and no gap;
  each row names its account and each ``accounts`` entry its own count;
* never a paid refresh: one call cannot wait on, or charge for, a walk per account;
* a ``post_id`` fixes the account, as it always did;
* an answer is drafted by its account's own writing rules;
* the numbers come back short: one line per account, the sums, the best posts;
* a named account and the default still answer alone, as before.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.tools_insights import get_performance_summary
from app.mcp.tools_received import get_replies_to_answer, list_received_replies
from app.mcp.widgets import payloads as P
from app.mcp.widgets.payloads_performance import ACCOUNT_ROW_KEYS, ACCOUNTS_KEYS
from app.mcp.widgets.pages import PAGE_KEYS
from app.mcp.widgets.payload_common import CLOCK_KEYS
from tests.factories import make_bluesky_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp.test_mcp_insights import _post
from tests.unit.mcp.test_mcp_received_replies import _received

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture()
def two(db, monkeypatch, fake_redis):
    """An X and a Bluesky account with comments on both; a refresh is a failure."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="owner", created_at=_CONNECTED_AT)
    sky = make_bluesky_connection(
        db, user, platform_username="owner.bsky.social", created_at=_CONNECTED_AT + timedelta(days=1))
    as_caller(monkeypatch, db, user)
    for conn, pid, hours in ((x, "2001", 1), (sky, "at://a/app.bsky.feed.post/1", 2), (x, "2002", 3),
                             (sky, "at://a/app.bsky.feed.post/2", 4), (x, "2003", 5)):
        _received(db, conn, pid, hours=hours)

    from app.mcp import auto_refresh

    calls = []

    async def counted(_caller, connection_id, *_args, **_kwargs):
        calls.append(str(connection_id))
        return None

    monkeypatch.setattr(auto_refresh, "refresh_before_read", counted)
    return user, x, sky, calls


async def test_every_accounts_comments_come_back_newest_first_with_one_cursor(two):
    _user, x, sky, refreshes = two
    seen, cursor, pages = [], None, 0
    while True:
        body = await list_received_replies(limit=2, cursor=cursor)
        pages += 1
        seen += [(i["id"], i["platform"], i["connection_id"]) for i in body["items"]]
        assert body["total"] == 5
        if not body["has_more"]:
            break
        cursor = body["next_cursor"]
    assert pages == 3
    assert [s[0] for s in seen] == [
        "2001", "at://a/app.bsky.feed.post/1", "2002", "at://a/app.bsky.feed.post/2", "2003"]
    assert {s[1:] for s in seen} == {("x", str(x.id)), ("bluesky", str(sky.id))}
    assert {a["connection_id"]: a["total"] for a in body["accounts"]} == {str(x.id): 3, str(sky.id): 2}
    assert refreshes == [], "a read over every account never refreshes, so it never charges"


async def test_a_named_account_and_the_default_still_answer_alone(db, two):
    user, x, sky, refreshes = two
    named = await list_received_replies(connection_id=str(sky.id))
    assert named["total"] == 2 and "accounts" not in named and refreshes == [str(sky.id)]
    user.mcp_default_connection_id = x.id
    db.flush()
    assert (await list_received_replies())["total"] == 3
    assert refreshes[-1] == str(x.id)


async def test_a_merged_cursor_never_walks_one_account(two):
    _user, x, _sky, _ = two
    page = await list_received_replies(limit=2)
    with pytest.raises(ToolError) as raised:
        await list_received_replies(connection_id=str(x.id), limit=2, cursor=page["next_cursor"])
    assert json.loads(str(raised.value))["code"] == "bad_cursor"


async def test_a_post_id_reads_the_account_that_holds_it_or_asks(db, two):
    _user, x, _sky, refreshes = two
    _post(db, x, datetime.now(timezone.utc) - timedelta(days=1)).platform_post_id = "100"
    db.flush()
    body = await list_received_replies(post_id="100")
    assert body["total"] == 3 and "accounts" not in body and refreshes == [str(x.id)]
    with pytest.raises(ToolError) as raised:
        await list_received_replies(post_id="777")
    assert json.loads(str(raised.value))["code"] == "account_choice_required"


async def test_answers_are_prepared_by_each_accounts_own_rules(two):
    _user, x, sky, _ = two
    body = await get_replies_to_answer(limit=4, examples_per_reply=0)
    assert [i["platform"] for i in body["items"]] == ["x", "bluesky", "x", "bluesky"]
    assert "writing_profile" not in body and "writer_instructions" not in body
    entries = {a["connection_id"]: a for a in body["accounts"]}
    assert set(entries) == {str(x.id), str(sky.id)}
    assert all("writing_profile" in a and "writer_instructions" in a for a in entries.values())
    # `answer_replies` takes one account per call: the page says so.
    assert "one batch per connection_id" in body["accounts_note"]

    picked = await get_replies_to_answer(
        reply_ids=["at://a/app.bsky.feed.post/2", "2001", "9999"], examples_per_reply=0)
    assert [i["id"] for i in picked["items"]] == ["at://a/app.bsky.feed.post/2", "2001"]
    assert picked["not_found"] == ["9999"] and "total" not in picked


async def test_the_numbers_of_every_account_are_one_short_answer(db, two):
    _user, x, sky, refreshes = two
    day = datetime.now(timezone.utc) - timedelta(days=2)
    _post(db, x, day, text="x best", views=100, likes=9, replies=1)
    _post(db, x, day - timedelta(hours=1), text="x second", views=50, likes=2)
    _post(db, sky, day, text="sky best", likes=5)
    _post(db, sky, day - timedelta(hours=1), text="sky last", likes=1)

    body = await get_performance_summary(days=30)
    assert body["totals"]["items"] == 4 and body["totals"]["engagement"] == 18
    assert body["totals"]["views"] == 150  # Bluesky gives none
    lines = {a["platform"]: a for a in body["accounts"]}
    assert lines["x"]["totals"]["engagement"] == 12 and lines["x"]["engagement_rate_pct"] == 8.0
    assert lines["bluesky"]["totals"]["likes"] == 6 and "views" not in lines["bluesky"]["totals"]
    assert lines["bluesky"]["views_available"] is False
    assert [(t["text"], t["platform"]) for t in body["top"]] == [
        ("x best", "x"), ("sky best", "bluesky"), ("x second", "x")]
    assert "daily" not in body and "connection_id" in body["accounts_note"]
    assert refreshes == []

    # A post whose counts were never read is said, in the sums and in the card, never a silent 0.
    _post(db, sky, day, text="sky new", provisional=True)
    unread = await get_performance_summary(days=30)
    assert unread["totals"]["items"] == 4 and unread["excluded"] == {"no_metrics": 1}
    assert "1 item(s) have no counts yet" in unread["accounts_note"]
    drawn = P.build_payload("get_performance_summary", unread, {"days": 30})
    assert drawn["no_metrics"] == 1 and set(drawn) <= set(ACCOUNTS_KEYS) | CLOCK_KEYS | PAGE_KEYS
    assert [row.get("no_metrics") for row in drawn["accounts"] if row["platform"] == "bluesky"] == [1]

    one = await get_performance_summary(connection_id=str(x.id), days=30)
    assert "daily" in one and "accounts" not in one

    # Its card: a row per account, and nothing the card does not draw.
    card = P.build_payload("get_performance_summary", body, {"days": 30})
    assert card["kind"] == "accounts" and len(card["accounts"]) == 2
    assert set(card) <= set(ACCOUNTS_KEYS) | CLOCK_KEYS | PAGE_KEYS
    assert all(set(row) <= set(ACCOUNT_ROW_KEYS) for row in card["accounts"])
    assert P.find_forbidden(card) == []
    assert str(x.id) not in json.dumps(card["accounts"])
