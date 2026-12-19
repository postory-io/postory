"""The Plan card of a v2 turn that only read the calendar.

The real v2 graph on ADK's Runner, its model scripted (no model call) and the reads' data stubbed: the
card is judged where the user meets it, bound to the turn's reply by ``attach_action_cards``.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph.agent_v2 import apply_tool, workflow as v2_workflow
from app.agents.graph.agent_v2.plan_card import plan_result
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, PUBLISH_OFFER_KEY, TURN_RECORD_KEY
from app.agents.tools import account_data, data_tools
from app.agents.tools.account_data import AccountDataError
from app.schemas.session import ChatMessage, MessageType
from app.services.sessions.action_cards import attach_action_cards
from tests.unit.agents.test_agent_v2_graph import _Scripted, no_board_read  # noqa: F401  (fixture import)

pytestmark = pytest.mark.unit

MAIN, SECOND = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
SLOTS = {"slots": [{"at": "2026-12-01T09:00:00+00:00"}, {"at": "2026-12-03T22:30:00+00:00"}]}


class _Model(_Scripted):
    """Each reply is the parts of one model response."""

    async def generate_content_async(self, llm_request, stream=False):
        self.seen.append(len(self.seen))
        yield LlmResponse(content=types.Content(role="model", parts=self.replies[len(self.seen) - 1]))


def _call(name, **args):
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


SAY = [types.Part(text="Here is what is planned.")]
CALENDAR = _call("get_calendar", date_from="2026-12-01", date_to="2026-12-07")


async def _turns(monkeypatch, *turns, slots=SLOTS, items=(), **state):
    """Runs the turns (each a list of model responses); the messages with their cards, and the state."""
    from app.agents.adk_compat import apply_adk_compat_shims
    from app.agents.graph.agent_v2 import nodes as v2_nodes
    from app.agents.graph.workflow import build_root_workflow

    async def run_op(name, caller, **kwargs):
        assert name == "get_posting_slots" and kwargs["connection_id"] == MAIN and kwargs["queue"] is True
        if isinstance(slots, Exception):
            raise slots
        return slots

    async def no_executor(ctx, node_input):
        return None

    apply_adk_compat_shims()
    model = _Model(replies=[r for turn in turns for r in turn], seen=[])
    monkeypatch.setattr(v2_workflow, "chat_model", lambda effort: model)
    monkeypatch.setattr(v2_workflow, "with_last_message_cache", lambda m: m)
    monkeypatch.setattr(v2_workflow, "chat_agent_instruction", lambda ctx: "PER-TURN BLOCK")
    monkeypatch.setattr(v2_workflow, "executor_node", no_executor)
    monkeypatch.setattr(v2_nodes, "start_account_language", lambda ctx: None)
    monkeypatch.setattr("app.agents.graph.routing.refresh_connected_accounts", lambda state: None)
    monkeypatch.setattr(data_tools, "_plan_items", lambda *a: (items if items is None else list(items), False))
    monkeypatch.setattr(account_data, "run_op", run_op)

    service = InMemorySessionService()
    await service.create_session(app_name="v2", user_id="u1", session_id="s1", state={
        "studio_source": "agent", "posts": [], "_session_id": "s1", "_timezone": "Europe/Kyiv",
        "_user_id": "33333333-3333-3333-3333-333333333333", "social_connection_id": MAIN,
        "social_connection_ids": [MAIN, SECOND], **state})
    runner = Runner(agent=build_root_workflow(agent_v2=True), app_name="v2", session_service=service)
    for _turn in turns:
        async for _event in runner.run_async(user_id="u1", session_id="s1", new_message=types.Content(
                role="user", parts=[types.Part(text="hello")])):
            pass
    session = await service.get_session(app_name="v2", user_id="u1", session_id="s1")
    messages = [
        ChatMessage(type=MessageType.agent, content=part.text,
                    timestamp=datetime.fromtimestamp(event.timestamp, tz=timezone.utc))
        for event in session.events if event.author == "chat_agent"
        for part in (event.content.parts if event.content else []) or [] if part.text]
    return attach_action_cards(messages, session.state), session.state


def _cards(messages) -> list[list]:
    return [[(c.kind, c.focus, c.range_from, c.range_to, c.connection_ids) for c in m.cards or []] for m in messages]


@pytest.fixture(autouse=True)
def _board(no_board_read):  # noqa: F811
    return None


def _utc(*parts) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


async def test_a_calendar_read_puts_one_plan_card_on_the_reply_even_for_an_empty_span(monkeypatch):
    messages, state = await _turns(monkeypatch, [[CALENDAR], SAY], [SAY])
    # Kyiv's own midnights; the end is the midnight after the last day. The next turn's reply has none.
    assert _cards(messages) == [
        [("plan", "calendar", _utc(2026, 11, 30, 22), _utc(2026, 12, 7, 22), [MAIN, SECOND])], []]
    assert len(state[ACTION_CARDS_LOG_KEY]) == 1


async def test_free_slots_show_the_main_accounts_days_in_the_chats_zone(monkeypatch):
    messages, _ = await _turns(monkeypatch, [[_call("get_free_slots")], SAY])
    # 22:30 UTC on the 3rd is the 4th in Kyiv.
    assert _cards(messages) == [[("plan", "slots", _utc(2026, 11, 30, 22), _utc(2026, 12, 4, 22), [MAIN])]]


async def test_several_reads_of_a_turn_are_one_card_covering_them(monkeypatch):
    other = _call("get_calendar", date_from="2026-12-10", date_to="2026-12-11")
    messages, _ = await _turns(monkeypatch, [[CALENDAR, _call("get_free_slots")], [other], SAY])
    assert _cards(messages) == [[("plan", "calendar", _utc(2026, 11, 30, 22), _utc(2026, 12, 11, 22), [MAIN, SECOND])]]


async def test_text_beside_a_read_call_waits_for_the_reply(monkeypatch):
    messages, _ = await _turns(monkeypatch, [[types.Part(text="Checking."), CALENDAR], SAY])
    assert [len(c) for c in _cards(messages)] == [0, 1]


@pytest.mark.parametrize("kwargs, call", [
    ({"items": None}, CALENDAR),                                                 # the account is not the user's
    ({}, _call("get_calendar", date_from="next week")),                          # a refused range
    ({"slots": AccountDataError("reconnect", "no")}, _call("get_free_slots")),
    ({"slots": {"slots_enabled": False, "slots": []}}, _call("get_free_slots")),  # posting slots off
    ({"slots": {"slots": []}}, _call("get_free_slots")),                         # none free: nothing shown
    ({TURN_RECORD_KEY: {"mcp_run": True}}, CALENDAR),                            # an AI app's run
    ({"social_connection_id": None}, CALENDAR),
])
async def test_no_card_when_nothing_was_shown_or_in_an_ai_apps_run(monkeypatch, kwargs, call):
    if "social_connection_id" in kwargs:
        monkeypatch.setattr("app.agents.tools.historical_posts_tools._no_account_error",
                            lambda user_id: {"success": False, "error": "no_account", "message": ""})
    messages, state = await _turns(monkeypatch, [[call], SAY], **kwargs)
    assert len(messages) == 1 and not state.get(ACTION_CARDS_LOG_KEY)


async def test_a_turn_whose_batch_ran_has_no_plan_card_and_a_refused_one_still_has(monkeypatch):
    refused = [{"action": 1, "field": "", "code": "x", "hint": "y"}]
    errors = [refused, []]
    monkeypatch.setattr(apply_tool, "check_batch", lambda *a: errors.pop(0))
    monkeypatch.setattr(apply_tool, "exact_copies", lambda state, actions, earlier, documents=None: actions)
    monkeypatch.setattr(apply_tool, "named_left_out", lambda *a: [])
    monkeypatch.setattr(apply_tool, "pin_refs", lambda state, actions: [])
    monkeypatch.setattr(apply_tool, "_set_languages", lambda *a: None)
    batch = _call("apply_actions", actions=[{"kind": "image", "op": "make", "prompt": "a red bike"}],
                  message="On it", reply_language="English")
    monkeypatch.setattr(apply_tool.Batch, "model_validate", classmethod(
        lambda cls, raw: cls.model_construct(actions=[])))
    messages, state = await _turns(monkeypatch, [[CALENDAR], [batch], SAY],
                                   [[CALENDAR], [types.Part(text="On it"), batch]])
    assert state[apply_tool.BATCH_KEY]["message"] == "On it"  # the second turn's batch was accepted
    assert [len(c) for c in _cards(messages)] == [1, 0]


async def test_a_publish_offer_of_an_earlier_turn_is_not_carded_again(monkeypatch):
    offer = {"offer_id": "o1", "kind": "publish", "items": [], "expires_at": "2099-01-01T00:00:00+00:00"}
    messages, _ = await _turns(monkeypatch, [[CALENDAR], SAY], **{PUBLISH_OFFER_KEY: offer})
    assert [c.kind for c in messages[0].cards] == ["plan"]


def test_a_spring_clock_change_keeps_the_range_on_local_midnights():
    from zoneinfo import ZoneInfo

    read = ("get_calendar", {"success": True, "from": "2027-03-27", "to": "2027-03-28"})
    params = plan_result({"social_connection_id": MAIN}, [read], ZoneInfo("Europe/Kyiv"))["params"]
    assert params == {"from": "2027-03-26T22:00:00+00:00", "to": "2027-03-28T21:00:00+00:00"}
