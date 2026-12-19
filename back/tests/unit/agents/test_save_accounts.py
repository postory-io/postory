""""save it as a draft on one of my accounts" — the reply says where the draft is.

With one post it said "Saved one draft; the other couldn't be saved" (the planner's "which
account?" counted as a failed post), or "on one of your accounts" for a draft on none; on a
LinkedIn post with no LinkedIn account, a bare "Saved to drafts!". Code now picks the account
or asks (``save_accounts.any_account_pick``), and every save's line and fact come from the
accounts the saved draft is on.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.manage import manage_apply_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_followups import _save_state

pytestmark = pytest.mark.usefixtures("fake_redis")

# Real ids: the save keeps an account id only when it is a UUID (``studio_drafts._uuid``).
X = {"id": "00000000-0000-0000-0000-0000000000a1", "platform": "x", "username": "me_on_x"}
BLUESKY = {"id": "00000000-0000-0000-0000-0000000000b2", "platform": "bluesky", "username": "me.bsky.social"}
ASK = "make it more upbeat and save it as a draft on one of my accounts"


@pytest.fixture
def writes(monkeypatch):
    """The session posts the one save path receives; the draft is on the accounts it names."""
    added: list[dict] = []

    def save(_db, _user, state, session_post, **_kw):
        from app.services.studio_drafts import card_connection_id

        added.append(dict(session_post))
        return SimpleNamespace(post=SimpleNamespace(
            id=uuid.uuid4(), social_connection_id=card_connection_id(state, session_post),
            per_connection_settings=session_post.get("per_connection_settings")))

    monkeypatch.setattr("app.database.SessionLocal", lambda: SimpleNamespace(
        get=lambda _m, uid: SimpleNamespace(id=uid), close=lambda: None))
    monkeypatch.setattr("app.services.studio_drafts.save_session_post", save)
    return added


def _any(quote="on one of my accounts") -> ManageOperation:
    return ManageOperation(action="save_to_drafts", post_id="p1", any_account=True, accounts_quote=quote)


async def _apply(state: dict, plan: ManagePlan) -> dict:
    state["_user_id"] = str(uuid.uuid4())
    return (await manage_apply_node(FakeCtx(state), plan)).output


async def test_one_account_saves_there_and_names_it(writes):
    state = _save_state(ASK, accounts=[X])
    summary = await _apply(state, ManagePlan(operations=[_any()]))
    (row,) = writes
    assert row["social_connection_id"] == X["id"]
    assert summary["done"] == 1 and summary["failed"] == 0
    assert summary["note"] == "It is on your X account @me_on_x."
    assert summary["saves"] == [{"post": 1, "accounts": ["X @me_on_x"], "on_no_account": False}]
    assert summary["board_posts"] == 1


async def test_several_accounts_ask_which_and_save_nothing(writes):
    state = _save_state(ASK, accounts=[X, BLUESKY])
    summary = await _apply(state, ManagePlan(operations=[_any()]))
    assert writes == [] and summary["done"] == 0 and summary["failed"] == 0
    (ask,) = summary["asks"]
    assert "@me_on_x (X)" in ask and "@me.bsky.social (Bluesky)" in ask and "which one" in ask


async def test_a_post_for_a_network_with_no_account_is_saved_on_none_and_says_so(writes):
    state = _save_state(ASK, accounts=[X])
    state["posts"][0]["content_platform"] = "linkedin"
    summary = await _apply(state, ManagePlan(operations=[_any()]))
    (row,) = writes
    assert not row.get("social_connection_id")  # never put on X: it was written for LinkedIn
    assert summary["done"] == 1
    assert summary["note"].startswith("You have no LinkedIn account connected, so it is a draft on no account")
    assert summary["saves"] == [{"post": 1, "accounts": [], "on_no_account": True}]


async def test_a_post_already_on_an_account_stays_there_named(writes):
    state = _save_state(ASK, accounts=[X, BLUESKY], main=BLUESKY)
    summary = await _apply(state, ManagePlan(operations=[_any()]))
    (row,) = writes
    assert summary["note"] == "It is on your Bluesky account @me.bsky.social."


async def test_words_not_the_users_are_no_account_ask(writes):
    state = _save_state("save it as a draft", accounts=[X, BLUESKY])
    summary = await _apply(state, ManagePlan(operations=[_any("on one of my accounts")]))
    assert summary["done"] == 1 and not summary["asks"]
    assert summary["saves"][0]["on_no_account"] is True
    assert summary["note"].startswith("It is a draft on no account")


async def test_the_planners_account_question_beside_the_save_is_no_failed_post(writes):
    """The walk: done 1, failed 1 ("Which account should I save the draft to?") — "the other"."""
    state = _save_state(ASK, accounts=[X])
    plan = ManagePlan(operations=[_any()], error="Which account should I save the draft to?",
                      error_code="needs_account", error_action="save_to_drafts")
    summary = await _apply(state, plan)
    assert summary["done"] == 1 and summary["failed"] == 0 and summary["failures"] == []
    assert summary["asks"] == []


GREEN_TEA = "Which green tea post do you mean, number 2 or 3?"


def _three_posts(message: str) -> dict:
    from tests.factories.adk_sessions import make_session_post

    state = _save_state(message, accounts=[X])
    state["posts"] += [make_session_post(id="p2", post="Green tea mornings."),
                       make_session_post(id="p3", post="Green tea, iced.")]
    return state


async def test_the_planners_which_post_beside_a_save_is_asked(writes):
    """r1: "save post 1 and the green tea one to drafts" saved post 1 and said only
    "Saved to drafts!" — the planner's "which green tea post?" read as an account question."""
    state = _three_posts("save post 1 and the green tea one to drafts")
    plan = ManagePlan(operations=[ManageOperation(action="save_to_drafts", post_id="p1")], error=GREEN_TEA,
                      error_code="needs_selection", error_action="save_to_drafts")
    summary = await _apply(state, plan)
    assert summary["done"] == 1 and summary["asks"] == [GREEN_TEA] and summary["planner_ask"] is True


async def test_a_position_resolved_in_code_keeps_the_which_post_question(writes):
    """r1 (older): a position op cleared every planner error, so "save post 1 and
    the one about green tea … on my X account" dropped "which green tea post?"."""
    state = _three_posts("save post 1 and the one about green tea to drafts on my X account")
    plan = ManagePlan(operations=[ManageOperation(action="save_to_drafts", position=1, list="board")],
                      error=GREEN_TEA, error_code="needs_selection", error_action="save_to_drafts")
    summary = await _apply(state, plan)
    assert summary["done"] == 1 and summary["asks"] == [GREEN_TEA]


async def test_a_position_resolved_in_code_still_answers_the_planners_not_found(writes):
    """r2 stands: the planner's "already removed" beside a post code found by its place."""
    state = _three_posts("save post 1")
    plan = ManagePlan(operations=[ManageOperation(action="save_to_drafts", position=1, list="board")],
                      error="That post was already removed.", error_code="post_not_found")
    summary = await _apply(state, plan)
    assert summary["done"] == 1 and summary["failed"] == 0 and summary["asks"] == []


def test_the_account_list_is_a_slot_the_rewrite_keeps():
    """r1: the model's rewrite cut the handles from "which account?" once in two."""
    from app.agents.graph.manage_finalize import compose

    listed = "@me_on_x (X), @me.bsky.social (Bluesky)"
    summary = {"done": 0, "failed": 0, "failures": [], "kind": "save_to_drafts", "ask_accounts": listed,
               "asks": [f"you have 2 accounts ({listed}) — say which one the draft is for."]}
    message, verbatim, _ = compose({}, summary, False, {})
    assert message == "You have 2 accounts ([[ACCOUNTS]]) — say which one the draft is for."
    assert verbatim["[[ACCOUNTS]]"] == listed


def test_the_planner_code_needs_account_is_kept_and_unknown_ones_are_other():
    assert ManagePlan(error_code="needs_account").error_code == "needs_account"
    assert ManagePlan(error_code="whatever").error_code == "other"
    assert ManagePlan(error_code="null").error_code == ""


def test_an_edit_of_a_card_on_no_account_keeps_its_network_and_limit():
    """r1: "make it more upbeat" of a LinkedIn card with no account, in an X chat, turned it
    into an X post (content_platform_for_turn took the chat's X), so "on one of my accounts" saved it
    on X; and X's 280 capped it."""
    from app.agents.tools.post_limits import content_platform_for_turn, platform_caps, turn_account_platform

    state = _save_state("make it more upbeat", accounts=[X], main=X)
    state["_social_connection_data"] = {}
    post = {**state["posts"][0], "content_platform": "linkedin", "accounts_cleared": True}
    assert content_platform_for_turn(state, post) == "linkedin"
    assert turn_account_platform(state, post) is None
    assert [name for _n, name in platform_caps(state, "linkedin", post)] == ["LinkedIn"]
    # The same card on the chat's account is the chat's X post, as before.
    on_x = {**post, "accounts_cleared": False}
    assert content_platform_for_turn(state, on_x) == "x"


async def test_a_real_missing_post_beside_a_save_still_fails(writes):
    state = _save_state("save it and the tea post", accounts=[X])
    plan = ManagePlan(operations=[ManageOperation(action="save_to_drafts", post_id="p1")],
                      error="I couldn't find the tea post.", error_code="post_not_found",
                      error_action="save_to_drafts")
    summary = await _apply(state, plan)
    assert summary["done"] == 1 and summary["failed"] == 1
