"""`/api/sessions` — create, list, read, delete. The session lifecycle itself.

The rest of the router is split across sibling files at
the 500-line ceiling: task polling / cancel / select-post / the auth sweep in
``test_sessions_routes_tasks.py``, messaging in
``test_sessions_routes_messaging.py``, post mutation in
``test_sessions_routes_posts.py``, and the real two-writer concurrency proof in
``test_sessions_routes_concurrency.py``. All five share the ADK double in
``tests/factories/adk_sessions.py``.

The whole domain stores its data in one JSONB ``state`` column reached only
through a service this database cannot host, so "did the route write the right
thing" is always an assertion against the fake's *stored* row, never against the
copy the route handed back.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import edition
from tests.factories import make_post, make_post_media, make_publish_task
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    adk_text_event,
    fake_adk,
    make_session_post,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.integration

def _create(client, headers, **body):
    payload = {"message": "hello there"}
    payload.update(body)
    return client.post("/api/sessions", json=payload, headers=headers)


# --------------------------------------------------------------------------- #
# POST /api/sessions
# --------------------------------------------------------------------------- #
def test_create_session_seeds_the_state_the_agent_reads(client, fake_adk, user, as_user):
    """Every ADK template variable is injected at creation; the graph reads
    `_user_id` / `_timezone` / `models` straight out of state, so a missing key
    is a run-time template failure rather than a 4xx anyone would notice."""
    resp = _create(
        client,
        as_user,
        message="Write me a post about otters and rivers and things",
        model={"slug": "grok", "name": "Grok"},
        char_limit=280,
        languages=[{"slug": "en", "name": "English"}],
        timezone="Europe/Kyiv",
    )
    assert resp.status_code == 201
    sid = resp.json()["id"]

    state = fake_adk.raw_state(user.id, sid)
    assert state["_session_id"] == sid
    assert state["_user_id"] == str(user.id)
    assert state["_timezone"] == "Europe/Kyiv"
    # No `picked` in the request: the system's choice. Not a Claude row, so it
    # does not follow the keys' availability (test_graph_model_config).
    assert state["models"] == {"slug": "grok", "name": "Grok", "picked": False}
    assert state["char_limit"] == 280
    assert state["language"] == [{"slug": "en", "name": "English"}]
    # Cut at the last word boundary inside 40 characters, and marked as cut.
    assert state["session_name"] == "Write me a post about otters and rivers…"
    assert state["last_message"] == "Write me a post about otters and rivers and things"
    assert isinstance(state["last_activity"], float)
    assert state["archived_posts"] == []


# "agent": a chat from the Studio input.
@pytest.mark.parametrize("source", ["link", "agent"])
def test_create_session_exposes_studio_source_in_list_and_detail(
    client, fake_adk, user, as_user, source
):
    created = _create(client, as_user, studio_source=source)
    assert created.status_code == 201
    session_id = created.json()["id"]
    assert fake_adk.raw_state(user.id, session_id)["studio_source"] == source

    listed = client.get("/api/sessions", headers=as_user)
    assert listed.status_code == 200
    assert listed.json()["sessions"][0]["studio_source"] == source

    detail = client.get(f"/api/sessions/{session_id}", headers=as_user)
    assert detail.status_code == 200
    assert detail.json()["studio_source"] == source


def test_create_session_rejects_a_mode_flagged_admin_only(client, db, fake_adk, user, as_user):
    """`modes.admin_only` is the generic gate. A non-admin must not be able to open
    such a session — and must not leave a half-built one behind."""
    from app.models.reference import Mode

    db.add(Mode(slug="admin-thing", name="Admin thing", order=900, admin_only=True))
    db.commit()

    resp = _create(client, as_user, mode={"slug": "admin-thing", "name": "Admin thing"})
    assert resp.status_code == 403
    assert fake_adk.session_ids(user.id) == []


def test_create_session_stores_the_mode_name_from_the_row_not_the_body(
    client, fake_adk, user, as_user
):
    """Both halves of the mode block used to be taken from the request while only the
    slug was authorized, and the graph resolved a domain by either — so a crafted NAME
    reached a domain its slug was not allowed into. The name now comes from the row."""
    resp = _create(client, as_user, mode={"slug": "auto", "name": "Something Else"})
    assert resp.status_code == 201
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["mode"]["slug"] == "auto"
    assert state["mode"]["name"] != "Something Else"


def test_create_session_defaults_to_the_posts_surface(client, fake_adk, user, as_user):
    resp = _create(client, as_user)
    assert resp.status_code == 201
    assert fake_adk.raw_state(user.id, resp.json()["id"])["surface"] == "posts"


def test_a_model_the_user_picked_is_stored_as_picked_and_read_back(client, fake_adk, user, as_user):
    """Only a picker choice (`picked: true`) is the user's model;
    the session detail returns it so the in-chat composer keeps sending it."""
    resp = _create(
        client, as_user, message="Write me a post about otters",
        model={"slug": "sonnet", "name": "Sonnet", "picked": True},
    )
    assert resp.status_code == 201
    sid = resp.json()["id"]
    assert fake_adk.raw_state(user.id, sid)["models"] == {"slug": "sonnet", "name": "Sonnet", "picked": True}
    detail = client.get(f"/api/sessions/{sid}", headers=as_user)
    assert detail.status_code == 200
    assert detail.json()["model"]["picked"] is True


def test_the_retired_assistant_surface_is_refused(client, fake_adk, user, as_user):
    """The Account Assistant moved to another product: `surface` accepts only `posts`,
    so an old client asking for an assistant chat is refused before any session exists."""
    resp = _create(client, as_user, surface="assistant", mode={"slug": "auto", "name": "Auto"})
    assert resp.status_code == 422
    assert fake_adk.session_ids(user.id) == []


def test_the_retired_assistant_mode_falls_back_to_auto_on_the_posts_surface(
    client, db, fake_adk, user, as_user
):
    """An older client may still send the `assistant` mode. Its row
    resolves, but no graph domain serves it any more, so the chat opens as a post
    chat with no mode pinned (default auto) rather than one nothing can answer."""
    from app.models.reference import Mode

    if db.query(Mode).filter(Mode.slug == "assistant").first() is None:
        db.add(Mode(slug="assistant", name="Assistant", order=901, admin_only=False))
        db.commit()

    resp = _create(
        client, as_user, surface="posts", mode={"slug": "assistant", "name": "Assistant"}
    )
    assert resp.status_code == 201
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["surface"] == "posts"
    assert state["mode"] is None


def test_create_session_ignores_a_connection_owned_by_another_user(
    client, db, fake_adk, user, as_user, second_user
):
    """A guessed connection id must never bind another tenant's account (and its
    resolved bio) into a session the attacker can then read back."""
    from tests.factories import make_x_connection

    foreign = make_x_connection(db, second_user)
    resp = _create(client, as_user, social_connection_id=str(foreign.id))

    assert resp.status_code == 201
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert "social_connection_id" not in state
    assert "_social_connection_data" not in state


def test_create_session_resolves_voice_data_for_an_owned_connection(
    client, db, fake_adk, user, as_user
):
    """`voice_profile` is the style the writer follows; it is
    empty until THIS connection has `VOICE_MIN_POSTS` archive posts — another
    connection's posts never count."""
    from tests.factories import make_x_connection
    from tests.factories.x_archive import make_x_imported_post

    conn = make_x_connection(db, user, voice_matching_enabled=True, bio="I write about rivers")
    conn.voice_profile_override = "Tone: calm, river metaphors."
    conn.voice_profile_auto = False
    other = make_x_connection(db, user)
    for i in range(10):
        make_x_imported_post(db, user, conn, text=f"sample post {i}")
    for i in range(10):
        make_x_imported_post(db, user, other, text=f"not mine {i}")
    db.flush()

    resp = _create(client, as_user, social_connection_id=str(conn.id))
    assert resp.status_code == 201

    data = fake_adk.raw_state(user.id, resp.json()["id"])["_social_connection_data"]
    assert data["voice_profile"] == "Tone: calm, river metaphors."
    assert "post_embeddings_count" not in data
    assert data["bio"] == "I write about rivers"  # resolved through get_resolved_bio


def test_create_session_applies_the_voice_matching_plan_gate(client, db, fake_adk, user, as_user):
    """`_social_connection_data["voice_matching_enabled"]` is the ONLY place the graph
    checks the entitlement (`graph/pipeline/dispatch.py`, `tools/voice_tools.py`), and
    create writes the raw column.

    Voice matching is available on every plan now, so a free account with the
    column on gets it — what it costs is credits, like any other AI action. The
    gate itself stays wired up because it is how the flag would be re-gated in
    subscription-only mode, and because the *plumbing* (create honouring the
    resolved value rather than the raw column) is what this pins."""
    from tests.factories import make_x_connection

    conn = make_x_connection(db, user, voice_matching_enabled=True)
    resp = _create(client, as_user, social_connection_id=str(conn.id))

    data = fake_adk.raw_state(user.id, resp.json()["id"])["_social_connection_data"]
    assert data["voice_matching_enabled"] is True


def test_create_session_gets_the_composers_accounts_format_and_languages(
    client, db, fake_adk, user, as_user
):
    """The composer's whole setup rides on the create."""
    from tests.factories import make_connection

    # A bought slot: on Free's one slot the second account is suspended.
    grant_channels(db, user)
    li = make_connection(db, user, platform="linkedin")
    x = make_connection(db, user)
    db.flush()

    resp = _create(
        client,
        as_user,
        social_connection_ids=[str(li.id), str(x.id)],
        post_type={"slug": "thread", "name": "Thread"},
        char_limit=500,
        languages=[{"slug": "en", "name": "English"}, {"slug": "uk", "name": "Ukrainian"}],
    )
    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["social_connection_ids"] == [str(li.id), str(x.id)]
    assert state["post_type"]["slug"] == "thread"
    assert state["char_limit"] == 500
    assert [l["slug"] for l in state["language"]] == ["en", "uk"]


def test_create_session_from_a_source_post_clones_it_into_a_shadow(
    client, db, fake_adk, user, as_user, r2, fake_redis
):
    """"Customize with AI" must copy, never adopt: the session edits a shadow
    row so the user's real draft is untouched, and its media comes along."""
    from app.models.post import Post
    from app.models.post_media import PostMedia

    source = make_post(db, user, content="original draft")
    for i in range(2):
        media = make_post_media(db, source, position=i)
        r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"x")
    db.flush()

    resp = _create(client, as_user, source_post_id=str(source.id))
    assert resp.status_code == 201
    sid = resp.json()["id"]

    shadows = db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").all()
    assert len(shadows) == 1
    shadow = shadows[0]
    assert shadow.content == "original draft"
    assert db.query(PostMedia).filter(PostMedia.post_id == shadow.id).count() == 2

    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"][0]["db_post_id"] == str(shadow.id)
    # A repurpose is a draft project whatever the client sent: pure generation, never
    # the consultant path that an untagged (legacy) session gets.
    assert state["studio_source"] == "draft"
    assert state["selected_post_id"] == state["posts"][0]["id"]
    # The source is untouched — its own media rows are still there.
    assert db.query(PostMedia).filter(PostMedia.post_id == source.id).count() == 2


def test_create_session_from_a_draft_keeps_its_accounts_versions_and_settings(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Walk: a three-account draft opened into a chat kept only its main account. The board post
    carries the draft's main account, target marks, own versions and settings, as the ``open`` op's does
    (``studio_post_ops.board_accounts``), and the card's accounts are the draft's (accounts_set)."""
    from app.agents.tools.post_limits import card_account_ids
    from tests.factories import make_x_connection
    from tests.factories.connections import make_connection, make_threads_connection

    x = make_x_connection(db, user)
    th = make_threads_connection(db, user)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    pcs = {str(th.id): {"target": True, "parts_override": ["threads own text"], "topic_tag": "AI"},
           str(yt.id): {"target": True, "title": "A title"}}
    source = make_post(db, user, content="a draft for three", social_connection_id=x.id,
                       per_connection_settings=pcs)
    db.flush()

    resp = _create(client, as_user, source_post_id=str(source.id), social_connection_ids=[str(x.id)])
    assert resp.status_code == 201

    state = fake_adk.raw_state(user.id, resp.json()["id"])
    board = state["posts"][0]
    assert board["social_connection_id"] == str(x.id)
    assert board["per_connection_settings"] == pcs and board["accounts_set"] is True
    assert "saved_draft_id" not in board  # still a copy: the session edits its shadow, never the draft
    ids = card_account_ids(state, board)  # the main first; the targets in jsonb key order (by their uuids)
    assert ids[0] == str(x.id) and sorted(ids[1:]) == sorted([str(th.id), str(yt.id)])


def test_create_session_from_a_thread_keeps_part_order_and_per_part_media(
    client, db, fake_adk, user, as_user, r2, fake_redis
):
    """A thread shadow must reproduce the part order and re-home each part's
    media onto the matching segment — this is what the publisher later reads."""
    from app.models.post import Post
    from app.models.post_media import PostMedia
    from tests.factories import make_thread_post

    source = make_thread_post(db, user, parts=["one", "two", "three"])
    segments = sorted(source.segments, key=lambda s: s.position)
    keys = []
    for seg in segments:
        media = make_post_media(db, source, segment_id=seg.id)
        keys.append(media.r2_key)
    for key in keys:
        r2.put_object(Bucket="postory-media", Key=key, Body=b"x")
    db.flush()

    resp = _create(client, as_user, source_post_id=str(source.id))
    assert resp.status_code == 201

    shadow = (
        db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").one()
    )
    db.refresh(shadow)
    assert shadow.content == "one"
    assert [s.content for s in sorted(shadow.segments, key=lambda s: s.position)] == ["two", "three"]

    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["posts"][0]["parts"] == ["one", "two", "three"]
    assert state["posts"][0]["is_thread"] is True

    shadow_segments = {s.id for s in shadow.segments}
    copied = db.query(PostMedia).filter(PostMedia.post_id == shadow.id).all()
    assert len(copied) == 2
    assert {m.segment_id for m in copied} == shadow_segments


def test_create_session_ignores_a_source_post_owned_by_another_user(
    client, db, fake_adk, user, as_user, second_user
):
    """Cloning a foreign post would copy its content (and media) into the
    attacker's session under a shadow row they own outright."""
    from app.models.post import Post

    foreign = make_post(db, second_user, content="their private draft")

    resp = _create(client, as_user, source_post_id=str(foreign.id))
    assert resp.status_code == 201
    assert (
        db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count()
        == 0
    )
    assert "posts" not in fake_adk.raw_state(user.id, resp.json()["id"])


def test_create_session_with_a_blank_message_stores_no_name(client, fake_adk, user, as_user):
    """A whitespace-only first message must not create an empty sidebar entry
    (the list route only falls back to "No name" when the key is absent)."""
    resp = _create(client, as_user, message="   ")
    assert resp.status_code == 201
    assert "session_name" not in fake_adk.raw_state(user.id, resp.json()["id"])


# --------------------------------------------------------------------------- #
# GET /api/sessions
# --------------------------------------------------------------------------- #
def test_list_sessions_paginates_with_a_cursor(client, fake_adk, user, as_user):
    """The sidebar is cursor-paginated; a wrong `next_cursor` either repeats
    or skips a chat, both of which look like data loss to the user."""
    base = datetime.now(timezone.utc)
    ids = [
        fake_adk.seed(
            user.id,
            state={"session_name": f"chat {i}"},
            update_time=base - timedelta(minutes=i),
        )
        for i in range(25)
    ]

    first = client.get("/api/sessions", headers=as_user).json()
    assert len(first["sessions"]) == 20
    assert first["has_more"] is True
    assert first["next_cursor"] == ids[19]

    second = client.get(
        "/api/sessions", params={"cursor": first["next_cursor"]}, headers=as_user
    ).json()
    assert [s["id"] for s in second["sessions"]] == ids[20:]
    assert second["has_more"] is False
    assert second["next_cursor"] is None

    # `limit` must reach the cursor query. Its default equals the route's, so
    # dropping the kwarg is invisible unless a non-default page size is asked for.
    paged = client.get("/api/sessions", params={"limit": 3}, headers=as_user).json()
    assert [s["id"] for s in paged["sessions"]] == ids[:3]
    assert fake_adk.list_calls[-1]["limit"] == 3


def test_list_sessions_is_scoped_to_the_caller(client, fake_adk, user, as_user, second_user):
    """The sidebar query takes a user id; the route must supply the token's,
    never anything from the request."""
    mine = [fake_adk.seed(user.id, state={"session_name": "mine"}) for _ in range(3)]
    for _ in range(2):
        fake_adk.seed(second_user.id, state={"session_name": "theirs"})

    body = client.get("/api/sessions", headers=as_user).json()
    assert sorted(s["id"] for s in body["sessions"]) == sorted(mine)
    assert fake_adk.list_calls[-1]["user_id"] == str(user.id)


def test_list_sessions_falls_back_to_no_name(client, fake_adk, user, as_user):
    """Sessions created before the first message have no `session_name`; the
    sidebar renders the literal, it must not render null."""
    fake_adk.seed(user.id, state={})
    body = client.get("/api/sessions", headers=as_user).json()
    assert body["sessions"][0]["name"] == "No name"


# --------------------------------------------------------------------------- #
# GET /api/sessions/{id}
# --------------------------------------------------------------------------- #
def test_get_session_returns_messages_posts_and_kb_pill(
    client, fake_adk, user, as_user, fake_redis
):
    """The whole chat transcript is derived at read time. The KB "Sources"
    pill must bind to the answer that used it, not to the newest message."""
    post = make_session_post(post="drafted")
    kb_ts = 1_700_000_000.0
    sid = fake_adk.seed(
        user.id,
        state={
            "posts": [post],
            "selected_post_id": post["id"],
            "_kb_sources": [{"source_id": "kb-1", "title": "Doc"}],
            "_kb_sources_ts": kb_ts,
        },
        events=[
            adk_text_event("user", "question one", timestamp=kb_ts - 20),
            adk_text_event("consultant", "answer one", timestamp=kb_ts - 10),
            adk_text_event("user", "question two", timestamp=kb_ts - 1),
            adk_text_event("consultant", "answer two", timestamp=kb_ts + 5),
        ],
    )

    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert body["is_owner"] is True
    assert [m["type"] for m in body["messages"]] == ["user", "agent", "user", "agent"]
    assert body["messages"][1]["kb_sources"] is None
    assert [s["source_id"] for s in body["messages"][3]["kb_sources"]] == ["kb-1"]
    assert [p["id"] for p in body["posts"]] == [post["id"]]
    assert body["selected_post_id"] == post["id"]


def test_get_session_404s_for_another_users_session(client, fake_adk, as_user, second_user):
    """Session ids are handed to the FE, so a leaked one must still be useless
    to anyone but the owner (the whole transcript hangs off this lookup)."""
    sid = fake_adk.seed(second_user.id, state={"session_name": "theirs"})
    assert client.get(f"/api/sessions/{sid}", headers=as_user).status_code == 404


@pytest.mark.skipif(edition.CLOUD, reason="no one reads another user's chat in the open edition alone")
def test_a_servers_owner_reads_no_other_users_session(client, fake_adk, admin, as_admin, second_user):
    """On a server of one's own its owner reads only their own chats."""
    sid = fake_adk.seed(second_user.id, state={"session_name": "theirs"})
    assert client.get(f"/api/sessions/{sid}", headers=as_admin).status_code == 404


def test_get_session_404s_for_an_unknown_id(client, fake_adk, as_user):
    """An unknown id must 404, not 500 — the FE reload loop retries on 5xx."""
    assert client.get(f"/api/sessions/{uuid.uuid4()}", headers=as_user).status_code == 404


# --------------------------------------------------------------------------- #
# DELETE /api/sessions/{id}
# --------------------------------------------------------------------------- #
def test_delete_session_removes_its_shadow_posts_and_media(
    client, db, fake_adk, user, as_user, r2, fake_redis
):
    """Shadow posts are invisible in the UI; if the session that owned them
    goes away without them, they are unreachable rows and orphaned R2 objects. The
    same call must drop the derived-message cache entry: `_messages_cache` is a
    module global capped at 500 and evicted FIFO, so an entry never removed here
    permanently costs a live chat its slot."""
    from app.api.routes import sessions as routes
    from app.models.post import Post
    from app.models.post_media import PostMedia

    shadow_a = make_post(db, user, status="session_shadow")
    shadow_b = make_post(db, user, status="session_shadow")
    for shadow in (shadow_a, shadow_b):
        media = make_post_media(db, shadow)
        r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"x")
    db.flush()

    sid = fake_adk.seed(
        user.id,
        state={
            "posts": [make_session_post(db_post_id=str(shadow_a.id))],
            "archived_posts": [make_session_post(db_post_id=str(shadow_b.id))],
        },
    )
    routes._messages_cache[sid] = (0, [], None)

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert sid not in routes._messages_cache
    assert fake_adk.raw(user.id, sid) is None
    assert db.query(Post).filter(Post.id.in_([shadow_a.id, shadow_b.id])).count() == 0
    assert db.query(PostMedia).filter(
        PostMedia.post_id.in_([shadow_a.id, shadow_b.id])
    ).count() == 0


def test_delete_session_refuses_live_run_without_purging_shadow_media(
    client, db, fake_adk, user, as_user, r2, fake_redis,
):
    from app.models.post import Post
    from app.models.post_media import PostMedia
    from app.services.task_redis import get_redis, get_session_task, try_acquire_user_task
    from tests.support.turns import set_turn_state

    shadow = make_post(db, user, status="session_shadow")
    media = make_post_media(db, shadow)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    db.flush()
    sid = fake_adk.seed(user.id, state={"posts": [make_session_post(db_post_id=str(shadow.id))]})
    assert try_acquire_user_task(str(user.id), sid, "task-running")
    set_turn_state(get_redis(), "task-running", "running", worker="w1")

    refused = client.delete(f"/api/sessions/{sid}", headers=as_user)

    assert refused.status_code == 409
    assert fake_adk.raw(user.id, sid) is not None
    assert fake_adk.delete_calls == []
    assert db.query(Post).filter(Post.id == shadow.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"kept"
    assert get_session_task(sid) == "task-running"

    set_turn_state(get_redis(), "task-running", "failed")
    deleted = client.delete(f"/api/sessions/{sid}", headers=as_user)
    assert deleted.status_code == 204
    assert fake_adk.raw(user.id, sid) is None


@pytest.mark.parametrize("task_status", ["pending", "publishing"])
def test_delete_session_refuses_active_direct_publish_before_any_purge(
    client, db, fake_adk, user, as_user, r2, fake_redis, task_status,
):
    from app.models.post import Post
    from app.models.post_media import PostMedia

    other = make_post(db, user, status="session_shadow")
    publishing = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=publishing, status=task_status)
    media = make_post_media(db, other)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"kept")
    db.commit()
    sid = fake_adk.seed(user.id, state={
        "posts": [make_session_post(db_post_id=str(other.id))],
        "archived_posts": [make_session_post(db_post_id=str(publishing.id))],
    })

    response = client.delete(f"/api/sessions/{sid}", headers=as_user)

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "A post in this project is still being published. Delete the project once that finishes."
    )
    assert fake_adk.raw(user.id, sid) is not None
    assert fake_adk.delete_calls == []
    assert db.query(Post).filter(Post.id.in_([other.id, publishing.id])).count() == 2
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"kept"


def test_delete_session_keeps_failed_partly_published_shadow(
    client, db, fake_adk, user, as_user, r2, fake_redis,
):
    from app.models.post import Post
    from app.models.post_media import PostMedia

    post = make_post(db, user, status="session_shadow")
    make_publish_task(db, user, post=post, status="failed", published_part_count=1)
    media = make_post_media(db, post)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"partially-live")
    db.commit()
    sid = fake_adk.seed(user.id, state={
        "posts": [make_session_post(db_post_id=str(post.id))],
    })

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 204
    assert fake_adk.raw(user.id, sid) is None
    assert db.query(Post).filter(Post.id == post.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.get_object(Bucket="postory-media", Key=media.r2_key)["Body"].read() == b"partially-live"


def test_delete_session_404s_and_leaves_another_users_shadows_alone(
    client, db, fake_adk, as_user, second_user
):
    """Deletion fans out to DB rows, so an unscoped delete would destroy the
    victim's publishable content, not just their chat."""
    from app.models.post import Post

    shadow = make_post(db, second_user, status="session_shadow")
    db.flush()
    sid = fake_adk.seed(
        second_user.id, state={"posts": [make_session_post(db_post_id=str(shadow.id))]}
    )

    assert client.delete(f"/api/sessions/{sid}", headers=as_user).status_code == 404
    assert fake_adk.raw(second_user.id, sid) is not None
    assert db.query(Post).filter(Post.id == shadow.id).count() == 1
    assert fake_adk.delete_calls == []
