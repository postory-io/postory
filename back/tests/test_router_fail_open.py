"""A cut-off intent_router reply never fails the turn.

Haiku sometimes ends the router's JSON early ('{"intent', '{"intent":"CONSULT","rea'),
ADK's output_schema check raised inside the node, the retry was cut the same way and
the turn ended in "Something went wrong". Now a reply that still fails RouteDecision
after its retries routes by the whole intent it holds, else CONSULT. No real model:
a stub BaseLlm scripts the replies through the real ADK runner and node retry.
"""

import logging
import uuid
from typing import AsyncGenerator

import pytest
from google.adk import Workflow
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import FunctionNode
from google.adk.workflow.utils import _retry_utils
from google.genai import types

from app.agents.adk_compat import apply_adk_compat_shims
from app.agents.graph import intent_router
from app.agents.graph.route_decision import fail_open_decision, intent_from_json_prefix
from app.agents.graph.routing import INTENTS, route_mapper
from app.agents.graph.intent_router import ROUTER_FAIL_OPEN_KEY, check_router_reply
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
from tests.support.fakes.graph import FakeCtx

APP = "router_fail_open_test"
VALID_EDIT = '{"intent":"EDIT","reason":"make it shorter","reply_language":"English"}'


class TestIntentFromJsonPrefix:
    @pytest.mark.parametrize("text", [
        '{"intent', '{"intent"', '{"intent":', '{"intent":"', '{"intent":"CRE',
        '{"intent":"CREATE', '', 'CREATE', '{"intent":"BOGUS","reason":"x"}',
        '{"reason":"the user wants CREATE', '{"intent": 3}',
    ])
    def test_no_whole_valid_intent_reads_none(self, text):
        assert intent_from_json_prefix(text, INTENTS) is None

    @pytest.mark.parametrize("text, intent", [
        ('{"intent":"CREATE","rea', "CREATE"),
        ('{"intent":"CONSULT","reason":"… is being', "CONSULT"),
        ('{"intent":"THREAD_EDIT"', "THREAD_EDIT"),
        ('{ "reason": "a, \\"quoted\\" }", "intent" : "MANAGE", "asks', "MANAGE"),
        ('```json\n{"intent":"EDIT","reason":"x"}\n```', "EDIT"),
    ])
    def test_a_whole_intent_token_is_read(self, text, intent):
        assert intent_from_json_prefix(text, INTENTS) == intent

    def test_fail_open_defaults(self):
        decision = fail_open_decision('{"intent', INTENTS, fallback="CONSULT")
        assert decision.intent == "CONSULT"
        assert decision.reply_language == ""
        assert decision.accepts_offer is False and decision.asks_to_replace_all is False


def _response(text: str, **kw) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]), **kw)


class _Cb:
    invocation_id = "inv-1"

    class session:
        id = "sess-1"


class TestCheckRouterReply:
    def test_a_valid_reply_is_left_alone(self):
        assert check_router_reply(_Cb(), _response(VALID_EDIT)) is None

    def test_a_cut_reply_is_logged_and_replaced(self, caplog):
        cut = _response(
            '{"intent":"CREATE","rea',
            finish_reason=types.FinishReason.MAX_TOKENS,
            error_code="MAX_TOKENS",
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                candidates_token_count=7, thoughts_token_count=40),
            custom_metadata={"llm_route": "anthropic/claude-haiku-5-5"},
        )
        with caplog.at_level(logging.WARNING, logger=intent_router.logger.name):
            repaired = check_router_reply(_Cb(), cut)
        assert repaired.custom_metadata[ROUTER_FAIL_OPEN_KEY] == {"raw_length": 23}
        assert repaired.custom_metadata["llm_route"] == "anthropic/claude-haiku-5-5"
        assert '"intent":"CREATE"' in repaired.content.parts[0].text
        line = caplog.records[-1].getMessage()
        for part in ("session=sess-1", "finish_reason=MAX_TOKENS", "output_tokens=7",
                     "thoughts_tokens=40", "raw_length=23"):
            assert part in line
        # The original response is not mutated.
        assert cut.content.parts[0].text == '{"intent":"CREATE","rea'

    def test_a_partial_chunk_is_not_judged(self):
        assert check_router_reply(_Cb(), _response('{"intent', partial=True)) is None


class _ScriptedLlm(BaseLlm):
    model: str = "scripted"
    replies: list = []
    calls: int = 0

    async def generate_content_async(self, llm_request, stream=False) -> AsyncGenerator[LlmResponse, None]:
        text = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        yield _response(text)


async def _route(monkeypatch, replies: list[str]):
    """Run the real intent_router node with scripted replies; return (decision the
    next node received, model calls, events)."""
    llm = _ScriptedLlm(replies=replies)
    monkeypatch.setattr(intent_router, "ROUTER_MODEL", llm)
    monkeypatch.setattr(_retry_utils, "_get_retry_delay", lambda *a, **k: 0)
    seen: list = []

    def capture(ctx, node_input):
        seen.append(node_input)
        yield Event(author="capture", content=types.Content(
            role="model", parts=[types.Part(text="routed")]))

    apply_adk_compat_shims()
    svc = InMemorySessionService()
    user_id, session_id = f"u-{uuid.uuid4()}", str(uuid.uuid4())
    await svc.create_session(app_name=APP, user_id=user_id, session_id=session_id, state={})
    router = intent_router.create_intent_router()
    workflow = Workflow(name="root", edges=[
        ("START", router),
        (router, FunctionNode(func=capture, name="capture")),
    ])
    runner = Runner(agent=workflow, app_name=APP, session_service=svc)
    events = [ev async for ev in runner.run_async(
        user_id=user_id, session_id=session_id,
        new_message=types.Content(role="user", parts=[types.Part(text="short paste")]))]
    return (seen[0] if seen else None), llm.calls, events


def _mapped(decision, state=None):
    ctx = FakeCtx(state if state is not None else {"_turn_message": "short paste"}, [])
    return route_mapper(ctx, decision), ctx


@pytest.mark.asyncio
class TestRouterNode:
    async def test_cut_both_attempts_without_intent_routes_consult(self, monkeypatch, caplog):
        with caplog.at_level(logging.WARNING, logger=intent_router.logger.name):
            decision, calls, events = await _route(monkeypatch, ['{"intent', '{"intent":"'])
        assert calls == 2
        assert decision["intent"] == "CONSULT"
        assert not any(ev.error_code for ev in events if ev.author != "intent_router")
        assert any("[ROUTER] fail-open" in r.getMessage() and "raw_length=11" in r.getMessage()
                   for r in caplog.records)
        event, ctx = _mapped(decision, {"_turn_message": "short paste", "studio_source": "idea",
                                        REPLY_LANGUAGE_KEY: "Ukrainian"})
        assert event.actions.route == "CONSULT"
        # No language read: the sticky one stays, this turn names none (the path).
        assert ctx.state[REPLY_LANGUAGE_KEY] == "Ukrainian"
        assert ctx.state[TURN_LANGUAGE_KEY] == ""
        # A Post-assistant project still turns CONSULT into ASSIST.
        assert _mapped(decision, {"_turn_message": "short paste", "studio_source": "assist"}
                       )[0].actions.route == "ASSIST"

    async def test_cut_after_a_whole_intent_routes_by_it(self, monkeypatch):
        decision, calls, _ = await _route(monkeypatch, ['{"intent', '{"intent":"CREATE","rea'])
        assert calls == 2
        assert decision["intent"] == "CREATE"
        assert _mapped(decision)[0].actions.route == "CREATE"

    async def test_a_cut_then_a_valid_reply_uses_the_valid_one(self, monkeypatch):
        decision, calls, _ = await _route(monkeypatch, ['{"intent', VALID_EDIT])
        assert calls == 2
        assert decision == {"intent": "EDIT", "reason": "make it shorter",
                            "reply_language": "English", "language_quote": "", "instructed_reply_language": "",
                            "asks_to_replace_all": False,
                            "source_in_earlier_message": False, "accepts_offer": False,
                            "answers_account_question": False,
                            "resume_source_request": False, "thread_structure": False,
                            "regenerate_post_ids": [], "regenerate_quote": "", "combine_post_ids": [],
                            "photo_reread": [],
                            "text_only": False, "image_requested": False, "image_quote": "",
                            "edit_requested": False, "edit_quote": "", "edits_calendar_post": False,
                            "create_quote": "", "manage_quote": "",
                            "skill_names": []}

    async def test_a_valid_reply_is_unchanged(self, monkeypatch):
        decision, calls, _ = await _route(monkeypatch, [VALID_EDIT])
        assert calls == 1
        assert decision["intent"] == "EDIT" and decision["reason"] == "make it shorter"
