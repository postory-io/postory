"""Recreate right after a reply card redrafts the card's replies, never posts."""

import asyncio
from types import SimpleNamespace

from app.agents.graph.intent_router import ASSIST_ROUTE
from app.agents.graph.pipeline import reply_redraft
from app.agents.graph.pipeline.last_created import LAST_CREATED_KEY
from app.agents.graph.routing import route_mapper
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, hand_off_to_writer
from app.services.studio_replies import REPLY_OFFER_KEY
from tests.factories.graph_pipeline_harness import graph_state, make_post
from tests.support.fakes.graph import FakeCtx

CONN = "11111111-1111-1111-1111-111111111111"


def offer(offer_id="o1", *replies):
    return {
        "offer_id": offer_id, "connection_id": CONN, "platform": "threads", "account": "Threads @me",
        "expires_at": "2099-01-01T00:00:00+00:00", "token": "secret",
        "replies": list(replies) or [
            {"reply_to": "c1", "author": "ann", "comment": "Great post!", "draft": "Thanks Ann!",
             "answered": False, "issue": None},
        ],
    }


def card_turn_state(**extra):
    """The state a Recreate click starts with, one turn after propose_replies made a card."""
    state = graph_state(studio_source="agent", **{REPLY_OFFER_KEY: {"o1": offer()}})
    reply_redraft.record(state, [offer()])
    reply_redraft.start_turn(state)  # the Recreate turn's entry
    state[TURN_INTENT_KEY] = RECREATE_INTENT
    state["_turn_message"] = "Recreate"
    state.update(extra)
    return state


def test_turn_rotation_keeps_the_last_turns_offers_for_one_turn():
    state = graph_state()
    reply_redraft.record(state, [offer("a"), offer("b")])
    reply_redraft.start_turn(state)
    assert state[reply_redraft.PREV_OFFERS_KEY] == ["a", "b"]
    assert state[reply_redraft.TURN_OFFERS_KEY] == []
    reply_redraft.start_turn(state)
    assert state[reply_redraft.PREV_OFFERS_KEY] == []


def test_recreate_after_a_live_card_is_a_redraft():
    state = card_turn_state()
    assert [o["offer_id"] for o in reply_redraft.redraft_offers(state)] == ["o1"]
    facts = reply_redraft.redraft_facts(state)
    assert CONN in facts and "reply_to c1" in facts and "Thanks Ann!" in facts
    assert "get_replies_to_answer" in facts and "propose_replies" in facts


def test_other_turns_are_not_a_redraft():
    # A typed message, not the button.
    assert not reply_redraft.is_redraft_turn(card_turn_state(**{TURN_INTENT_KEY: None}))
    # A post selected: Recreate replaces that post.
    assert not reply_redraft.is_redraft_turn(card_turn_state(
        selected_post_id="p1", posts=[make_post("p1")]))
    # The card was sent or cancelled since: gone from the store.
    assert not reply_redraft.is_redraft_turn(card_turn_state(**{REPLY_OFFER_KEY: {}}))
    # The last turn also wrote a post that is on the board.
    assert not reply_redraft.is_redraft_turn(card_turn_state(
        posts=[make_post("p1")], **{LAST_CREATED_KEY: {"post_ids": ["p1"]}}))
    # A tool-less chat (idea / link / draft) never made a card.
    assert not reply_redraft.is_redraft_turn(card_turn_state(studio_source="idea"))
    # Every comment on the card already has an answer.
    answered = offer("o1", {"reply_to": "c1", "answered": True, "draft": "x", "comment": "y"})
    assert not reply_redraft.is_redraft_turn(card_turn_state(**{REPLY_OFFER_KEY: {"o1": answered}}))
    # Two turns later: the card is no longer the last reply's.
    state = card_turn_state()
    reply_redraft.start_turn(state)
    assert not reply_redraft.is_redraft_turn(state)
    assert reply_redraft.redraft_facts(state) == ""


def test_route_mapper_sends_the_redraft_to_the_post_assistant():
    state = card_turn_state()
    event = route_mapper(FakeCtx(state), {"intent": "CREATE", "reason": "recreate"})
    assert event.actions.route == ASSIST_ROUTE
    assert state["_turn_intent"] == ASSIST_ROUTE


def test_route_mapper_keeps_recreate_with_posts_on_the_board_written_last_turn():
    state = card_turn_state(posts=[make_post("p1")], **{LAST_CREATED_KEY: {"post_ids": ["p1"]}})
    event = route_mapper(FakeCtx(state), {"intent": "CREATE", "reason": "recreate"})
    assert event.actions.route == "CREATE"


def test_hand_off_is_refused_on_a_redraft_turn():
    state = card_turn_state()
    out = asyncio.run(hand_off_to_writer("write posts", SimpleNamespace(state=state)))
    assert out["status"] == "error"
    assert not state.get(HANDOFF_BRIEF_KEY)
    plain = graph_state(studio_source="agent")
    assert asyncio.run(hand_off_to_writer("write posts", SimpleNamespace(state=plain)))["status"] == "ok"
