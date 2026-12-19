"""MCP archive reads: gaps a live end-to-end test found.

* a legacy STUB post (the legacy copy of the voice store) says "no metrics",
  not "zero engagement", and still links to X;
* X's HTML entities are decoded on the way out;
* ``q`` matches from a word start ("AI" is not "email"), and the Data page's
  page and count agree with it;
* ``sort`` ranks by a metric, stubs last, with a cursor bound to its sort;
* every read tool carries a ``freshness`` block — stale with what is true of
  it, or fresh with when it was last refreshed —
  on the account's one stamp and one hour, and
  ``get_archive_summary`` answers "how fresh is it, what ran last, what a
  refresh costs".
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.mcp.archive_freshness import NOT_REFRESHED_ACTION, age_lead, freshness_block
from app.mcp.common import encode_cursor
from app.mcp.errors import McpFailure
from app.mcp.scopes import SCOPE_DATA, SCOPE_IMPORT, SCOPE_READ
from app.mcp.tools_accounts import get_archive_summary
from app.mcp.tools_content import _decode_cursor_for, _next_cursor, list_posts
from app.models.x_import import XImportedPost, XImportedReply, XImportRun
from app.services import x_import_mcp as svc
from app.services.x_data import read
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_AT = datetime(2026, 8, 10, tzinfo=timezone.utc)


@pytest.fixture()
def conn(db):
    user = make_user(db)
    # No profile count: the thin rules below are the count-unknown ones; the
    # tests set ``tweet_count`` themselves.
    return make_x_connection(
        db, user, platform_user_id="1", platform_username="owner", tweet_count=None
    )


def _post(db, conn, *, text="a post", post_id=None, stub=False, **metrics):
    """An imported post; ``stub=True`` is the legacy stub's shape (no permalink)."""
    post_id = post_id or str(uuid.uuid4().int)[:19]
    row = XImportedPost(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=post_id,
        text=text,
        posted_at=_AT,
        permalink=None if stub else f"https://x.com/owner/status/{post_id}",
        **metrics,
    )
    db.add(row)
    db.flush()
    return row


# --------------------------------------------------------------------------- #
# metrics_as_of (MCP Wave A B2)
# --------------------------------------------------------------------------- #
def test_every_item_says_when_its_counts_were_written(db, conn):
    """Counts are a snapshot: an inserted row's is its ``created_at``, a row a
    later run rewrote (``import_run_id`` moves with the ``DO UPDATE``) takes
    that run's start, and a stub — whose counts are no snapshot — has none."""
    plain = _post(db, conn, post_id="1700000000000000011", likes=2)
    rewritten = _post(db, conn, post_id="1700000000000000012", likes=9)
    stub = _post(db, conn, post_id="1700000000000000013", stub=True)
    later = datetime.now(timezone.utc) + timedelta(days=1)
    run = _refresh_run(db, conn)
    run.started_at = later
    rewritten.import_run_id = run.id
    db.flush()

    items = {i["id"]: i for i in svc.list_posts(db, [conn.id])["items"]}
    as_of = {pid: items[pid].get("metrics_as_of") for pid in items}
    assert datetime.fromisoformat(as_of[plain.platform_post_id]) == plain.created_at
    assert as_of[plain.platform_post_id].endswith("+00:00")
    assert datetime.fromisoformat(as_of[rewritten.platform_post_id]) == later
    assert as_of[stub.platform_post_id] is None


# --------------------------------------------------------------------------- #
# Stubs
# --------------------------------------------------------------------------- #
def test_a_stub_has_no_metrics_and_a_derived_permalink(db, conn):
    _post(db, conn, post_id="1700000000000000001", stub=True)
    _post(db, conn, post_id="upe:" + str(uuid.uuid4()), stub=True)
    _post(db, conn, post_id="1700000000000000009", likes=4, views=50)

    items = {i["id"]: i for i in svc.list_posts(db, [conn.id])["items"]}
    real = items["1700000000000000009"]
    assert (real["likes"], real["views"]) == (4, 50)
    assert "metrics_available" not in real

    stub = items["1700000000000000001"]
    # Not null either: `metrics_available: false` already says why, and five
    # nulls beside it are five keys a model reads past for nothing.
    assert all(k not in stub for k in ("views", "likes", "replies", "reposts", "quotes"))
    assert stub["metrics_available"] is False
    assert stub["permalink"] == "https://x.com/i/web/status/1700000000000000001"

    upe = next(i for key, i in items.items() if key.startswith("upe:"))
    assert upe["permalink"] is None, "never a link for an id X does not know"
    assert svc.posts_without_metrics(db, conn.id) == 2


# --------------------------------------------------------------------------- #
# HTML entities
# --------------------------------------------------------------------------- #
def test_entities_are_decoded_in_items_and_parents(db, conn):
    _post(db, conn, text="Q&amp;A: 1 &lt; 2 &gt; 0")
    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id="r1", text="yes &amp; no", posted_at=_AT,
        parent_post_id="p1", parent_text="this &gt; that",
        permalink="https://x.com/i/web/status/r1",
    ))
    db.flush()

    assert svc.list_posts(db, [conn.id])["items"][0]["text"] == "Q&A: 1 < 2 > 0"
    reply = svc.list_replies(db, [conn.id])["items"][0]
    assert reply["text"] == "yes & no"
    assert reply["parent"]["text"] == "this > that"
    grouped = svc.search_replies_by_parent(db, [conn.id], "that")
    assert grouped[0]["parent"]["text"] == "this > that"


# --------------------------------------------------------------------------- #
# q: word start
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("AI", {"AI tools are here", "love #ai"}),
        ("grow", {"my growth story"}),
        ("$600", {"it costs $600 now"}),
        ("@bob", {"thanks@bob"}),
        ("a.i", set()),  # the dot is a literal, not "any character"
    ],
)
def test_q_matches_from_a_word_start(db, conn, q, expected):
    for text in (
        "AI tools are here", "love #ai", "check your email", "wait against it",
        "my growth story", "it costs $600 now", "thanks@bob", "aXi",
    ):
        _post(db, conn, text=text)

    got = {i["text"] for i in svc.list_posts(db, [conn.id], q=q, limit=50)["items"]}
    assert got == expected
    # The Data page reads the same clause, and its count agrees with its page.
    page = read.list_content(db, conn.id, stream="posts", q=q, limit=50)
    assert {i["text"] for i in page["items"]} == expected
    assert page["coverage"]["total"] == len(expected)


# --------------------------------------------------------------------------- #
# sort
# --------------------------------------------------------------------------- #
def test_metric_sort_ranks_stubs_last_and_pages_by_offset(db, conn):
    _post(db, conn, text="stub", post_id="1700000000000000005", stub=True)
    _post(db, conn, text="low", post_id="1700000000000000001", views=10, likes=9)
    _post(db, conn, text="high", post_id="1700000000000000002", views=900, likes=1)
    _post(db, conn, text="tie-a", post_id="1700000000000000003", views=50, replies=5)
    _post(db, conn, text="tie-b", post_id="1700000000000000004", views=50, quotes=5)

    by_views = svc.list_posts(db, [conn.id], sort="views", limit=10)["items"]
    assert [i["text"] for i in by_views] == ["high", "tie-b", "tie-a", "low", "stub"]
    by_engagement = svc.list_posts(db, [conn.id], sort="engagement", limit=10)["items"]
    assert [i["text"] for i in by_engagement][:1] == ["low"]
    assert by_engagement[-1]["text"] == "stub"

    first = svc.list_posts(db, [conn.id], sort="views", limit=2)
    second = svc.list_posts(db, [conn.id], sort="views", limit=2, offset=2)
    assert first["has_more"] and second["has_more"]
    assert [i["text"] for i in first["items"] + second["items"]] == [
        "high", "tie-b", "tie-a", "low",
    ]
    # Filters still apply to a ranking.
    only = svc.list_posts(db, [conn.id], sort="views", q="tie")["items"]
    assert [i["text"] for i in only] == ["tie-b", "tie-a"]


# --------------------------------------------------------------------------- #
# Freshness: one stamp, one hour
# --------------------------------------------------------------------------- #
@pytest.fixture()
def account(db, monkeypatch):
    """A user, their X account, and every tool call running as them."""
    user = make_user(db)
    conn = make_x_connection(
        db, user, platform_user_id="1", platform_username="owner"
    )
    as_caller(monkeypatch, db, user)
    return user, conn


def _refresh_run(db, conn, *, hours_ago=0, minutes_ago=0, kind="refresh"):
    """One landed refresh: the account's one stamp is when it started."""
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago, minutes=minutes_ago)
    row = XImportRun(
        user_id=conn.user_id, social_connection_id=conn.id,
        requested_posts=0, requested_replies=0, kind=kind, trigger="user",
        status="completed", created_at=at, started_at=at, completed_at=at,
        credit_budget=1, credits_charged=1, new_posts=3,
        result_json={"streams": ["posts"]},
    )
    db.add(row)
    db.flush()
    return row


def test_every_stream_shares_the_accounts_one_hour(db, conn):
    """Was a window per stream (10 min for replies, 20 on Threads/Bluesky)."""
    _refresh_run(db, conn, minutes_ago=50)
    block = freshness_block(db, conn, ("received_replies",), has_import_scope=True)
    assert block["stale"] is False and block["age_minutes"] == 50
    _refresh_run(db, conn, hours_ago=2)
    conn_stale = make_x_connection(db, make_user(db), platform_user_id="2")
    never = freshness_block(db, conn_stale, ("received_replies",), has_import_scope=True)
    assert never["stale"] is True and never["hint"].startswith("Replies to your posts have never been refreshed.")


@pytest.mark.parametrize("refreshed", [{"minutes_ago": 5}, {"hours_ago": 80}, None], ids=["fresh", "stale", "never"])
@pytest.mark.parametrize("saved", [True, False], ids=["saved", "none-saved"])
def test_own_replies_say_how_far_the_saved_ones_go(db, conn, refreshed, saved):
    """(call:3526): a refresh walks no own reply, so the account's age says
    nothing of them, fresh or stale; the newest saved one does."""
    if refreshed:
        _refresh_run(db, conn, **refreshed)
    if saved:
        for day in (3, 19):
            db.add(XImportedReply(
                user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=f"r{day}", text="mine",
                parent_post_id="p", posted_at=datetime(2026, 9, day, 12, tzinfo=timezone.utc),
            ))
        db.flush()
    block = freshness_block(db, conn, ("replies",), has_import_scope=True)
    hint = block["hint"]
    assert block["stale"] is (refreshed is None or "hours_ago" in refreshed)
    if saved:
        assert block["newest_saved_reply_at"] == "2026-09-19T12:00:00+00:00"
        assert hint.startswith("Newest saved reply: 2026-09-19 UTC. Replies the user wrote outside Postory since then")
    else:
        assert block["newest_saved_reply_at"] is None
        assert hint.startswith("Newest saved reply: none saved. Replies the user wrote outside Postory may be")
    assert "an empty or short answer does not mean there were none" in hint
    assert hint.endswith(NOT_REFRESHED_ACTION) and "last refreshed" not in hint
    assert "`" not in hint and age_lead(block) == ""
    # The old keys stay for old readers.
    if refreshed == {"minutes_ago": 5}:
        assert block["age_minutes"] == 5 and block["last_refreshed_at"]
    else:
        assert "last_refresh_at" in block["replies"]
    # Every other stream's block is as it was.
    assert "newest_saved_reply_at" not in freshness_block(db, conn, ("posts",), has_import_scope=True)


@pytest.mark.parametrize(
    ("scopes", "tail"),
    [
        (
            [SCOPE_READ, SCOPE_DATA, SCOPE_IMPORT],
            "A read refreshes data older than an hour; none ran for "
            "this one, so this is the archive as it was. Tell the user when the "
            "data was last refreshed.",
        ),
        (
            [SCOPE_READ, SCOPE_DATA],
            "This app was not given 'Refresh channel data'; the user can refresh "
            "the channel's data in Postory, on its Channel data tab. Tell the user when "
            "the data was last refreshed.",
        ),
    ],
    ids=["with-import-permission", "without"],
)
async def test_the_hint_points_where_this_app_can_actually_act(
    db, monkeypatch, fake_redis, scopes, tail
):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="owner")
    as_caller(monkeypatch, db, user, scopes=scopes)
    _post(db, conn, text="one")
    _refresh_run(db, conn, hours_ago=80)

    hint = (await list_posts())["freshness"]["hint"]
    assert hint == f"Posts were last refreshed 80 h ago. {tail}"


async def test_search_posts_carries_the_same_block(db, fake_redis, account):
    """An agent that only ever searches still learns the archive is old."""
    from app.mcp import tools_search

    _user, conn = account
    _post(db, conn, text="one")
    _refresh_run(db, conn, hours_ago=80)
    body = await tools_search.search_posts(query="one")
    assert [i["text"] for i in body["items"]] == ["one"]
    assert body["freshness"]["posts"]["age_hours"] == 80
    assert body["freshness"]["stale"] is True


# --------------------------------------------------------------------------- #
# The metrics gap a metric sort cannot rank
# --------------------------------------------------------------------------- #
async def test_a_metric_sort_says_how_much_of_the_archive_it_could_not_rank(
    db, fake_redis, account
):
    """A ranking of half an archive that does not say so is the silent gap."""
    _user, conn = account
    _post(db, conn, text="real", post_id="1700000000000000001", views=9)
    _post(db, conn, text="stub a", post_id="1700000000000000002", stub=True)
    _post(db, conn, text="stub b", post_id="1700000000000000003", stub=True)

    ranked = await list_posts(sort="views")
    assert ranked["unranked_without_metrics"] == 2
    assert ranked["note"] == (
        "2 posts in this account have no metrics at all and are ranked last, so "
        "this ordering covers only the posts that have them. A refresh fills the "
        "counts of posts from the last 90 days."
    )

    # `recent` ranks nothing, so there is nothing to warn about — and nothing
    # to pay a COUNT for. Absent key = default, as everywhere in this envelope.
    recent = await list_posts()
    assert "unranked_without_metrics" not in recent and "note" not in recent


def test_a_metric_sort_ranks_a_post_with_no_counts_yet_below_a_real_zero(db, conn):
    _post(db, conn, post_id="1700000000000000009", provisional=True)
    _post(db, conn, post_id="1700000000000000001", views=0)

    ranked = svc.list_posts(db, [conn.id], sort="views")["items"]
    assert [item["id"] for item in ranked] == ["1700000000000000001", "1700000000000000009"]


def test_replies_have_the_same_counter_as_posts(db, conn):
    """``get_archive_summary`` and ``list_replies`` share one definition."""
    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id="1700000000000000004", text="a stub reply", posted_at=_AT,
        parent_post_id="p1", parent_text="parent", permalink=None,
    ))
    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id="1700000000000000005", text="a real reply", posted_at=_AT,
        parent_post_id="p1", parent_text="parent",
        permalink="https://x.com/i/web/status/1700000000000000005",
    ))
    db.flush()

    assert svc.replies_without_metrics(db, conn.id) == 1


def test_a_sort_cursor_is_bound_to_its_sort():
    cursor = _next_cursor([{"id": "1"}, {"id": "2"}], "views", 20)
    assert _decode_cursor_for("views", cursor)["offset"] == 22

    recent = encode_cursor({"p": "2026-08-10T00:00:00+00:00", "i": "123"})
    assert _decode_cursor_for("recent", recent)["before_id"] == "123"

    for sort, bad in (
        ("views", recent),                                  # recent cursor, metric sort
        ("likes", cursor),                                  # another metric's cursor
        ("recent", cursor),                                 # metric cursor, recent sort
        ("views", encode_cursor({"s": "views", "o": True})),
        ("views", encode_cursor({"s": "views", "o": -1})),
        ("views", encode_cursor({"s": "views", "o": 10**30})),
        ("views", encode_cursor({"s": "views", "o": 2.5})),
    ):
        with pytest.raises(McpFailure) as raised:
            _decode_cursor_for(sort, bad)
        assert raised.value.code == "bad_cursor"
