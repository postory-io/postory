"""MCP service layer: X-only scoping, keyset paging, and the text searches.

The searches match words (``x_import_search``); the rows'
hand-built vectors are only what the listing tests seed, and nothing reads them.

The ownership cases bake in the x-import gotcha: rows' ``user_id`` is the
IMPORTING ADMIN, so scoping must go through ``social_connections.user_id``.

Paging is KEYSET since step 5 of the MCP plan: the archive grows underneath an
agent between two of its calls, and an offset would silently re-read or skip
rows. The cursor's two shapes (dated region / undated tail) are
``x_data.content.before_clause``'s, shared with the Data page.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.mcp.common import (
    clamp,
    decode_cursor,
    encode_cursor,
    parse_period,
)
from app.mcp.errors import McpFailure
from app.models.x_import import XImportedPost, XImportedReply
from app.services import x_import_mcp as svc
from tests.factories import make_threads_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

_AT = datetime(2026, 8, 10, tzinfo=timezone.utc)

#: Connect order is ``(created_at, id)`` and ``created_at`` defaults to
#: ``func.now()`` — the TRANSACTION timestamp, identical for every row a test
#: creates — so any test that asserts account order sets it explicitly.
_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _post(db, conn, admin, *, text="a post", posted_at=_AT,
          post_id=None, provisional=False):
    row = XImportedPost(
        user_id=admin.id,  # the importer, NOT the owner
        social_connection_id=conn.id,
        platform_post_id=post_id or uuid.uuid4().hex[:12],
        text=text,
        posted_at=posted_at,
        provisional=provisional,
    )
    db.add(row)
    db.flush()
    return row


def _reply(db, conn, admin, *, text="my reply", parent_id="p1", parent_text="parent",
           posted_at=_AT):
    row = XImportedReply(
        user_id=admin.id,
        social_connection_id=conn.id,
        platform_post_id=uuid.uuid4().hex[:12],
        text=text,
        posted_at=posted_at,
        parent_post_id=parent_id,
        parent_text=parent_text,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture()
def corpus(db):
    """Admin-imported corpus owned (via connections) by ``owner``, plus a
    second user with their own row."""
    admin = make_user(db, is_admin=True)
    owner = make_user(db)
    other = make_user(db)
    owner_conn = make_x_connection(
        db, owner, platform_user_id="1", platform_username="owner",
        created_at=_CONNECTED_AT,
    )
    other_conn = make_x_connection(
        db, other, platform_user_id="2", platform_username="other",
        created_at=_CONNECTED_AT,
    )
    return admin, owner, other, owner_conn, other_conn


def _second_account(db, owner):
    """A later X account of the same user (see ``_CONNECTED_AT``)."""
    return make_x_connection(
        db, owner, platform_user_id="3", platform_username="second",
        created_at=_CONNECTED_AT + timedelta(days=1),
    )


# --------------------------------------------------------------------------- #
# Scoping
# --------------------------------------------------------------------------- #
def test_owned_connection_ids(db, corpus):
    _, owner, other, owner_conn, other_conn = corpus
    assert svc.owned_connection_ids(db, owner.id) == [owner_conn.id]
    assert svc.owned_connection_ids(db, owner.id, owner_conn.id) == [owner_conn.id]
    with pytest.raises(ValueError):
        svc.owned_connection_ids(db, owner.id, other_conn.id)


def test_owned_connections_are_x_only_and_in_connect_order(db, corpus):
    """A Threads id used to be ACCEPTED and answer "empty".

    Every MCP surface is X-only, so a non-X connection must not be in the
    scope at all — and the order is ``(created_at, id)``, the one order every
    multi-account walk (and the plan cap) uses.
    """
    _, owner, _, owner_conn, _ = corpus
    threads = make_threads_connection(
        db, owner, platform_user_id="t1", created_at=_CONNECTED_AT
    )
    second = _second_account(db, owner)

    assert svc.owned_connection_ids(db, owner.id) == [owner_conn.id, second.id]
    with pytest.raises(ValueError):
        svc.owned_connection_ids(db, owner.id, threads.id)
    # platform=None is still every platform, for a caller that wants it.
    assert threads.id in svc.owned_connection_ids(db, owner.id, platform=None)


def test_admin_imported_rows_belong_to_connection_owner(db, corpus):
    admin, owner, _, owner_conn, _ = corpus
    _post(db, owner_conn, admin)
    owner_scope = svc.owned_connection_ids(db, owner.id)
    admin_scope = svc.owned_connection_ids(db, admin.id)
    assert svc.list_posts(db, owner_scope, include_total=True)["total"] == 1
    # The importer sees nothing: it owns no connection the rows hang off.
    assert svc.list_posts(db, admin_scope, include_total=True)["total"] == 0


def test_listing_is_isolated_between_users(db, corpus):
    admin, owner, other, owner_conn, other_conn = corpus
    _reply(db, owner_conn, admin, text="owner reply")
    _reply(db, other_conn, admin, text="other reply")
    replies = svc.list_replies(db, [owner_conn.id], include_total=True)
    assert replies["total"] == 1
    assert replies["items"][0]["text"] == "owner reply"
    assert replies["items"][0]["parent"]["text"] == "parent"


def test_empty_scope_short_circuits(db):
    assert svc.list_posts(db, []) == {"items": [], "has_more": False, "total": None}
    assert svc.search_posts(db, [], "pricing") == []


# --------------------------------------------------------------------------- #
# Period filter, q, include_total
# --------------------------------------------------------------------------- #
def test_period_filter(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    for day in (1, 5, 9):
        _post(db, owner_conn, admin, text=f"day {day}",
              posted_at=datetime(2026, 8, day, tzinfo=timezone.utc))
    got = svc.list_posts(
        db, [owner_conn.id],
        since=datetime(2026, 8, 4, tzinfo=timezone.utc),
        until=datetime(2026, 8, 6, tzinfo=timezone.utc),
        include_total=True,
    )
    assert got["total"] == 1 and got["items"][0]["text"] == "day 5"


def test_total_is_only_counted_when_asked_for(db, corpus):
    """The COUNT is a full scan of the archive; an agent almost never needs it."""
    admin, _, _, owner_conn, _ = corpus
    _post(db, owner_conn, admin)
    assert svc.list_posts(db, [owner_conn.id])["total"] is None
    assert svc.list_posts(db, [owner_conn.id], include_total=True)["total"] == 1


def test_q_filters_text_and_narrows_the_total(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    _post(db, owner_conn, admin, text="about Postgres indexes")
    _post(db, owner_conn, admin, text="about the weather")
    got = svc.list_posts(db, [owner_conn.id], q="postgres", include_total=True)
    assert got["total"] == 1
    assert got["items"][0]["text"] == "about Postgres indexes"
    # A LIKE wildcard typed by a user means the character, not "match anything".
    assert svc.list_posts(db, [owner_conn.id], q="%", include_total=True)["total"] == 0


# --------------------------------------------------------------------------- #
# Keyset paging
# --------------------------------------------------------------------------- #
def test_keyset_paging_walks_the_whole_archive_once(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    for day in (1, 2, 3, 4, 5):
        _post(db, owner_conn, admin, text=f"day {day}",
              posted_at=datetime(2026, 8, day, tzinfo=timezone.utc))

    seen, before_at, before_id = [], None, None
    for _ in range(5):
        page = svc.list_posts(
            db, [owner_conn.id], limit=2,
            before_posted_at=before_at, before_id=before_id,
        )
        seen.extend(item["text"] for item in page["items"])
        if not page["has_more"]:
            break
        last = page["items"][-1]
        before_at = datetime.fromisoformat(last["timestamp"])
        before_id = last["id"]

    assert seen == ["day 5", "day 4", "day 3", "day 2", "day 1"]


def test_an_insert_between_pages_does_not_shift_the_page(db, corpus):
    """The reason it is keyset. Under offset, a newer row pushes ``day 3`` into
    page two and the agent reads it twice."""
    admin, _, _, owner_conn, _ = corpus
    for day in (1, 2, 3, 4):
        _post(db, owner_conn, admin, text=f"day {day}",
              posted_at=datetime(2026, 8, day, tzinfo=timezone.utc))

    first = svc.list_posts(db, [owner_conn.id], limit=2)
    assert [i["text"] for i in first["items"]] == ["day 4", "day 3"]

    _post(db, owner_conn, admin, text="day 9",
          posted_at=datetime(2026, 8, 9, tzinfo=timezone.utc))

    last = first["items"][-1]
    second = svc.list_posts(
        db, [owner_conn.id], limit=2,
        before_posted_at=datetime.fromisoformat(last["timestamp"]),
        before_id=last["id"],
    )
    assert [i["text"] for i in second["items"]] == ["day 2", "day 1"]


def test_the_undated_tail_is_reachable(db, corpus):
    """A media-only row has no ``posted_at``; it sorts last and its cursor
    carries no date. Without the second cursor shape the caller sent no
    predicate at all and got page 1 forever."""
    admin, _, _, owner_conn, _ = corpus
    _post(db, owner_conn, admin, text="dated")
    _post(db, owner_conn, admin, text="undated a", posted_at=None, post_id="200")
    _post(db, owner_conn, admin, text="undated b", posted_at=None, post_id="100")

    page = svc.list_posts(db, [owner_conn.id], limit=2)
    assert [i["text"] for i in page["items"]] == ["dated", "undated a"]
    assert page["has_more"]

    tail = svc.list_posts(
        db, [owner_conn.id], limit=2, before_posted_at=None, before_id="200"
    )
    assert [i["text"] for i in tail["items"]] == ["undated b"]
    assert tail["has_more"] is False


# --------------------------------------------------------------------------- #
# Item shape
# --------------------------------------------------------------------------- #
def test_handle_is_stamped_only_when_the_scope_spans_accounts(db, corpus):
    admin, owner, _, owner_conn, _ = corpus
    second = _second_account(db, owner)
    _post(db, owner_conn, admin, text="from owner")
    _post(db, second, admin, text="from second",
          posted_at=datetime(2026, 8, 11, tzinfo=timezone.utc))

    handles = {owner_conn.id: "owner", second.id: "second"}
    both = svc.list_posts(db, [owner_conn.id, second.id], handles=handles)
    assert [(i["text"], i["handle"]) for i in both["items"]] == [
        ("from second", "second"),
        ("from owner", "owner"),
    ]
    one = svc.list_posts(db, [owner_conn.id], handles=None)
    assert "handle" not in one["items"][0]


def test_trim_drops_noise_and_flags_provisional_only_when_true(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    _post(db, owner_conn, admin, text="normal")
    item = svc.list_posts(db, [owner_conn.id])["items"][0]
    assert "is_reply" not in item
    assert "media_urls" not in item and "video_urls" not in item
    assert "provisional" not in item

    _post(db, owner_conn, admin, text="just published", provisional=True,
          posted_at=datetime(2026, 8, 12, tzinfo=timezone.utc))
    fresh = svc.list_posts(db, [owner_conn.id])["items"][0]
    assert fresh["provisional"] is True
    # Its stored zeros are no counts: no metric key, no metrics_as_of.
    assert fresh["metrics_available"] is False
    assert "metrics_as_of" not in fresh
    assert not {"views", "likes", "replies", "reposts", "quotes"} & fresh.keys()


def test_reply_items_drop_the_parent_avatar(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    _reply(db, owner_conn, admin)
    parent = svc.list_replies(db, [owner_conn.id])["items"][0]["parent"]
    assert "author_avatar_url" not in parent


# --------------------------------------------------------------------------- #
# Text searches (by words, no vectors)
# --------------------------------------------------------------------------- #
def test_search_posts_ranks_by_words_matched_and_stays_in_scope(db, corpus):
    admin, _, _, owner_conn, other_conn = corpus
    _post(db, owner_conn, admin, text="pricing page copy")
    _post(db, owner_conn, admin, text="new pricing", posted_at=_AT + timedelta(days=1))
    _post(db, owner_conn, admin, text="unrelated")
    _post(db, other_conn, admin, text="foreign pricing page")

    got = svc.search_posts(db, [owner_conn.id], "pricing page")
    assert [(r["text"], r["matched_words"]) for r in got] == [
        ("pricing page copy", 2), ("new pricing", 1),
    ]


def test_search_replies_finds_rows_without_vectors(db, corpus):
    admin, _, _, owner_conn, _ = corpus
    _reply(db, owner_conn, admin, text="thanks for the launch note")
    _reply(db, owner_conn, admin, text="nothing here")
    got = svc.search_replies(db, [owner_conn.id], "launch")
    assert [r["text"] for r in got] == ["thanks for the launch note"]
    assert got[0]["parent"]["text"] == "parent"


def test_search_replies_by_parent_groups_and_dedupes(db, corpus):
    admin, _, _, owner_conn, other_conn = corpus
    # Two replies to the same parent, one to another parent with fewer words.
    _reply(db, owner_conn, admin, text="first answer", parent_id="pA",
           parent_text="remote work rules")
    _reply(db, owner_conn, admin, text="second answer", parent_id="pA",
           parent_text="remote work rules")
    _reply(db, owner_conn, admin, text="other answer", parent_id="pB",
           parent_text="remote teams")
    _reply(db, other_conn, admin, text="foreign", parent_id="pA",
           parent_text="remote work rules")

    got = svc.search_replies_by_parent(db, [owner_conn.id], "remote work", limit_parents=2)
    assert [(g["parent"]["id"], g["matched_words"]) for g in got] == [("pA", 2), ("pB", 1)]
    assert sorted(r["text"] for r in got[0]["replies"]) == ["first answer", "second answer"]
    assert [r["text"] for r in got[1]["replies"]] == ["other answer"]
    # A many-replied parent occupies one slot, not the whole window.
    assert len(got) == 2


# --------------------------------------------------------------------------- #
# Param helpers (no DB)
# --------------------------------------------------------------------------- #
def test_parse_period_rules():
    since, until = parse_period(None, "2026-08-01", "2026-08-31T23:59:59+00:00")
    assert since.year == 2026 and until.day == 31
    # A naive value is UTC — an agent rarely sends an offset, and a naive
    # datetime compared against a tz-aware column raises in Postgres.
    assert since.tzinfo is not None and since.utcoffset().total_seconds() == 0
    assert parse_period(7, None, None)[0] is not None
    # The same `{code, message}` body as every other refusal, not a bare string.
    for args in ((7, "2026-08-01", None), (None, "yesterday-ish", None), (0, None, None)):
        with pytest.raises(McpFailure) as raised:
            parse_period(*args)
        assert raised.value.code == "invalid_argument"


def test_clamp():
    assert clamp(500, 100, 20) == 100
    assert clamp(5, 100, 20) == 5
    assert clamp(0, 100, 20) == 20


def test_cursors_round_trip_and_garbage_is_refused():
    token = encode_cursor({"p": "2026-08-10T00:00:00+00:00", "i": "123"})
    assert "=" not in token  # url-safe, unpadded
    assert decode_cursor(token) == {"p": "2026-08-10T00:00:00+00:00", "i": "123"}
    assert decode_cursor(None) == {} and decode_cursor("") == {}
    for bad in ("not-base64!!", encode_cursor([1, 2])):
        with pytest.raises(McpFailure) as raised:
            decode_cursor(bad)
        assert raised.value.code == "bad_cursor"
