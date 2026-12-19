"""F: "save this as a draft for my Bluesky account" with two Bluesky
accounts asks which one — and the answer now picks it.

/3: "the second one" became a new post, and "@handle" or "… for my Bluesky
account @handle" got the same question word for word: the save had no way to
take an account. The manage planner now names the one account the user picks
(``account``, the id copied from the ACCOUNTS block — the model's read);
code takes it only when it is the id of one of the user's connected accounts (
a handle is no longer matched).
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.op_accounts import account_lines, save_on_named_account
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, PENDING_REQUEST_KEY, start_turn_request
from tests.unit.agents.test_followups import BLUESKY, _save_state, saved  # noqa: F401  (fixture)

WORK = {"id": "bs-8", "platform": "bluesky", "username": "work.bsky.social"}
TWO = [BLUESKY, WORK]


def _op(account="", network="bluesky", quote="for my Bluesky account"):
    return ManageOperation(action="save_to_drafts", post_id="p1", network=network, network_quote=quote,
                           account=account)


@pytest.mark.asyncio
async def test_a_handle_named_with_the_network_saves_there_at_once(saved):
    state = _save_state("save it as a draft for my Bluesky account @work.bsky.social", accounts=TWO)
    result = await save_on_named_account(state, _op("bs-8"))
    assert saved == [{"post_id": "p1", "connection_id": "bs-8"}]
    assert result["note"] == "It is on your Bluesky account @work.bsky.social."


@pytest.mark.asyncio
async def test_the_second_one_answering_which_one_saves_on_it(saved):
    state = _save_state("save this as a draft for my Bluesky account", accounts=TWO)
    asked = await save_on_named_account(state, _op())
    assert not asked["success"] and "which one" in asked["error"] and state[PENDING_REQUEST_KEY]
    start_turn_request(state)  # the next turn: "the second one"
    state["_turn_message"] = "the second one"
    assert state[ASKED_REQUEST_KEY].startswith("save this as a draft")
    result = await save_on_named_account(state, _op("bs-8"))
    assert saved == [{"post_id": "p1", "connection_id": "bs-8"}] and "@work.bsky.social" in result["note"]


@pytest.mark.asyncio
async def test_an_account_that_is_not_theirs_or_on_another_network_never_picks(saved):
    state = _save_state("save it as a draft for my Bluesky account", accounts=TWO)
    stranger = await save_on_named_account(state, _op("someone-else-id"))
    assert not stranger["success"] and stranger["ask"] and "which one" in stranger["error"]
    other = await save_on_named_account(_save_state("save it for X", accounts=TWO), _op("bs-8", "x", "for X"))
    assert saved == [] and not other["success"]  # a Bluesky account never stands for X


@pytest.mark.asyncio
async def test_a_handle_in_account_is_refused_never_matched(saved):
    """The account is read only by its id — the account's own handle is an unknown account,
    asked with the user's accounts listed, never a draft on it or on the post's own account."""
    state = _save_state("save it as a draft for @work.bsky.social", accounts=TWO)
    asked = await save_on_named_account(state, _op("@work.bsky.social"))
    assert saved == [] and not asked["success"] and asked["ask"]
    assert "couldn't tell which account" in asked["error"]
    assert "@me.bsky.social" in asked["accounts"] and "@work.bsky.social" in asked["accounts"]
    bare = await save_on_named_account(state, _op("work.bsky.social", network=None, quote=""))
    assert saved == [] and bare["ask"]


def test_the_planner_sees_every_connected_account_by_id():
    block = account_lines({"_connected_accounts": TWO})
    assert "- bs-9: Bluesky @me.bsky.social" in block and "- bs-8: Bluesky @work.bsky.social" in block
    assert account_lines({"_connected_accounts": []}) == ""


@pytest.mark.asyncio
async def test_a_saved_card_resaved_for_another_account_moves_its_draft(monkeypatch):
    """The reply said "@work.bsky.social" while the draft stayed on the first account:
    an unedited saved card reused its draft as it was. A named account re-points it."""
    from app.agents.tools import post_core_manage
    from tests.factories.adk_sessions import make_session_post

    seen = {}

    def fake_save_draft(db, user, state, session_post, **_kw):
        seen.update(session_post)
        return None, type("D", (), {"id": "draft-1"})()

    monkeypatch.setattr("app.services.studio_actions.save_draft", fake_save_draft)
    monkeypatch.setattr("app.database.SessionLocal", lambda: type("DB", (), {
        "get": lambda self, *_a: object(), "close": lambda self: None})())
    post = make_session_post(id="p1", post="text", saved_draft_id="draft-1", saved_revision="r1", updated_at="r1",
                             social_connection_id="bs-9")
    state = {"_user_id": "00000000-0000-0000-0000-000000000001", "posts": [post]}
    result = await post_core_manage.save_to_drafts_core(state, post_id="p1", connection_id="bs-8")
    assert result["success"] and seen["social_connection_id"] == "bs-8"
    assert seen["saved_revision"] != seen["updated_at"]  # so save_draft updates the reused draft
