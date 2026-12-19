"""`DELETE /api/accounts/{id}` — disconnecting a social connection.

Disconnect is destructive and touches four blast radii: the connection row, the
analytics event (platform must be read *before* the delete), the ADK session
state that references the connection, and — the subtle part — the billing and
audit rows that must SURVIVE a disconnect. A Free user must not be able to reset
their per-cycle publish counter or reclaim spent store credit by disconnecting
and reconnecting (audit Bug 1).

Boundary: real router, real DB session, real cascade constraints. Analytics is
spied at the route seam; no outbound HTTP is involved.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from tests.factories import (
    auth_headers,
    make_paid_user,
    make_post,
    make_publish_task,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.usefixtures("no_paused_channels")  # several unpaid channels


@pytest.fixture(autouse=True)
def _sessions_table(db):
    """Create the ADK `sessions` table for the test transaction.

    The ADK chat tables are created by google-adk at runtime, NOT by Alembic, so
    they are absent from the migrated test template (see §0.1). `disconnect_connection`
    unconditionally runs `_cleanup_session_state` against `sessions`, so without the
    table every disconnect 500s. This DDL is the exact minimal shape the scrub SQL
    touches (from migration 20260407's downgrade); it rolls back with the test.
    """
    db.execute(
        text(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
            "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )
    db.flush()


@pytest.fixture()
def _spy_analytics(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(
        "app.api.routes.connectors.analytics_capture",
        lambda **kw: events.append(kw),
    )
    return events


def _insert_session(db, user, session_id: str, state: dict) -> None:
    """Insert one ADK `sessions` row (app_name='postory') so the scrub SQL has a target."""
    db.execute(
        text(
            "INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
            "VALUES ('postory', :uid, :sid, :state, now(), now())"
        ),
        {"uid": str(user.id), "sid": session_id, "state": json.dumps(state)},
    )
    db.flush()


def _session_state(db, user, session_id: str) -> dict:
    return db.execute(
        text("SELECT state FROM sessions WHERE app_name='postory' AND user_id=:uid AND id=:sid"),
        {"uid": str(user.id), "sid": session_id},
    ).scalar_one()


# ─── happy path + tenancy ────────────────────────────────────────────────────


def test_disconnect_happy_path(client, db, _spy_analytics):
    """Own connection → 204, row gone, disconnected event carries the platform."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)

    resp = client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user))
    assert resp.status_code == 204
    assert db.query(SocialConnection).filter(SocialConnection.id == conn.id).first() is None

    disconnected = [e for e in _spy_analytics if e["event"] == "social_account_disconnected"]
    assert len(disconnected) == 1
    assert disconnected[0]["properties"]["platform"] == "threads"


def test_disconnect_cross_tenant_is_404(client, db):
    """A cannot delete B's connection — 404, and B's row is still there."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    b_conn = make_x_connection(db, b)

    resp = client.delete(f"/api/accounts/{b_conn.id}", headers=auth_headers(a))
    assert resp.status_code == 404
    assert db.query(SocialConnection).filter(SocialConnection.id == b_conn.id).first() is not None


def test_disconnect_unknown_id_is_404_without_event(client, db, _spy_analytics):
    """An unknown id → 404 and NO analytics (platform is None → event skipped)."""
    import uuid

    user = make_paid_user(db, plan="pro")
    resp = client.delete(f"/api/accounts/{uuid.uuid4()}", headers=auth_headers(user))
    assert resp.status_code == 404
    assert _spy_analytics == []


# ─── session-state scrub ─────────────────────────────────────────────────────


def test_disconnect_scrubs_session_binding_only_for_owner(client, db):
    """A's session binding is nulled; B's session referencing the same id is untouched."""
    a = make_paid_user(db, plan="pro")
    b = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, a)
    cid = str(conn.id)
    bound = {
        "social_connection_id": cid,
        "social_connection_platform": "x",
        "social_connection_username": "handle",
        "social_connection_avatar_url": "http://x/a.png",
        "keep_me": "yes",
    }
    _insert_session(db, a, "sa", dict(bound))
    _insert_session(db, b, "sb", dict(bound))  # B points at A's id — must stay put

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(a)).status_code == 204

    a_state = _session_state(db, a, "sa")
    assert a_state["social_connection_id"] is None
    assert a_state["social_connection_platform"] is None
    assert a_state["social_connection_username"] is None
    assert a_state["social_connection_avatar_url"] is None
    assert a_state["keep_me"] == "yes"  # unrelated keys survive
    # B's session is scoped out by user_id — byte-identical.
    assert _session_state(db, b, "sb") == bound


def test_disconnect_scrubs_bound_post_elements_only(client, db):
    """Only the element bound to the disconnected id loses its binding; siblings survive."""
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user)
    other = make_x_connection(db, user)
    cid, oid = str(conn.id), str(other.id)
    state = {
        "social_connection_id": oid,  # session-level binding points elsewhere
        "posts": [
            {"id": "p1", "social_connection_id": cid, "keep": "a"},
            {"id": "p2", "social_connection_id": oid, "keep": "b"},
        ],
        "archived_posts": [
            {"id": "a1", "social_connection_id": cid},
            {"id": "a2", "social_connection_id": oid},
        ],
        "sibling": "stays",
    }
    _insert_session(db, user, "s1", state)

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user)).status_code == 204

    out = _session_state(db, user, "s1")
    assert out["posts"][0]["social_connection_id"] is None  # bound element scrubbed, on no account
    assert out["posts"][0]["accounts_cleared"] is True
    assert out["posts"][0]["keep"] == "a"
    assert out["posts"][1]["social_connection_id"] == oid  # sibling untouched
    assert out["archived_posts"][0]["social_connection_id"] is None
    assert out["archived_posts"][0]["accounts_cleared"] is True
    assert out["archived_posts"][1]["social_connection_id"] == oid
    assert out["sibling"] == "stays"


def test_disconnect_no_matching_session_is_noop(client, db):
    """Sessions bound to a different connection are left alone, no error."""
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user)
    other = make_x_connection(db, user)
    state = {"social_connection_id": str(other.id), "posts": [], "sibling": "x"}
    _insert_session(db, user, "s1", dict(state))

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user)).status_code == 204
    assert _session_state(db, user, "s1") == state


@pytest.mark.parametrize("column", ["jsonb", "json"])
@pytest.mark.parametrize("which", ["second", "main"])
@pytest.mark.parametrize("platform", ["x", "youtube"])
def test_disconnect_takes_the_account_out_of_the_chats_default(client, db, monkeypatch, column, which, platform):
    """Gone from the chat's accounts and contexts too; the next account is the main one, with its own
    keys; the posts' target marks stay, another user's chat and a chat of other accounts are untouched."""
    from tests.factories import make_connection

    monkeypatch.setattr("app.celery_app.celery_app.send_task", lambda *a, **k: None)
    db.execute(text(f"ALTER TABLE sessions ALTER COLUMN state TYPE {column} USING state::{column}"))
    db.execute(text("CREATE TABLE IF NOT EXISTS events (id varchar(128), app_name varchar(128), user_id varchar(128), "
                    "session_id varchar(128), invocation_id varchar(256), timestamp timestamp, event_data jsonb)"))
    user, stranger = make_paid_user(db, plan="pro"), make_paid_user(db, plan="pro")
    gone = make_connection(db, user, platform=platform, platform_user_id=f"p-{platform}", platform_username="gone_one")
    kept = make_threads_connection(db, user)
    gid, kid = str(gone.id), str(kept.id)
    ids = [gid, kid] if which == "main" else [kid, gid]
    post = {"id": "p1", "social_connection_id": kid, "per_connection_settings": {gid: {"target": True}}}
    state = {
        "social_connection_id": ids[0], "social_connection_platform": platform, "social_connection_username": "u",
        "social_connection_avatar_url": None, "social_connection_ids": ids,
        "_account_contexts": {ids[1]: {"platform": "any"}}, "posts": [post], "archived_posts": [], "keep_me": "yes",
    }
    other = {"social_connection_id": kid, "social_connection_ids": [kid], "_account_contexts": {}, "posts": []}
    bare = {"social_connection_id": None, "posts": []}
    _insert_session(db, user, "s1", state)
    _insert_session(db, user, "s2", other)
    _insert_session(db, user, "s3", bare)
    _insert_session(db, stranger, "s4", state)

    assert client.delete(f"/api/accounts/{gid}", headers=auth_headers(user)).status_code == 204

    out = _session_state(db, user, "s1")
    assert out["social_connection_ids"] == [kid]
    assert out["_account_contexts"] == {}
    assert out["social_connection_id"] == kid
    if which == "main":
        assert (out["social_connection_platform"], out["social_connection_username"]) == (
            "threads", kept.platform_username)
        assert out["_social_connection_data"]["media_item_limit"] and "platform" not in out["_social_connection_data"]
    assert out["posts"] == [post] and out["keep_me"] == "yes"
    assert _session_state(db, user, "s2") == other and _session_state(db, user, "s3") == bare
    assert _session_state(db, stranger, "s4") == state


@pytest.mark.parametrize("column", ["jsonb", "json"])
@pytest.mark.parametrize("key", ["posts", "archived_posts"])
@pytest.mark.parametrize("platform", ["x", "youtube"])
def test_disconnect_of_a_posts_own_main_account_never_moves_it_to_the_chats(
        client, db, monkeypatch, column, key, platform):
    """Its first other ticked account whose row exists becomes its main one, the set otherwise
    the same; with none it is cleared; a post on none of its own, or on another main, is left as it is."""
    import uuid

    from app.agents.tools.post_limits import card_account_ids, main_account_id
    from app.services.studio_drafts import card_connection_id
    from tests.factories import make_connection

    monkeypatch.setattr("app.celery_app.celery_app.send_task", lambda *a, **k: None)
    db.execute(text("CREATE TABLE IF NOT EXISTS events (id varchar(128), app_name varchar(128), user_id varchar(128), "
                    "session_id varchar(128), invocation_id varchar(256), timestamp timestamp, event_data jsonb)"))
    db.execute(text(f"ALTER TABLE sessions ALTER COLUMN state TYPE {column} USING state::{column}"))
    user, stranger = make_paid_user(db, plan="pro"), make_paid_user(db, plan="pro")
    gone = make_connection(db, user, platform=platform, platform_user_id="gone-1", platform_username="gone_one")
    chat, a, b = (make_x_connection(db, user, platform_user_id=f"o{i}") for i in range(3))
    theirs = str(make_x_connection(db, stranger).id)
    gid, chat_id = str(gone.id), str(chat.id)
    first, second = sorted([str(a.id), str(b.id)])
    dead = "00000000-0000-4000-8000-000000000001"  # sorts before every live one
    main = {"social_connection_id": gid, "topic_tag": "gone's", "is_ghost": True}
    several = {"id": "several", **main, "per_connection_settings": {
        dead: {"target": True}, second: {"target": True, "topic_tag": "second's"},
        first: {"target": True, "content_override": "own text", "topic_tag": "first's"},
        gid: {"content_override": "gone's text"}, chat_id: {"content_override": "parked"}}}
    only = {"id": "only", **main}
    dead_marks = {"id": "dead_marks", **main, "accounts_set": True, "per_connection_settings": {
        dead: {"target": True}, theirs: {"target": True}, gid: {"target": True, "content_override": "kept"}}}
    unticked = {"id": "unticked", **main, "per_connection_settings": {first: {"content_override": "parked"}}}
    marked = {"id": "marked", "social_connection_id": chat_id, "per_connection_settings": {gid: {"target": True}}}
    none_of_its_own = {"id": "none", "content_platform": "threads"}
    cleared = {"id": "cleared", "social_connection_id": None, "accounts_cleared": True}
    other_key = "archived_posts" if key == "posts" else "posts"
    board = [several, only, dead_marks, unticked, marked, none_of_its_own, cleared, {"id": str(uuid.uuid4())}]
    state = {"social_connection_id": chat_id, "social_connection_platform": "x", "social_connection_ids": [chat_id],
             "_account_contexts": {}, "_connected_accounts": [], key: board, other_key: [marked], "keep_me": "yes"}
    _insert_session(db, user, "s1", state)
    _insert_session(db, stranger, "s2", state)
    db.commit()

    assert client.delete(f"/api/accounts/{gid}", headers=auth_headers(user)).status_code == 204

    out = _session_state(db, user, "s1")
    posts = {p["id"]: p for p in out[key]}
    assert [card_account_ids(out, posts[i]) for i in ("only", "dead_marks", "unticked")] == [[], [], []]
    assert [card_connection_id(out, posts[i]) for i in ("only", "dead_marks", "unticked")] == [None] * 3
    for i in ("only", "dead_marks", "unticked"):
        assert (posts[i]["social_connection_id"], posts[i]["accounts_cleared"], posts[i]["accounts_set"]) == (
            None, True, True)
    assert posts["dead_marks"]["per_connection_settings"] == {gid: {"content_override": "kept"}}
    assert posts["unticked"]["per_connection_settings"] == {first: {"content_override": "parked"}}
    got = posts["several"]
    assert main_account_id(out, got) == str(card_connection_id(out, got)) == first
    assert set(card_account_ids(out, got)) == {first, second, dead}
    assert got["accounts_set"] is True and "accounts_cleared" not in got
    assert got["per_connection_settings"] == {
        dead: {"target": True}, second: {"target": True, "topic_tag": "second's"},
        first: {"content_override": "own text", "topic_tag": "first's"},
        gid: {"content_override": "gone's text"}, chat_id: {"content_override": "parked"}}
    # The settings a card keeps on the post itself are its new main's, never the gone one's.
    assert (got["topic_tag"], got["is_ghost"], got["share_with_followers"]) == ("first's", False, True)
    assert out[key][4:] == board[4:] and [p["id"] for p in out[key]] == [p["id"] for p in board]
    assert out[other_key] == [marked] and out["social_connection_id"] == chat_id and out["keep_me"] == "yes"
    assert _session_state(db, stranger, "s2") == state


@pytest.mark.parametrize("column", ["jsonb", "json"])
@pytest.mark.parametrize("key", ["posts", "archived_posts"])
@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("platform", ["x", "youtube"])
def test_a_post_that_read_the_disconnected_main_is_on_no_account_never_on_the_next_main(
        client, db, monkeypatch, column, key, pinned, platform):
    """The chat's next live account leads "Write for", and no post moves onto it."""
    from app.agents.tools.post_limits import card_account_ids
    from app.services.sessions.account_set import legacy_chat_accounts
    from app.services.studio_drafts import card_connection_id
    from tests.factories import make_connection
    from tests.factories.connections import make_linkedin_connection

    monkeypatch.setattr("app.celery_app.celery_app.send_task", lambda *a, **k: None)
    db.execute(text("CREATE TABLE IF NOT EXISTS events (id varchar(128), app_name varchar(128), user_id varchar(128), "
                    "session_id varchar(128), invocation_id varchar(256), timestamp timestamp, event_data jsonb)"))
    db.execute(text(f"ALTER TABLE sessions ALTER COLUMN state TYPE {column} USING state::{column}"))
    user = make_paid_user(db, plan="pro")
    gone = make_connection(db, user, platform=platform, platform_user_id="gone-1", platform_username="gone_one")
    nxt, third = make_threads_connection(db, user), make_x_connection(db, user, platform_user_id="third")
    li = make_linkedin_connection(db, user)
    gid, nid, tid, lid = (str(c.id) for c in (gone, nxt, third, li))
    dead = "00000000-0000-4000-8000-000000000001"
    board = [
        {"id": "bare"}, {"id": "chosen", "accounts_set": True},
        {"id": "text", "per_connection_settings": {nid: {"content_override": "parked"}}},
        {"id": "ticked", "per_connection_settings": {nid: {"target": True}, dead: {"target": True}}},
        {"id": "dead", "per_connection_settings": {dead: {"target": True}}},
        {"id": "own", "social_connection_id": tid}, {"id": "owned", "social_connection_id": gid},
        {"id": "cleared", "social_connection_id": None, "accounts_cleared": True},
        {"id": "written", "content_platform": "linkedin"},
        "junk",
    ]
    state = {
        "social_connection_id": gid, "social_connection_platform": platform, "social_connection_username": "gone_one",
        "social_connection_avatar_url": "http://x/a.png", "_social_connection_data": {"bio": "gone's"},
        "social_connection_ids": [gid, dead, nid, tid],
        "_account_contexts": {i: {"platform": "any", "bio": "old"} for i in (dead, nid, tid)},
        "_connected_accounts": [{"id": lid, "platform": "linkedin", "username": "Li"}],
        "posts": [], "archived_posts": [], key: board, **({"_account_set_v": 1} if pinned else {}), "keep_me": "yes",
    }
    app_chat = {**state, "studio_origin": "mcp"}
    _insert_session(db, user, "s1", state)
    _insert_session(db, user, "s2", app_chat)
    _insert_session(db, user, "s3", {**state, "social_connection_ids": [gid, dead]})
    db.commit()

    assert client.delete(f"/api/accounts/{gid}", headers=auth_headers(user)).status_code == 204

    out = _session_state(db, user, "s1")
    posts = {p["id"]: p for p in out[key] if p != "junk"}
    read = {i: card_account_ids(out, p) for i, p in posts.items()}
    none = ("bare", "chosen", "text", "dead", "owned", "cleared")
    assert {i: read[i] for i in none} == {i: [] for i in none}
    assert all(card_connection_id(out, posts[i]) is None and posts[i]["accounts_cleared"] for i in none)
    assert posts["text"]["per_connection_settings"] == {nid: {"content_override": "parked"}}
    assert read["own"] == [tid] and posts["own"] == board[5]
    assert read["ticked"][0] == nid and set(read["ticked"]) == {nid, dead}  # its own mark, as it was
    # Written for LinkedIn: in a chat never pinned it reads that account, else it read the chat's main.
    assert read["written"] == ([] if pinned else [lid])
    assert [legacy_chat_accounts(out, p) for p in posts.values()] == [[]] * len(posts)
    assert out["social_connection_ids"] == [nid, tid] and out["social_connection_id"] == nid
    assert (out["social_connection_platform"], out["social_connection_username"]) == ("threads", nxt.platform_username)
    assert out["social_connection_avatar_url"] == nxt.platform_avatar_url
    assert out["_social_connection_data"]["bio"] != "gone's" and "media_item_limit" in out["_social_connection_data"]
    assert list(out["_account_contexts"]) == [tid] and out["_account_contexts"][tid]["platform"] == "x"
    assert out["_account_set_v"] == 1 and out["keep_me"] == "yes" and "junk" in out[key]
    # An AI app's chat, and one with nothing live left: the main is cleared and nothing else is made main.
    for sid, ids in (("s2", [dead, nid, tid]), ("s3", [dead])):
        other = _session_state(db, user, sid)
        assert other["social_connection_id"] is None and other["social_connection_ids"] == ids
        assert [p for p in other[key] if p != "junk" and p["id"] != "owned"] == [
            p for p in board if p != "junk" and p["id"] != "owned"]


def test_the_session_answers_the_next_account_after_its_main_is_disconnected(client, db):
    """qa's finding: GET /api/sessions/{id} answered social_connection_ids [] (accounts.chat_account_ids)."""
    from app.services.sessions.accounts import chat_account_ids

    user = make_paid_user(db, plan="pro")
    gone, b, c = make_x_connection(db, user, platform_user_id="a"), make_threads_connection(db, user), \
        make_x_connection(db, user, platform_user_id="c")
    ids = [str(x.id) for x in (gone, b, c)]
    _insert_session(db, user, "s1", {"social_connection_id": ids[0], "social_connection_ids": ids, "posts": []})
    db.commit()

    assert client.delete(f"/api/accounts/{ids[0]}", headers=auth_headers(user)).status_code == 204
    assert chat_account_ids(_session_state(db, user, "s1")) == ids[1:]
    assert client.delete(f"/api/accounts/{ids[1]}", headers=auth_headers(user)).status_code == 204
    assert chat_account_ids(_session_state(db, user, "s1")) == ids[2:]
    assert client.delete(f"/api/accounts/{ids[2]}", headers=auth_headers(user)).status_code == 204
    out = _session_state(db, user, "s1")
    assert (chat_account_ids(out), out["social_connection_id"], out["social_connection_ids"]) == ([], None, [])


def test_disconnect_with_an_odd_chat_state_still_goes_through(client, db):
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user)
    odd = [{"posts": None, "archived_posts": None}, {"posts": ["junk", None], "archived_posts": {"a": 1}}]
    mains = [{"social_connection_id": str(conn.id), "social_connection_ids": ids, "posts": posts}
             for ids in ("odd", 5, [None, 7], [str(make_threads_connection(db, user).id)])
             for posts in (None, {"a": 1}, ["junk", None])]
    for i, state in enumerate(mains):
        _insert_session(db, user, f"m{i}", state)
    for i, state in enumerate(odd):
        _insert_session(db, user, f"s{i}", state)

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user)).status_code == 204
    assert [_session_state(db, user, f"s{i}") for i in range(2)] == odd


def test_a_saved_cards_draft_puts_it_on_the_same_account_after_the_disconnect(client, db):
    """The saved draft loses its main too (the row's FK): the card's next read of it keeps the account the
    disconnect gave it, and a chat opened on that draft never reads its own main one."""
    from app.agents.tools.post_limits import card_account_ids, main_account_id
    from app.models.post import Post
    from app.services.sessions.draft_pull import draft_card, pull_drafts
    from app.services.studio_post_ops import board_accounts

    user = make_paid_user(db, plan="pro")
    gone, chat, a, b = (make_x_connection(db, user, platform_user_id=f"o{i}") for i in range(4))
    gid, first, second = str(gone.id), *sorted([str(a.id), str(b.id)])
    marks = {first: {"target": True}, second: {"target": True}}
    draft = make_post(db, user, content="hi", status="draft", social_connection_id=gone.id,
                      per_connection_settings=marks)
    alone = make_post(db, user, content="hi", status="draft", social_connection_id=gone.id)
    rev = "2026-11-30T10:00:00+00:00"
    card = {"post": "hi", "parts": ["hi"], "social_connection_id": gid, "updated_at": rev, "saved_revision": rev}
    state = {"social_connection_id": str(chat.id), "social_connection_platform": "x", "posts": [
        {"id": "p1", **card, "saved_draft_id": str(draft.id), "per_connection_settings": marks},
        {"id": "p2", **card, "saved_draft_id": str(alone.id)}]}
    _insert_session(db, user, "s1", state)
    db.commit()

    assert client.delete(f"/api/accounts/{gid}", headers=auth_headers(user)).status_code == 204

    db.expire_all()
    out = _session_state(db, user, "s1")
    rows = {str(p.id): p for p in db.query(Post).filter(Post.user_id == user.id)}
    drafts = {p["id"]: draft_card(rows[p["saved_draft_id"]]) for p in out["posts"]}
    posts, history, pulled = pull_drafts(out, drafts)
    assert (pulled, history) == ([], [])
    assert [card_account_ids(out, p) for p in posts] == [[first, second], []]
    # A card a running turn wrote back on the gone account takes its draft's accounts too.
    posts, _history, _pulled = pull_drafts({**out, "posts": state["posts"]}, drafts)
    assert [card_account_ids(out, p) for p in posts] == [[first, second], []]
    opened = [board_accounts(rows[p["saved_draft_id"]]) for p in out["posts"]]
    assert [main_account_id(out, p) for p in opened] == [first, ""]
    assert card_account_ids(out, opened[0]) == [first, second]


# ─── billing / audit survival (Bug 1) ────────────────────────────────────────


def test_disconnect_removes_pending_scheduled_posts(client, db):
    """Pending schedules on the dead connection get a defined outcome (removed), never orphaned."""
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    sp_ids = [
        make_scheduled_post(db, user, post, conn, status="pending").id,
        make_scheduled_post(db, user, post, conn, status="pending").id,
    ]

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user)).status_code == 204
    db.expire_all()
    still_pending = (
        db.query(ScheduledPost)
        .filter(ScheduledPost.id.in_(sp_ids), ScheduledPost.status == "pending")
        .count()
    )
    assert still_pending == 0


# ─── provider-side revocation (/ L12) ──────────────────────────────


def test_disconnect_revokes_the_token_at_the_provider(client, db, mock_http, monkeypatch):
    """Deleting the row only stops *us* using the token — the grant stays live at
    X until it is revoked, so a pre-disconnect DB dump plus the encryption key
    still posts as the user weeks later. The refresh token is the one that
    matters: it mints new access tokens indefinitely."""
    monkeypatch.setattr("app.config.settings.x_client_id", "cid")
    monkeypatch.setattr("app.config.settings.x_client_secret", "sec")
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user, access_token="AT", refresh_token="RT")
    route = mock_http.post("https://api.x.com/2/oauth2/revoke").respond(json={})
    from app.tasks.connector_revoke import revoke_connection_task

    queued = []  # the retried Celery task carries it: run here as the worker would
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: queued.append(args))

    assert client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user)).status_code == 204
    [[sealed]] = queued
    revoke_connection_task.apply(args=[sealed])

    from urllib.parse import parse_qs

    tokens = {parse_qs(c.request.content.decode())["token"][0] for c in route.calls}
    assert tokens == {"RT", "AT"}


def test_disconnect_still_succeeds_when_the_provider_rejects_the_revoke(
    client, db, mock_http, monkeypatch
):
    """The user asked to disconnect; a provider outage must not turn that into a
    500 with the row still present. Revocation is strictly best-effort."""
    monkeypatch.setattr("app.config.settings.x_client_id", "cid")
    monkeypatch.setattr("app.config.settings.x_client_secret", "sec")
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user, access_token="AT", refresh_token="RT")
    mock_http.post("https://api.x.com/2/oauth2/revoke").respond(500, json={"error": "x"})

    resp = client.delete(f"/api/accounts/{conn.id}", headers=auth_headers(user))

    assert resp.status_code == 204
    assert db.query(SocialConnection).filter(SocialConnection.id == conn.id).first() is None


def test_account_deletion_revokes_every_connection(db, mock_http, monkeypatch):
    """Same promise on account deletion — and it has to cover ALL of the user's
    connections, not just the first one."""
    monkeypatch.setattr("app.config.settings.x_client_id", "cid")
    monkeypatch.setattr("app.config.settings.x_client_secret", "sec")
    from app.services.user_deletion import purge_user_data

    user = make_paid_user(db, plan="pro")
    make_x_connection(db, user, access_token="AT1", refresh_token="RT1")
    make_x_connection(db, user, access_token="AT2", refresh_token="RT2")
    route = mock_http.post("https://api.x.com/2/oauth2/revoke").respond(json={})
    from app.tasks.connector_revoke import revoke_connection_task

    queued: list = []
    monkeypatch.setattr(revoke_connection_task, "apply_async", lambda args: queued.append(args))

    purge_user_data(db, user)

    # Queued after the commit, sealed; nothing goes out inside the deletion.
    assert len(queued) == 2 and route.call_count == 0 and "RT1" not in str(queued)
    for args in queued:
        revoke_connection_task.apply(args=args)

    from urllib.parse import parse_qs

    tokens = {parse_qs(c.request.content.decode())["token"][0] for c in route.calls}
    assert tokens == {"RT1", "AT1", "RT2", "AT2"}
