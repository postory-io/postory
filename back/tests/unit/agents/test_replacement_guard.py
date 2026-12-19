"""A replacement's write onto a carried draft is guarded by the draft's version.

A create or redo that replaces a saved board card hands it the card's draft
(``regeneration.carry_entries``) and writes the new text onto it after its writer
(``edit_drafts.write_saved_drafts``) — seconds to tens of seconds later. A save made
meanwhile (the Calendar composer, an AI app, the public API) was silently overwritten.
Now ``capture_draft_versions`` reads each saved card's draft before the writers, and the
write is refused (409 ``post_changed``, the ``changed`` outcome) when the draft moved since:
the draft keeps the save, the replacement stays on the board ahead of it, the reply says so.

Also the format bill's reserve (``format_turn.open_bill``) on the shared cancel-safe helper.

``_write`` opens its own ``SessionLocal``; ``db.expire_all()`` makes this session see what it
wrote. No model is called.
"""

from __future__ import annotations

import pytest

from app.agents.graph import format_turn
from app.agents.graph.pipeline.create_place import _place
from app.agents.graph.pipeline.edit_drafts import (
    CHANGED_KEPT_NOTE, CHANGED_NOTE, PUBLISHING_NOTE, write_saved_drafts,
)
from app.agents.graph.pipeline.regeneration import (
    DRAFT_VERSIONS_KEY, ENTRY_VERSION_KEY, capture_draft_versions, carry_archived_entries, settle_regeneration,
)
from app.models.post import Post
from app.schemas.post import UpdatePostRequest
from app.services.posts import update_post
from app.services.sessions.draft_pull import draft_card, pull_drafts
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _setup(db, user, *, content="old text", status="draft"):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content=content, status=status, social_connection_id=x.id)
    db.commit()
    card = make_session_post(id="p0", post=content, social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    card["saved_revision"] = card["updated_at"]
    new = make_session_post(id="new0", post="the replacement", social_connection_id=str(x.id))
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), "posts": [card],
             "_turn_archived_count": 0, "_pending_post:new0": new}
    return x, draft, state


def _api_edit(db, user, draft, text):
    """A save through the posts API (the composer and /api/v1 share it) while the writer runs."""
    update_post(db, user, draft.id, UpdatePostRequest(content=text))
    db.commit()


async def test_an_unchanged_draft_takes_the_replacement(db, user, fake_redis):
    _x, draft, state = _setup(db, user)

    assert capture_draft_versions(state) == 1
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)
    assert state["_pending_post:new0"][ENTRY_VERSION_KEY] == state[DRAFT_VERSIONS_KEY][str(draft.id)]["version"]

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "the replacement"
    new = state["_pending_post:new0"]
    assert new["saved_revision"] == new["updated_at"] and ENTRY_VERSION_KEY not in new


async def test_a_draft_saved_while_the_writer_ran_keeps_the_save_and_the_reply_says_so(db, user, fake_redis):
    _x, draft, state = _setup(db, user)
    capture_draft_versions(state)  # before the writers
    _api_edit(db, user, draft, "My API edit.")  # the writer runs: the user saves elsewhere
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)

    assert await write_saved_drafts(state) == [CHANGED_NOTE]

    db.expire_all()
    assert db.get(Post, draft.id).content == "My API edit."
    new = state["_pending_post:new0"]
    # The card takes the draft as it is now and the new text goes to its Post history (the
    # settling of a card and draft that both moved): never written over the save by a later turn.
    assert new["post"] == "My API edit." and new["saved_draft_id"] == str(draft.id)
    assert new["saved_revision"] == new["updated_at"] and ENTRY_VERSION_KEY not in new
    [kept] = [p for p in state["archived_posts"] if p.get("original_post_id") == "new0"]
    assert kept["post"] == "the replacement"
    # Never placed as a second entry, and nothing left for a later write.
    assert _place(str(user.id), state, [new], {"kind": "drafts"}) == ([], {}, {})
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1
    state["posts"] = [new]
    assert await write_saved_drafts(state) == []
    db.expire_all()
    assert db.get(Post, draft.id).content == "My API edit."
    # The next reader's pull finds nothing to change.
    _posts, history, pulled = pull_drafts(state, {"new0": draft_card(db.get(Post, draft.id))})
    assert pulled == [] and history == []


async def test_a_save_of_the_first_comment_alone_keeps_the_new_text_on_the_card(db, user, fake_redis):
    """The save changed nothing the card shows: the card stays ahead of its draft, said plainly."""
    _x, draft, state = _setup(db, user)
    capture_draft_versions(state)
    update_post(db, user, draft.id, UpdatePostRequest(first_comment="Link in the first comment"))
    db.commit()
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)

    assert await write_saved_drafts(state) == [CHANGED_KEPT_NOTE]

    db.expire_all()
    row = db.get(Post, draft.id)
    assert row.content == "old text" and row.first_comment == "Link in the first comment"
    new = state["_pending_post:new0"]
    assert new["post"] == "the replacement" and new["saved_revision"] is None


async def test_the_recreate_buttons_archived_card_is_guarded_too(db, user, fake_redis):
    _x, draft, state = _setup(db, user)
    capture_draft_versions(state)
    # The button archived the card before its writers (dispatch step 3).
    state["archived_posts"], state["posts"] = state["posts"], []
    _api_edit(db, user, draft, "Saved in the Calendar.")

    assert carry_archived_entries(state, ["p0"], [{"success": True, "post_id": "new0"}]) == []
    assert await write_saved_drafts(state) == [CHANGED_NOTE]

    db.expire_all()
    assert db.get(Post, draft.id).content == "Saved in the Calendar."


async def test_a_mid_publish_draft_still_says_it_is_publishing(db, user, fake_redis):
    x, draft, state = _setup(db, user, status="scheduled")
    delivery = make_scheduled_post(db, user, draft, x, status="pending")
    db.commit()
    capture_draft_versions(state)
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)  # carried: not yet going out
    delivery.status = "publishing"  # the publisher picked it up while the writer ran
    db.commit()

    assert await write_saved_drafts(state) == [PUBLISHING_NOTE]

    db.expire_all()
    assert db.get(Post, draft.id).content == "old text"


async def test_a_replacement_with_no_captured_version_writes_as_before(db, user, fake_redis):
    """An old session's pending replacement (or a capture that failed) carries no version."""
    _x, draft, state = _setup(db, user)
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)
    assert ENTRY_VERSION_KEY not in state["_pending_post:new0"]

    assert await write_saved_drafts(state) == []

    db.expire_all()
    assert db.get(Post, draft.id).content == "the replacement"


# --- the format bill on the shared cancel-safe reserve ---------------------------------------- #
async def test_open_bill_for_a_user_gone_or_no_user_says_it_did_not_run(db):
    import uuid

    for state in ({"_user_id": str(uuid.uuid4())}, {}):
        assert await format_turn.open_bill(state, "t1") == format_turn.NOT_RUN_LINE
        assert state[format_turn.BILL_KEY] is None


async def test_open_bill_books_one_reservation_and_keeps_it_on_a_resumed_run(db):
    from app.plans import CREDIT_COST_POST_ASSISTANT
    from tests.factories import make_credit_purchase

    funded = make_user(db, plan="free")
    make_credit_purchase(db, funded, credits=int(CREDIT_COST_POST_ASSISTANT * 20))
    db.commit()
    state = {"_user_id": str(funded.id)}
    assert await format_turn.open_bill(state, "t1") is None
    booked = state[format_turn.BILL_KEY]["id"]
    assert await format_turn.open_bill(state, "t1") is None and state[format_turn.BILL_KEY]["id"] == booked
    await format_turn.close_bill(state)
