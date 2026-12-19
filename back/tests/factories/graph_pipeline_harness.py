"""Harness for driving the REAL chat graph end to end with only the LLM faked.

`build_root_workflow()` is built for real and driven by a real
`google.adk.runners.Runner` over an `InMemorySessionService`. The only things
replaced are the five single_turn LLM agents (intent_router / `*_planner` /
consultant) and `run_writer_attempt` — everything between them (domain routing,
the turn-message stash, the link/edit/thread/manage context nodes,
`normalize_plan`, dispatch fan-out, `post_core` state mutations, finalize
wording, `_noop` billing, ADK event authorship) executes exactly as in
production.

`agent_stub` is the load-bearing piece. It replaces an LLM agent with a nested
`Workflow` **named after that agent**, not with a bare `FunctionNode`: ADK
authors a FunctionNode's events with the *workflow* name, so only this shape
reproduces the real authorship — `intent_router` / `post_planner` events
carrying raw plan JSON — that `is_internal_graph_author` has to keep out of the
chat. A bare FunctionNode stub would make that filter untestable.

Used by `tests/test_graph_pipeline_integration.py` and
`tests/test_graph_pipeline_branches.py`. Import the fixtures into a test module
to activate them::

    from tests.factories.graph_pipeline_harness import graph_env  # noqa: F401
    from tests.support.fakes.redis import fake_redis  # noqa: F401
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

import pytest
from google.adk import Workflow
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.workflow import FunctionNode
from google.genai import types

from app.agents import model_config
from app.agents.graph.pipeline import dispatch, edits, post_runs
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.progress import parse_progress_marker
from app.agents.graph.workflow import build_root_workflow, is_internal_graph_author
from app.services import adk_session, agent_runner, agent_runner_cache
from tests.support.fakes.graph import WRITER_SLOT_POSTS, writer_slot

__all__ = [
    "APP",
    "agent_stub",
    "all_text",
    "drive",
    "graph_env",
    "graph_state",
    "inmemory_adk",
    "make_post",
    "messages",
    "pending_posts",
    "reply",
    "run_turn",
    "seed_models",
    "stub_writer",
]

APP = "graph-it"
MODELS = {"sonnet": {"provider": "google", "api_name": "gemini-test"}}


def seed_models() -> None:
    """Point the model registry at a fake row so nothing reaches `ai_models`."""
    model_config._model_configs = dict(MODELS)
    model_config._configs_loaded = True


@pytest.fixture(autouse=True)
def graph_env(fake_redis, monkeypatch):
    """Fake Redis + a seeded model registry, and no stubbed Runner outlives a test.

    `agent_runner` keeps the graphs built from the (stubbed)
    agent factories across tasks, so they are reset on the way in AND out — a leaked one
    would serve another test's graph.
    """
    monkeypatch.setattr(model_config, "_model_configs", dict(MODELS))
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    agent_runner.reset_graphs()
    seed_models()
    yield
    agent_runner.reset_graphs()


@pytest.fixture()
def inmemory_adk(monkeypatch):
    """Swap the ADK session service for an in-memory one in BOTH namespaces.

    `agent_runner` imports `get_session_service` by name, so patching only
    `adk_session` would leave the runner talking to the real Postgres-backed
    service; `update_session_state` (the post-run merge write) resolves through
    `adk_session`. Hence both. The turn's acting user (its preview flags, a DB read)
    is "none read": public networks only, with no DB session these tests never asked for.
    """
    service = InMemorySessionService()
    monkeypatch.setattr(adk_session, "get_session_service", lambda: service)
    monkeypatch.setattr(agent_runner, "get_session_service", lambda: service)
    monkeypatch.setattr(agent_runner_cache, "get_session_service", lambda: service)
    monkeypatch.setattr(agent_runner, "_turn_user", lambda user_id: None)
    return service


def graph_state(**overrides: Any) -> dict[str, Any]:
    """The canonical chat session state a turn starts from."""
    state = {
        "surface": "posts",
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
        "models": {"slug": "sonnet"},
        "_session_id": f"t-{uuid.uuid4().hex[:8]}",
    }
    state.update(overrides)
    return state


def make_post(
    post_id: str = "p1",
    text: str = "hello world",
    parts: Optional[list[str]] = None,
    **extra: Any,
) -> dict[str, Any]:
    """A session post dict in the exact shape `persist_new_post` produces."""
    return {
        "id": post_id,
        "post": parts[0] if parts else text,
        "parts": parts,
        "is_thread": parts is not None,
        "created_at": "2026-07-01T00:00:00+00:00",
        "updated_at": "2026-07-01T00:00:00+00:00",
        "archived_at": None,
        "model": "sonnet",
        **extra,
    }


def agent_stub(name: str, payload: Any, seen: Optional[list] = None):
    """Factory replacing an LLM agent with a same-named nested Workflow.

    Emits the payload twice, the way a real single_turn agent does: once as a
    text event (the model's raw reply, authored by the agent name) and once as
    the node output the next node consumes. `payload` may be a callable taking
    `(ctx, node_input)` so one stub can answer differently per turn; `seen`
    collects the node input each call received.
    """

    async def _fn(ctx, node_input):
        if seen is not None:
            seen.append(node_input)
        out = payload(ctx, node_input) if callable(payload) else payload
        yield Event(message=out if isinstance(out, str) else json.dumps(out))
        yield Event(output=out)

    node = FunctionNode(func=_fn, name=f"{name}_stub")
    return lambda *a, **kw: Workflow(name=name, edges=[("START", node)])


def stub_writer(
    monkeypatch, *responses: Any, per_slot: bool = False
) -> list[dict[str, Any]]:
    """Replace `run_writer_attempt` in BOTH fan-out loops; return the call log.

    Responses are consumed in call order and the last one repeats, so retry and
    exhaustion flows need no padding. An `Exception` instance is raised instead
    of returned. With no responses the writer always succeeds.

    `per_slot=True` ignores `responses` and answers each writer SLOT (the
    `post<i>` half of `run_id`) with its own post from `WRITER_SLOT_POSTS`.
    `dispatch.BatchGuard` sends an option that reprints a sibling back for a
    re-roll, so a fixture answering every parallel writer with the same canned
    text spends extra writer runs — even a test that does not care WHAT the
    writers said has to make them differ, or the call count stops matching the
    post count.
    """
    calls: list[dict[str, Any]] = []
    script = list(responses) or [WriterOutput(text="written post", parts=None)]

    async def _run(ctx, slug, brief, run_id, *, brief_only=False):
        calls.append({"slug": slug, "brief": brief, "run_id": run_id, "brief_only": brief_only})
        if per_slot:
            slot = writer_slot(run_id) % len(WRITER_SLOT_POSTS)
            return WriterOutput(text=WRITER_SLOT_POSTS[slot], parts=None)
        item = script[min(len(calls) - 1, len(script) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item

    # post_runs, not dispatch: the per-post writer loop moved there, and it
    # resolves `run_writer_attempt` through its OWN globals.
    for module in (post_runs, edits):
        monkeypatch.setattr(module, "run_writer_attempt", _run)
    return calls


async def drive(state: dict[str, Any], message: str) -> tuple[list, dict[str, Any]]:
    """Run the real root workflow for one turn; return (events, final state)."""
    service = InMemorySessionService()
    sid = state["_session_id"]
    await service.create_session(app_name=APP, user_id="u1", session_id=sid, state=state)
    runner = Runner(agent=build_root_workflow(), app_name=APP, session_service=service)
    events = [
        ev
        async for ev in runner.run_async(
            user_id="u1",
            session_id=sid,
            new_message=types.Content(role="user", parts=[types.Part(text=message)]),
        )
    ]
    final = await service.get_session(app_name=APP, user_id="u1", session_id=sid)
    return events, final.state


async def run_turn(user_id, session_id: str, text: str) -> dict[str, Any]:
    """One `run_agent` turn. The kept graphs are reset so stubs take effect."""
    agent_runner.reset_graphs()
    seed_models()
    return await agent_runner.run_agent(session_id, user_id, text)


def _event_texts(event) -> list[str]:
    parts = event.content.parts if event.content and event.content.parts else []
    return [p.text for p in parts if getattr(p, "text", None)]


def messages(events) -> list[str]:
    """Every user-facing text event, in order — internal chatter and chips excluded."""
    return [
        text
        for ev in events
        if not is_internal_graph_author(ev.author)
        for text in _event_texts(ev)
        if not parse_progress_marker(text)
    ]


def all_text(events) -> str:
    """Every text in the stream, including internal node chatter."""
    return "\n".join(t for ev in events for t in _event_texts(ev))


def reply(events) -> str:
    """The turn's last user-facing message — what the chat actually shows."""
    return messages(events)[-1]


def pending_posts(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Posts staged by this run for the post-run merge (`_pending_post:<id>`)."""
    return [v for k, v in state.items() if k.startswith("_pending_post:") and v]
