"""The ADK contract our chat depends on: every user message starts a NEW turn.

google-adk 2.4 introduced "active task scope" resumption in the node-runner path,
which mistakes our parallel-writer isolation scopes for a paused task agent and
silently replays the previous turn instead of running the new one (turn 2+ answers
nothing at all). app.agents.adk_compat disables that lookup; these tests pin the
behaviour so an ADK upgrade that breaks it fails here instead of in production.

No LLM: the graph is one FunctionNode, so this runs in milliseconds.
"""

import asyncio
import uuid

import pytest
from google.adk import Workflow
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import FunctionNode
from google.genai import types

from app.agents.adk_compat import apply_adk_compat_shims

APP = "adk_contract_test"
WRITER_SCOPE = "post0-try1"


def _message(text: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=text)])


def _build_runner(calls: list, svc: InMemorySessionService) -> Runner:
    def entry(ctx, node_input):
        calls.append({
            "invocation_id": ctx._invocation_context.invocation_id,
            "node_input": node_input,
        })
        yield Event(
            author="entry",
            content=types.Content(role="model", parts=[types.Part(text=f"ran #{len(calls)}")]),
        )

    workflow = Workflow(name="root", edges=[("START", FunctionNode(func=entry, name="entry"))])
    return Runner(agent=workflow, app_name=APP, session_service=svc)


async def _run(runner: Runner, *, user_id: str, session_id: str, text: str) -> list[Event]:
    return [
        ev
        async for ev in runner.run_async(
            user_id=user_id, session_id=session_id, new_message=_message(text)
        )
    ]


async def _append_writer_scope_event(
    svc: InMemorySessionService, user_id: str, session_id: str, invocation_id: str
) -> None:
    """Append what a parallel writer attempt leaves in the session: an event of the
    current invocation tagged with the attempt's isolation scope."""
    session = await svc.get_session(app_name=APP, user_id=user_id, session_id=session_id)
    await svc.append_event(
        session,
        Event(
            author="writer_sonnet",
            invocation_id=invocation_id,
            isolation_scope=WRITER_SCOPE,
            content=types.Content(role="model", parts=[types.Part(text='{"text": "a post"}')]),
        ),
    )


def _texts(events: list[Event]) -> list[str]:
    return [
        p.text
        for ev in events
        for p in (ev.content.parts if ev.content else [])
        if p.text
    ]


@pytest.mark.asyncio
async def test_a_writer_isolation_scope_does_not_swallow_the_next_turn():
    """A leftover writer scope (what run_writer_attempt stamps) must not make the
    next user message resume the finished turn."""
    apply_adk_compat_shims()
    svc = InMemorySessionService()
    user_id, session_id = f"u-{uuid.uuid4()}", str(uuid.uuid4())
    await svc.create_session(app_name=APP, user_id=user_id, session_id=session_id, state={})
    calls: list = []
    runner = _build_runner(calls, svc)

    turn1 = await _run(runner, user_id=user_id, session_id=session_id, text="write a post")
    assert _texts(turn1) == ["ran #1"]

    # Stamp a writer-style isolation scope, exactly as a parallel writer attempt
    # leaves behind: carried by an event of THIS turn's invocation, and never
    # closed by a finish_task FunctionResponse.
    await _append_writer_scope_event(svc, user_id, session_id, calls[0]["invocation_id"])

    turn2 = await _run(runner, user_id=user_id, session_id=session_id, text="make it shorter")

    assert _texts(turn2) == ["ran #2"], "turn 2 was swallowed by task-scope resumption"
    assert calls[0]["invocation_id"] != calls[1]["invocation_id"], "turn 2 reused turn 1's invocation"


@pytest.mark.asyncio
async def test_each_turn_receives_its_own_message_as_node_input():
    """The graph must see the CURRENT message — routing reads node_input first
    (see routing._message_from_node_input)."""
    apply_adk_compat_shims()
    svc = InMemorySessionService()
    user_id, session_id = f"u-{uuid.uuid4()}", str(uuid.uuid4())
    await svc.create_session(app_name=APP, user_id=user_id, session_id=session_id, state={})
    calls: list = []
    runner = _build_runner(calls, svc)

    await _run(runner, user_id=user_id, session_id=session_id, text="first message")
    await _append_writer_scope_event(svc, user_id, session_id, calls[0]["invocation_id"])
    await _run(runner, user_id=user_id, session_id=session_id, text="second message")

    seen = ["\n".join(
        p.text for p in (c["node_input"].parts if hasattr(c["node_input"], "parts") else [])
        if p.text
    ) for c in calls]
    assert seen == ["first message", "second message"]


@pytest.mark.asyncio
async def test_a_brief_only_writer_sends_the_model_its_brief_alone(monkeypatch):
    """ADK opens a scoped single_turn agent's request with the
    turn's user message (task mode alone swaps in the node input), so every
    parallel edit writer read "Add English, Ukrainian translations." ahead of its
    one-language brief and once wrote both. Through the real runner and content
    builder, a ``brief_only`` writer's model receives exactly its brief."""
    from typing import AsyncGenerator

    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse

    from app.agents.graph.pipeline import writers

    seen: list[list[str]] = []

    class RecordingLlm(BaseLlm):
        model: str = "recording"

        async def generate_content_async(self, llm_request, stream=False) -> AsyncGenerator[LlmResponse, None]:
            seen.append([p.text for c in llm_request.contents for p in (c.parts or []) if p.text])
            yield LlmResponse(content=types.Content(
                role="model", parts=[types.Part(text='{"text": "ok", "parts": null}')]))

    monkeypatch.setattr(writers, "get_model_for_agent", lambda slug, **_: RecordingLlm())

    async def entry(ctx, node_input):
        outs = await asyncio.gather(*[
            writers.run_writer_attempt(ctx, "x", f"BRIEF op{i}", f"edit{i}-try1", brief_only=True)
            for i in range(2)
        ])
        yield Event(author="entry", content=types.Content(
            role="model", parts=[types.Part(text=" ".join(o.text for o in outs))]))

    apply_adk_compat_shims()
    svc = InMemorySessionService()
    user_id, session_id = f"u-{uuid.uuid4()}", str(uuid.uuid4())
    await svc.create_session(app_name=APP, user_id=user_id, session_id=session_id, state={})
    workflow = Workflow(name="root", edges=[
        ("START", FunctionNode(func=entry, name="entry", rerun_on_resume=True)),
    ])
    runner = Runner(agent=workflow, app_name=APP, session_service=svc)

    turn = await _run(runner, user_id=user_id, session_id=session_id,
                      text="Add English, Ukrainian translations.")

    assert _texts(turn)[-1] == "ok ok"
    assert sorted(seen) == [["BRIEF op0"], ["BRIEF op1"]]


@pytest.mark.asyncio
async def test_a_create_writer_reads_the_users_message_ahead_of_its_brief(monkeypatch):
    """google-adk 2.15 stopped opening a scoped single_turn agent's request with
    the turn's message (single-turn user_content isolation); every create writer
    was tuned against the user's words ahead of its brief, so writers.py restores
    them. Through the real runner and content builder, a create writer's model
    receives the user's message (closed by the no-replies nudge), then its brief —
    each once."""
    from typing import AsyncGenerator

    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse

    from app.agents.graph.pipeline import writers

    seen: list[list[str]] = []

    class RecordingLlm(BaseLlm):
        model: str = "recording"

        async def generate_content_async(self, llm_request, stream=False) -> AsyncGenerator[LlmResponse, None]:
            seen.append([p.text for c in llm_request.contents for p in (c.parts or []) if p.text])
            yield LlmResponse(content=types.Content(
                role="model", parts=[types.Part(text='{"text": "ok", "parts": null}')]))

    monkeypatch.setattr(writers, "get_model_for_agent", lambda slug, **_: RecordingLlm())

    async def entry(ctx, node_input):
        outs = await asyncio.gather(*[
            writers.run_writer_attempt(ctx, "x", f"BRIEF post{i}", f"post{i}-try1")
            for i in range(2)
        ])
        yield Event(author="entry", content=types.Content(
            role="model", parts=[types.Part(text=" ".join(o.text for o in outs))]))

    apply_adk_compat_shims()
    svc = InMemorySessionService()
    user_id, session_id = f"u-{uuid.uuid4()}", str(uuid.uuid4())
    await svc.create_session(app_name=APP, user_id=user_id, session_id=session_id, state={})
    workflow = Workflow(name="root", edges=[
        ("START", FunctionNode(func=entry, name="entry", rerun_on_resume=True)),
    ])
    runner = Runner(agent=workflow, app_name=APP, session_service=svc)

    turn = await _run(runner, user_id=user_id, session_id=session_id,
                      text="A post about our launch, mention the 20% discount")

    assert _texts(turn)[-1] == "ok ok"
    assert sorted(seen) == [
        ["A post about our launch, mention the 20% discount", writers._SINGLE_TURN_NUDGE, f"BRIEF post{i}"]
        for i in range(2)
    ]
