"""Graph engine: event author filtering for FE/run_agent compatibility."""

import pytest

from app.agents.graph.workflow import is_internal_graph_author


class TestInternalAuthors:
    def test_internal_llm_authors(self):
        for author in (
            "intent_router", "post_planner",
            "edit_planner", "thread_planner", "manage_planner",
        ):
            assert is_internal_graph_author(author), author

    def test_writer_prefix(self):
        assert is_internal_graph_author("writer_sonnet")
        assert is_internal_graph_author("writer_gemini_flash_3_5")

    def test_user_facing_authors(self):
        for author in (
            "user", "root_agent", "postory_root", "consultant",
            "health_assistant", "manager",
        ):
            assert not is_internal_graph_author(author), author

    def test_function_node_names_are_not_authors(self):
        """FunctionNode events are authored by the WORKFLOW name (see the
        integration pin below), so node names must not be in the filter —
        a node name in _INTERNAL_AUTHORS would be dead config."""
        for name in ("entry", "route_mapper", "create_finalize", "thread_apply"):
            assert not is_internal_graph_author(name), name

    def test_empty(self):
        assert not is_internal_graph_author(None)
        assert not is_internal_graph_author("")


def test_canonical_metadata_and_old_module_exports_remain_identical():
    from app.agents.graph import workflow
    from app.agents.graph.pipeline import manage, planner, thread_edits
    from app.agents.shared import event_authors

    assert workflow.is_internal_graph_author is event_authors.is_internal_graph_author
    assert workflow._INTERNAL_AUTHORS is event_authors._INTERNAL_AUTHORS
    assert workflow._INTERNAL_AUTHOR_PREFIXES is event_authors._INTERNAL_AUTHOR_PREFIXES
    for module, name in [
        (planner, "POST_PLANNER_NAME"), (manage, "MANAGE_PLANNER_NAME"),
        (thread_edits, "THREAD_PLANNER_NAME"),
    ]:
        assert getattr(module, name) == getattr(event_authors, name)


def test_actual_writer_names_stay_internal():
    from app.agents.graph.pipeline.writers import _writer_name

    for slug in ["sonnet", "gemini-3.5-flash"]:
        assert is_internal_graph_author(_writer_name(slug))


# Conversational LLM agents: real Agents whose output IS the user-facing reply,
# so they must NOT be filtered as internal chatter.
_CONVERSATIONAL_AGENTS = {"consultant", "studio_reply", "health_assistant"}


def _workflow_nodes() -> dict[str, bool]:
    """{node_name: is_agent} for every distinct node across the root AND all
    nested sub-workflows (recurses into Workflow-as-node edges)."""
    from google.adk import Workflow
    from google.adk.agents import Agent

    from app.agents.graph.workflow import build_root_workflow

    nodes: dict[str, bool] = {}

    def walk(wf) -> None:
        for edge in wf.edges:
            for part in edge:
                if isinstance(part, str):
                    continue  # "START"
                candidates = part.values() if isinstance(part, dict) else [part]
                for node in candidates:
                    if isinstance(node, Workflow):
                        walk(node)  # recurse into the sub-workflow
                        continue
                    name = getattr(node, "name", None)
                    if name:
                        nodes[name] = isinstance(node, Agent)

    walk(build_root_workflow())
    return nodes


def test_workflow_authors_round_trip():
    """Every agent wired into the LIVE root workflow classifies correctly.

    This is the guard for the _INTERNAL_AUTHORS / FE event-filter contract: a new
    ``*_planner`` / ``*_router`` added to the graph but forgotten in
    _INTERNAL_AUTHORS fails here. FunctionNode events are authored by the workflow
    name, so node names must NOT be internal; conversational agents must stay
    user-facing. An unrecognized agent node fails loudly so the author
    classification can't be silently skipped."""
    nodes = _workflow_nodes()
    assert nodes, "no nodes discovered — workflow edge introspection broke"
    for name, is_agent in nodes.items():
        if not is_agent:
            assert not is_internal_graph_author(name), f"FunctionNode {name} must not be internal"
        elif name.endswith("_planner") or name.endswith("_router"):
            assert is_internal_graph_author(name), f"planner/router {name} missing from _INTERNAL_AUTHORS"
        elif name in _CONVERSATIONAL_AGENTS:
            assert not is_internal_graph_author(name), f"conversational agent {name} must stay user-facing"
        else:
            raise AssertionError(
                f"unclassified agent node {name!r}: add it to _CONVERSATIONAL_AGENTS "
                "(user-facing) or name it *_planner/*_router (internal)"
            )


def _subworkflow_names() -> set[str]:
    """Names of every nested sub-workflow reachable from the root (recursively).

    A nested Workflow stamps its FunctionNode finalize events ("Created!"/
    "Updated!"/"Removed!"/future "Scheduled!") with its OWN name, so each must be
    allow-listed in summaries.CONVERSATION_AUTHORS — and kept OUT of the
    _INTERNAL_AUTHORS deny-list — or those replies silently drop from the
    conversation tail fed to the next turn's routers/planners."""
    from google.adk import Workflow

    from app.agents.graph.workflow import build_root_workflow

    names: set[str] = set()

    def walk(wf) -> None:
        for edge in wf.edges:
            for part in edge:
                if isinstance(part, str):
                    continue  # "START"
                candidates = part.values() if isinstance(part, dict) else [part]
                for node in candidates:
                    if isinstance(node, Workflow):
                        names.add(node.name)
                        walk(node)  # recurse: a sub-workflow may nest more

    walk(build_root_workflow())
    return names


def test_subworkflow_finalize_authors_are_conversational():
    """Loud guard against silent context starvation (the one footgun Phase 3's
    per-domain nesting introduced).

    Every nested sub-workflow MUST be in summaries.CONVERSATION_AUTHORS (allow-list)
    and absent from _INTERNAL_AUTHORS (deny-list). The two lists have OPPOSITE
    polarity, and a finalize-emitting sub-workflow forgotten from CONVERSATION_AUTHORS
    drops its "Created!"/"Scheduled!" lines from the conversation tail with NO other
    test failing — a future ``tasks_wf`` added without its allow-list entry would
    pass everything and regress silently. This test turns that into a red failure."""
    from app.agents.graph.summaries import CONVERSATION_AUTHORS

    names = _subworkflow_names()
    assert names, "no nested sub-workflows discovered — workflow nesting introspection broke"
    for name in names:
        assert name in CONVERSATION_AUTHORS, (
            f"sub-workflow {name!r} is missing from summaries.CONVERSATION_AUTHORS — its "
            "FunctionNode finalize messages would silently drop from the conversation tail"
        )
        assert not is_internal_graph_author(name), (
            f"sub-workflow {name!r} is in the _INTERNAL_AUTHORS deny-list — its finalize "
            "messages would be hidden from chat instead of shown to the user"
        )


@pytest.mark.asyncio
async def test_function_node_events_are_authored_by_workflow_name():
    """Pin the ADK behavior the author filter relies on: a FunctionNode's
    message event arrives authored as the workflow name, NOT the node name.
    If this ever changes, is_internal_graph_author and the FE message
    parsing both need revisiting."""
    from google.adk import Workflow
    from google.adk.events import Event
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.adk.workflow import FunctionNode
    from google.genai import types

    def _reply(ctx, node_input):
        return Event(message="Created!")

    wf = Workflow(
        name="pin_root",
        edges=[("START", FunctionNode(func=_reply, name="finalize_like"))],
    )
    service = InMemorySessionService()
    await service.create_session(app_name="pin", user_id="u1", session_id="s1")
    runner = Runner(agent=wf, app_name="pin", session_service=service)

    message_authors = []
    async for event in runner.run_async(
        user_id="u1",
        session_id="s1",
        new_message=types.Content(role="user", parts=[types.Part(text="hi")]),
    ):
        if event.content and event.content.parts and any(
            getattr(p, "text", None) for p in event.content.parts
        ):
            message_authors.append(event.author)

    assert "pin_root" in message_authors
    assert "finalize_like" not in message_authors


@pytest.mark.asyncio
async def test_nested_subworkflow_function_node_authored_by_child_name():
    """A NESTED sub-workflow's FunctionNode message event is authored by the
    CHILD workflow name, not the root — this is exactly why CONVERSATION_AUTHORS
    must include "posts_wf"/"assistant_wf" (the Phase 3 author-namespace fix)."""
    from google.adk import Workflow
    from google.adk.events import Event
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.adk.workflow import FunctionNode
    from google.genai import types

    def _reply(ctx, node_input):
        return Event(message="Created!")

    child = Workflow(name="posts_wf", edges=[("START", FunctionNode(func=_reply, name="finalize_like"))])
    root = Workflow(name="postory_root", edges=[("START", child)])
    service = InMemorySessionService()
    await service.create_session(app_name="pinn", user_id="u1", session_id="s1")
    runner = Runner(agent=root, app_name="pinn", session_service=service)

    authors = []
    async for event in runner.run_async(
        user_id="u1",
        session_id="s1",
        new_message=types.Content(role="user", parts=[types.Part(text="hi")]),
    ):
        if event.content and event.content.parts and any(
            getattr(p, "text", None) for p in event.content.parts
        ):
            authors.append(event.author)

    assert "posts_wf" in authors  # child name, in CONVERSATION_AUTHORS
    assert "postory_root" not in authors


def test_state_event_author_matches_live_root_workflow():
    """adk_session stamps manual state-delta events with the root workflow's
    name (kept as a literal there to avoid a circular import) — this pins the
    literal to the real graph so a root rename can't silently drift."""
    from app.agents.graph.workflow import build_root_workflow
    from app.services.adk_session import STATE_EVENT_AUTHOR

    assert STATE_EVENT_AUTHOR == build_root_workflow().name
