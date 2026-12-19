"""An edit turn's write onto a saved draft is guarded by the draft's version.

An EDIT / THREAD_EDIT turn (old graph and agent v2 alike) reads the board at its start
(``posts_workflow.entry_shortcut``: ``board_view.turn_board``, the read that pulls a draft
edited elsewhere onto its card) and writes the edited card onto its draft seconds later
(``edit_drafts.write_saved_drafts``). A save made meanwhile in the Calendar composer or over
/api/v1 was silently overwritten. Now the start's read keeps each saved draft's edit version
(``edit_drafts.TURN_DRAFT_VERSIONS_KEY``) and the write is refused (409 ``post_changed``) when
the draft moved since: the save is kept, the card takes it, the edit goes to Post history and
the reply offers the edit again. The turn's own writes move the version on, so a turn that
writes one draft twice is never refused by itself.

``_write`` opens its own ``SessionLocal``; ``db.expire_all()`` makes this session see what it
wrote. No model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.edit_drafts import (
    EDIT_CHANGED_KEPT_NOTE, EDIT_CHANGED_NOTE, TURN_DRAFT_VERSIONS_KEY, write_saved_drafts,
)
from app.agents.graph.pipeline.last_created import TURN_DONE_KEY, TURN_LOST_KEY, start_turn_created
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.schemas.post import UpdatePostRequest
from app.services.posts import update_post
from app.services.sessions.board_view import turn_board
from app.services.sessions.draft_pull import apply_pull
from tests.factories import make_post, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.factories.connections import make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _setup(db, user, *, content="old text"):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content=content, status="draft", social_connection_id=x.id)
    db.commit()
    card = make_session_post(id="p0", post=content, social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    card["saved_revision"] = card["updated_at"]
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), "posts": [card]}
    return x, draft, state


def _turn_start(state) -> None:
    """``entry_shortcut``'s read: the board brought up to date, each saved draft's version kept."""
    board = turn_board(state)
    apply_pull(state, board["drafts"])
    state[TURN_DRAFT_VERSIONS_KEY] = dict(board.get("versions") or {})


def _stamp(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _stage_edit(state, text: str, seconds: int = 1) -> None:
    """What the EDIT branch leaves (``post_core.persist_post_update``): the card's new text, merged after the run."""
    state["_pending_update:p0"] = {"post_id": "p0", "content": text, "updated_at": _stamp(seconds)}


def _api_edit(db, user, draft, text):
    """A save through the posts API (the Calendar composer and /api/v1 share it) while the edit model runs."""
    update_post(db, user, draft.id, UpdatePostRequest(content=text))
    db.commit()


async def test_a_plain_edit_still_reaches_its_draft(db, user, fake_redis):
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    assert list(state[TURN_DRAFT_VERSIONS_KEY]) == [str(draft.id)]
    _stage_edit(state, "edited text")

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "edited text"
    staged = state["_pending_update:p0"]
    assert staged["saved_revision"] == staged["updated_at"]


async def test_a_save_made_while_the_edit_ran_is_kept_and_the_reply_offers_the_edit_again(db, user, fake_redis):
    _x, draft, state = _setup(db, user)
    _turn_start(state)  # the turn reads the board
    _api_edit(db, user, draft, "My calendar edit.")  # the edit model runs: the user saves in the Calendar
    _stage_edit(state, "edited text")

    assert await write_saved_drafts(state) == [EDIT_CHANGED_NOTE.format(post="Post 1")]

    db.expire_all()
    assert db.get(Post, draft.id).content == "My calendar edit."
    # The card takes the save now; the edit is in its Post history, its staged update gone (no merge).
    [card] = state["posts"]
    assert card["post"] == "My calendar edit." and card["saved_revision"] == card["updated_at"]
    assert state["_pending_update:p0"] is None
    [kept] = [p for p in state["archived_posts"] if p.get("original_post_id") == "p0"]
    assert kept["post"] == "edited text"
    # Nothing left for a later write to put over the save.
    assert await write_saved_drafts(state) == []
    db.expire_all()
    assert db.get(Post, draft.id).content == "My calendar edit."


async def test_a_thread_edits_direct_write_is_guarded_too(db, user, fake_redis):
    """THREAD_EDIT writes the board post itself (no staged update)."""
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    _api_edit(db, user, draft, "Saved over the API.")
    state["posts"] = [{**state["posts"][0], "post": "part one", "parts": ["part one", "part two"],
                       "is_thread": True, "updated_at": _stamp(1)}]

    assert await write_saved_drafts(state) == [EDIT_CHANGED_NOTE.format(post="Post 1")]

    db.expire_all()
    row = db.get(Post, draft.id)
    assert row.content == "Saved over the API." and not row.segments
    assert state["posts"][0]["post"] == "Saved over the API."


async def test_a_save_of_the_first_comment_alone_keeps_the_edit_on_the_card(db, user, fake_redis):
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    update_post(db, user, draft.id, UpdatePostRequest(first_comment="Link in the first comment"))
    db.commit()
    _stage_edit(state, "edited text")

    assert await write_saved_drafts(state) == [EDIT_CHANGED_KEPT_NOTE.format(post="Post 1")]

    db.expire_all()
    row = db.get(Post, draft.id)
    assert row.content == "old text" and row.first_comment == "Link in the first comment"
    assert state["_pending_update:p0"]["content"] == "edited text"  # the card keeps the edit, ahead of its draft


async def test_a_turn_that_writes_its_draft_twice_is_not_refused_by_its_own_first_write(db, user, fake_redis):
    """An edit then a second write of the same draft in the turn (versions, a renumber, an undo's text)."""
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    _stage_edit(state, "first edit", seconds=1)
    assert await write_saved_drafts(state) == []
    _stage_edit(state, "second edit", seconds=2)

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "second edit"


async def test_a_setup_write_then_an_edit_in_one_turn_is_not_refused(db, user, fake_redis):
    """Agent v2's batch: set the accounts (the card change's own write), then edit the text."""
    x, draft, state = _setup(db, user)
    threads = make_threads_connection(db, user)
    db.commit()
    state["posts"][0]["accounts_set"] = True
    state.update(_timezone="UTC", _turn_message="", _connected_accounts=[
        {"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in (x, threads)],
        **{SCHEDULE_ACCOUNTS_KEY: {str(x.id): x.platform, str(threads.id): threads.platform}})
    _turn_start(state)
    before = state[TURN_DRAFT_VERSIONS_KEY][str(draft.id)]
    [r] = run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": [
        {"action": "set_accounts", "accounts_mode": "add", "list": "board", "position": 1,
         "connection_ids": [str(threads.id)]}]}))[0]
    assert r["ok"], r
    assert state[TURN_DRAFT_VERSIONS_KEY][str(draft.id)] != before  # the card change moved it on
    _stage_edit(state, "edited text", seconds=5)

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "edited text"


async def test_no_version_read_writes_as_before(db, user, fake_redis):
    """An old session mid-turn, or a start whose read failed: nothing to check against."""
    _x, draft, state = _setup(db, user)
    _api_edit(db, user, draft, "Saved in the Calendar.")
    _stage_edit(state, "edited text")

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "edited text"


async def _reply(monkeypatch, state, summary) -> str:
    """``edit_finalize``'s reply in English (no localisation call)."""
    from app.agents.graph import finalize

    async def english(_state, text, *a, **k):
        return text

    monkeypatch.setattr(finalize, "localize_reply", english)
    return (await finalize.edit_finalize_node(SimpleNamespace(state=state), summary)).message.parts[0].text


async def test_a_post_whose_edit_lost_to_a_save_is_not_headlined_as_updated(db, user, fake_redis, monkeypatch):
    """r1: the reply said "Updated post 1: now 111 characters" above the conflict line (agent v2's
    receipt measured the card, which by then held the user's save). Its line is the conflict note alone."""
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    _api_edit(db, user, draft, "My calendar edit.")
    _stage_edit(state, "edited text")
    notes = await write_saved_drafts(state)
    assert notes == [EDIT_CHANGED_NOTE.format(post="Post 1")]
    assert state[TURN_LOST_KEY] == ["p0"]
    # What the edit's receipt left for the line (edit_done, then v2's said_by_length on the card now).
    state[TURN_DONE_KEY] = [{"kind": "updated", "post_id": "p0", "change": "now 17 characters"}]

    reply = await _reply(monkeypatch, state, {"updated": 1, "created": 0, "failed": 0, "notes": notes})

    assert reply == EDIT_CHANGED_NOTE.format(post="Post 1")
    # The next turn starts clean: its own edit is headlined again.
    start_turn_created(state)
    assert state[TURN_LOST_KEY] is None


async def test_a_turn_with_one_edit_lost_and_one_saved_headlines_only_the_saved_one(db, user, fake_redis, monkeypatch):
    x, draft, state = _setup(db, user)
    other = make_post(db, user, content="second post", status="draft", social_connection_id=x.id)
    db.commit()
    card = make_session_post(id="p1", post="second post", social_connection_id=str(x.id), saved_draft_id=str(other.id))
    card["saved_revision"] = card["updated_at"]
    state["posts"].append(card)
    _turn_start(state)
    _api_edit(db, user, draft, "My calendar edit.")
    _stage_edit(state, "edited text")
    state["_pending_update:p1"] = {"post_id": "p1", "content": "second, edited", "updated_at": _stamp(1)}
    notes = await write_saved_drafts(state)
    state[TURN_DONE_KEY] = [{"kind": "updated", "post_id": "p0", "change": "shorter"},
                            {"kind": "updated", "post_id": "p1", "change": "shorter"}]

    reply = await _reply(monkeypatch, state, {"updated": 2, "created": 0, "failed": 0, "notes": notes})

    assert reply == "Updated post 2: shorter.\n\n" + EDIT_CHANGED_NOTE.format(post="Post 1")
    db.expire_all()
    assert db.get(Post, other.id).content == "second, edited"


async def test_a_first_comment_only_save_keeps_the_edit_and_its_headline(db, user, fake_redis, monkeypatch):
    """The card kept the edit (only its saved copy has the save): it was updated, and says so."""
    _x, draft, state = _setup(db, user)
    _turn_start(state)
    update_post(db, user, draft.id, UpdatePostRequest(first_comment="Link in the first comment"))
    db.commit()
    _stage_edit(state, "edited text")
    notes = await write_saved_drafts(state)
    assert not state.get(TURN_LOST_KEY)
    state[TURN_DONE_KEY] = [{"kind": "updated", "post_id": "p0", "change": "shorter"}]

    reply = await _reply(monkeypatch, state, {"updated": 1, "created": 0, "failed": 0, "notes": notes})

    assert reply == "Updated post 1: shorter.\n\n" + EDIT_CHANGED_KEPT_NOTE.format(post="Post 1")
