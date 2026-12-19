"""What a post generation's run writes, path by path: one receipt a committed change
of a draft, in that change's transaction; a replay makes no second draft; a post that is no draft any more
is refused unchanged; the app's provenance on every save. Outside a run nothing changes. No model."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.mcp_oauth import McpOAuthGrant
from app.models.post import Post
from app.models.post_generation import PostGenerationPost
from app.services import generation_scope, studio_actions
from app.services.coded_http_error import POST_NOT_IN_GENERATION, POST_STATUS_CHANGED
from app.services.studio_drafts import save_session_post, update_session_draft
from app.services.studio_placement import place
from tests.factories import make_credit_purchase, make_post, make_user, make_x_connection
from tests.factories.posts import make_post_media
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import act, board_post, made_by, make_generation, receipts_of, running
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _redis(fake_redis):  # noqa: F811
    return fake_redis


@pytest.fixture()
def user(db):
    funded = make_user(db)
    make_credit_purchase(db, funded, credits=200)
    db.commit()
    return funded


@pytest.fixture()
def conn(db, user):
    return make_x_connection(db, user, platform_user_id="1", platform_username="me")


@pytest.fixture()
def grant(db, user):
    row = McpOAuthGrant(user_id=user.id, client_id="app", scopes=["postory:drafts"], token_version=0)
    db.add(row)
    db.commit()
    return row.id


@pytest.fixture()
def state(conn, grant):
    return {"social_connection_id": str(conn.id), "posts": [], "studio_origin": "mcp",
            "_mcp_provenance": {"created_via": "api", "grant_id": str(grant)}}


def _drafts(db, user):
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()


def _kinds(db, row):
    return [r.kind for r in receipts_of(db, row)]


# ── A create ─────────────────────────────────────────────────────────────────


def _place(db, user, state, post):
    place(db, user, state, [post], {"kind": "drafts"})


def _card_save(db, user, state, post):
    studio_actions.save_draft(db, user, state, post)


def _tool_save(db, user, state, post):
    from app.agents.tools.post_core_manage import _save_draft_blocking

    _save_draft_blocking({**state, "posts": [post]}, user.id, post["id"], post, [])


CREATES = pytest.mark.parametrize("save", [_place, _card_save, _tool_save])


@CREATES
def test_a_create_is_receipted_once_with_the_apps_provenance(db, user, conn, state, grant, save):
    row, post = make_generation(db, user), board_post(1, conn)
    with running(user, row):
        save(db, user, state, post)
        save(db, user, state, post)  # replayed after a death before the board knew it
    (draft,) = _drafts(db, user)
    (receipt,) = receipts_of(db, row)
    assert (receipt.kind, receipt.post_id) == ("created", draft.id)
    assert (draft.created_via, draft.mcp_grant_id) == ("api", grant)


@CREATES
def test_a_create_outside_a_run_has_no_receipt(db, user, conn, save):
    save(db, user, {"social_connection_id": str(conn.id), "posts": []}, board_post(1, conn))
    (draft,) = _drafts(db, user)
    assert draft.created_via == "chat" and db.query(PostGenerationPost).count() == 0


def test_the_receipt_and_its_draft_commit_together(db, user, conn, state, monkeypatch):
    """A save whose receipt cannot be written saves no draft either."""
    from app.services import post_generation_receipts

    monkeypatch.setattr(post_generation_receipts, "_write", lambda *a: (_ for _ in ()).throw(RuntimeError("no row")))
    row = make_generation(db, user)
    with running(user, row), pytest.raises(RuntimeError):
        save_session_post(db, user, state, board_post(1, conn))
    db.rollback()
    assert _drafts(db, user) == []


def test_a_placement_that_failed_its_check_keeps_neither(db, user, conn, state):
    row = make_generation(db, user)
    with running(user, row):
        _results, saved = place(db, user, state, [board_post(1, conn)], {"kind": "drafts"}, verify=lambda *a: False)
    assert saved == {} and receipts_of(db, row) == [] and _drafts(db, user) == []


async def test_a_receipt_keeps_what_the_turn_had_done_by_then(db, user, conn, state):
    row, turn = make_generation(db, user), {}
    with running(user, row):
        await act(turn, {"post:1": {"part": "posts"}})
        _place(db, user, state, board_post(1, conn))
        await act(turn, {"photo:1": {"part": "photos"}})
        _place(db, user, state, board_post(2, conn))
    first, second = receipts_of(db, row)
    assert list(first.acts["charges"]) == ["post:1"] and set(second.acts["charges"]) == {"post:1", "photo:1"}


def test_a_session_shadow_is_no_saved_post(db, user, conn):
    from app.services import post_generation_receipts as receipts

    row = make_generation(db, user)
    shadow = make_post(db, user, status="session_shadow")
    with running(user, row):
        assert receipts.begin(db, shadow.id) is None
        receipts.created(db, shadow)
    assert receipts_of(db, row) == []


# ── A change of an existing post ─────────────────────────────────────────────


def _edit(db, user, post, store):  # noqa: F811
    update_session_draft(db, user, {}, {"id": "b", "post": "Edited", "parts": None,
                                        "social_connection_id": str(post.social_connection_id)}, post)


def _attach(db, user, post, store):  # noqa: F811
    from app.services.media_library_attach import attach_from_library

    attach_from_library(db, user, post.id, make_asset(db, user, store).id)


def _remove(db, user, post, store):  # noqa: F811
    from app.services.media import delete_media

    delete_media(db, user.id, post.media[0].id)


def _remove_in_chat(db, user, post, store):  # noqa: F811
    from app.services.chat_attachments.attach import remove_media

    remove_media(db, user, post.id, [post.media[0].id])


def _alt(db, user, post, store):  # noqa: F811
    from app.services.media_library import set_alt_text

    set_alt_text(db, post.media[0], "A cup")


def _order(db, user, post, store):  # noqa: F811
    from app.services.media import reorder_media

    reorder_media(db, user.id, post.id, [m.id for m in reversed(post.media)])


def _format(db, user, post, store):  # noqa: F811
    from app.services.sessions.format_write import capture, write_formatted

    before = {"id": str(uuid.uuid4()), "post": post.content, "parts": None, "saved_draft_id": str(post.id),
              "social_connection_id": str(post.social_connection_id)}
    read = capture(db, user, before)
    result = write_formatted(db, user, {"posts": [before]}, before, {**before, "post": "Formatted"}, read)
    if not result.ok or read.draft_id is None:  # no saved draft read (an archived one): the board alone
        raise HTTPException(409, result.code)


CHANGES = pytest.mark.parametrize("change", [_edit, _attach, _remove, _remove_in_chat, _alt, _order, _format])


@pytest.fixture()
def draft(db, user, conn, store):  # noqa: F811
    post = make_post(db, user, content="Written", social_connection_id=conn.id)
    for n in range(2):
        key = f"{user.id}/{post.id}/{n}.png"
        make_post_media(db, post, position=n, r2_key=key)
    db.commit()
    db.refresh(post)
    return post


def _run_of(db, user, draft):
    """A run that made ``draft``."""
    row = make_generation(db, user)
    made_by(db, row, draft)
    return row


@CHANGES
def test_a_change_of_a_draft_is_receipted(db, user, draft, store, change):  # noqa: F811
    row = _run_of(db, user, draft)
    with running(user, row):
        change(db, user, draft, store)
        db.commit()
    assert set(_kinds(db, row)[1:]) == {"updated"}
    assert {r.post_id for r in receipts_of(db, row)} == {draft.id}


@CHANGES
@pytest.mark.parametrize("status", ["scheduled", "archived"])
def test_a_post_no_longer_a_draft_is_refused_and_unchanged(db, user, draft, store, change, status):  # noqa: F811
    row = _run_of(db, user, draft)
    db.query(Post).filter(Post.id == draft.id).update({"status": status})
    db.commit()
    db.refresh(draft)
    before = (draft.content, [(m.id, m.position, m.alt_text) for m in draft.media])
    with running(user, row), pytest.raises(Exception):  # noqa: B017 — each surface words it its own way
        change(db, user, draft, store)
    db.rollback()
    db.expire_all()
    assert (draft.content, [(m.id, m.position, m.alt_text) for m in draft.media]) == before
    assert _kinds(db, row) == ["created"]


@CHANGES
def test_an_ordinary_web_change_keeps_its_rule(db, user, draft, store, change):  # noqa: F811
    """The user's own edit of a scheduled post in the chat is not a generation's."""
    assert generation_scope.current() is None
    if change is not _format:  # a format of a scheduled card has its own capture rule
        db.query(Post).filter(Post.id == draft.id).update({"status": "scheduled"})
        db.commit()
        db.refresh(draft)
    change(db, user, draft, store)
    db.commit()
    assert db.query(PostGenerationPost).count() == 0


def test_the_refusal_is_coded_with_the_posts_status(db, user, draft, store):  # noqa: F811
    row = _run_of(db, user, draft)
    db.query(Post).filter(Post.id == draft.id).update({"status": "scheduled"})
    db.commit()
    with running(user, row), pytest.raises(HTTPException) as exc:
        _edit(db, user, draft, store)
    assert (exc.value.status_code, exc.value.code) == (409, POST_STATUS_CHANGED)


def test_a_chat_edit_of_it_is_refused_with_its_words_never_as_publishing(db, user, draft, conn):
    from app.agents.graph.pipeline.edit_drafts import _write

    row = _run_of(db, user, draft)
    db.query(Post).filter(Post.id == draft.id).update({"status": "scheduled"})
    db.commit()
    post = {"id": "b", "post": "Edited", "parts": None, "saved_draft_id": str(draft.id),
            "social_connection_id": str(conn.id)}
    with running(user, row):
        outcomes = _write(str(user.id), {"posts": [post]}, [post])
    assert outcomes["b"][0] == "refused" and "no longer a draft" in outcomes["b"][1]


def test_a_write_that_changed_nothing_has_no_receipt(db, user, draft):
    from app.services.media import reorder_media

    row = _run_of(db, user, draft)
    with running(user, row):
        reorder_media(db, user.id, draft.id, [m.id for m in draft.media])
    assert _kinds(db, row) == ["created"]


def test_a_rolled_back_change_has_no_receipt(db, user, draft):
    row = _run_of(db, user, draft)
    with running(user, row):
        update_session_draft(db, user, {}, {"id": "b", "post": "Edited", "parts": None,
                                            "social_connection_id": str(draft.social_connection_id)}, draft,
                             commit=False)
        db.rollback()
    assert _kinds(db, row) == ["created"]


def _parent_of(db, user, draft):
    from app.models.post_generation import SUCCEEDED

    parent = _run_of(db, user, draft)
    parent.status = SUCCEEDED
    db.commit()
    return make_generation(db, user, payload={"request": "shorter"}, parent_id=parent.id)


@CHANGES
def test_a_reply_to_changes_its_chains_draft(db, user, draft, store, change):  # noqa: F811
    row = _parent_of(db, user, draft)
    with running(user, row):
        change(db, user, draft, store)
        db.commit()
    assert set(_kinds(db, row)) == {"updated"}


@CHANGES
def test_a_draft_the_run_did_not_make_is_refused_and_unchanged(db, user, draft, store, change):  # noqa: F811
    """The user's own, and another generation's, draft."""
    other = _run_of(db, user, draft)
    other.status = "succeeded"
    db.commit()
    row = make_generation(db, user, payload={"request": "another"}, session_id="s2")
    before = (draft.content, [(m.id, m.position, m.alt_text) for m in draft.media])
    with running(user, row), pytest.raises(Exception) as exc:  # noqa: B017 — each surface words it its own way
        change(db, user, draft, store)
    assert getattr(exc.value, "code", None) == POST_NOT_IN_GENERATION or change is _format
    db.rollback()
    db.expire_all()
    assert (draft.content, [(m.id, m.position, m.alt_text) for m in draft.media]) == before
    assert receipts_of(db, row) == []


def test_a_run_changes_a_draft_it_made_before(db, user, conn, state):
    """In the run and its own transaction order: create, then a change of it."""
    row = make_generation(db, user)
    with running(user, row):
        _place(db, user, state, board_post(1, conn))
        (made,) = _drafts(db, user)
        _edit(db, user, made, None)
    assert _kinds(db, row) == ["created", "updated"]


# ── The flush of the cards behind their drafts (edit_drafts) ─────────────────


def _behind(draft, n, text, conn) -> dict:
    return board_post(n, conn, text, saved_draft_id=str(draft.id), saved_revision="2026-12-01T07:00:00+00:00")


async def test_the_flush_writes_the_chains_drafts_alone(db, user, draft, conn):
    """A reply_to chat's other card, edited by the user's own web turn, is not the run's to save."""
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts

    theirs = make_post(db, user, content="Theirs", social_connection_id=conn.id)
    db.commit()
    row = _parent_of(db, user, draft)
    mine, other = _behind(draft, 1, "Edited", conn), _behind(theirs, 2, "Unsaved edit", conn)
    board = {"_user_id": str(user.id), "social_connection_id": str(conn.id), "posts": [mine, other]}
    with running(user, row):
        assert await write_saved_drafts(board) == []
    db.expire_all()
    assert (db.get(Post, draft.id).content, db.get(Post, theirs.id).content) == ("Edited 1", "Theirs")
    assert {r.post_id for r in receipts_of(db, row)} == {draft.id}
    assert board["posts"][0]["saved_revision"] == mine["updated_at"]
    assert board["posts"][1] == other  # still behind: the user's own turn writes it
    assert generation_scope.current() is None and await write_saved_drafts(board) == []
    db.expire_all()
    assert db.get(Post, theirs.id).content == "Unsaved edit 2"


async def test_a_chain_draft_no_longer_one_is_said(db, user, draft, conn):
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts

    row = _run_of(db, user, draft)
    db.query(Post).filter(Post.id == draft.id).update({"status": "scheduled"})
    db.commit()
    board = {"_user_id": str(user.id), "social_connection_id": str(conn.id), "posts": [_behind(draft, 1, "E", conn)]}
    with running(user, row):
        (note,) = await write_saved_drafts(board)
    assert "no longer a draft" in note


def test_a_deleted_draft_keeps_the_runs_receipt(db, user, conn, state):
    from app.services import post_generations as pg
    from app.services.posts.crud import delete_post

    row = make_generation(db, user)
    with running(user, row):
        _place(db, user, state, board_post(1, conn))
    (draft,) = _drafts(db, user)
    delete_post(db, user, draft.id)
    assert [r.post_id for r in receipts_of(db, row)] == [None] and pg.drafts_of(db, row.id) == []
