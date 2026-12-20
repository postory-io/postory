"""Agent v2: the gate, the graph's wiring, its authors and its memory.

The memory tests run the real v2 root graph through ADK's Runner on an in-memory session with a
scripted model in place of Hydrogen (no model call): what reaches the model on a later turn is
what ADK's chat mode gives it from the session.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import AsyncGenerator

import pytest
from google.adk import Workflow
from google.adk.agents import Agent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph.agent_v2 import nodes as v2_nodes
from app.agents.graph.agent_v2 import workflow as v2_workflow
from app.agents.graph.agent_v2.model import AnsweringLlm
from app.agents.graph.summaries import CONVERSATION_AUTHORS, build_conversation_tail
from app.agents.shared.event_authors import is_internal_graph_author
from app.services import agent_runner
from app.services.networks.registry import acting_for
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.unit

ADMIN = SimpleNamespace(id=uuid.uuid4(), is_admin=True, is_app_reviewer=False)
USER = SimpleNamespace(id=uuid.uuid4(), is_admin=False, is_app_reviewer=False)


# --- the gate -------------------------------------------------------------------------------- #
@pytest.mark.parametrize("who, source, flag, v2", [
    (ADMIN, "agent", True, True),
    (USER, "agent", True, True),      # every user
    (None, "agent", True, False),     # the user not read: no preview, no v2
    (ADMIN, "assist", True, False),   # another surface
    (ADMIN, "idea", True, False),     # an AI app's (MCP) chat
    (ADMIN, None, True, False),
    (ADMIN, "agent", False, False),   # the kill switch
])
def test_v2_runs_for_a_home_chat_with_the_flag_on(monkeypatch, who, source, flag, v2):
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", flag)
    with acting_for(who):
        assert agent_runner.agent_v2_turn({"studio_source": source}) is v2


def test_the_flag_is_on_everywhere_and_turns_off():
    from app.config import Settings

    assert Settings(environment="development", debug=True).agent_v2_enabled is True
    assert Settings(environment="development", debug=True, agent_v2_enabled=False).agent_v2_enabled is False


class _Runner:
    """Answers the turn with one chat_agent reply on Hydrogen's route."""

    async def run_async(self, **kwargs):
        from google.adk.events import Event

        yield Event(author="chat_agent", content=types.Content(role="model", parts=[types.Part(text="Hi!")]),
                    custom_metadata={"llm_route": "openrouter/google/gemini-4-hydrogen"})


class _Sessions:
    def __init__(self, state):
        self.state = state

    async def get_session(self, **kwargs):
        return SimpleNamespace(state=self.state)


@pytest.mark.parametrize("admin, source, v2", [(True, "agent", True), (False, "agent", True), (True, "idea", False)])
async def test_run_agent_asks_for_the_v2_runner_only_through_the_gate(monkeypatch, fake_redis, admin, source, v2):
    asked: list[dict] = []

    def get_runner(consultant_slug=None, consultant_picked=True, **kwargs):
        asked.append(kwargs)
        return _Runner()

    async def update(*a, **kw):
        return None

    async def rows_fresh():  # the model rows are the graph's; get_runner is faked here
        return None

    monkeypatch.setattr(agent_runner, "refresh_model_configs", rows_fresh)
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", True)
    monkeypatch.setattr(agent_runner, "get_runner", get_runner)
    monkeypatch.setattr(agent_runner, "get_session_service", lambda: _Sessions({"studio_source": source}))
    monkeypatch.setattr(agent_runner, "update_session_state", update)
    monkeypatch.setattr(agent_runner, "_turn_user", lambda user_id: ADMIN if admin else USER)
    result = await agent_runner.run_agent("s-v2", ADMIN.id, "hi")
    assert asked == ([{"agent_v2": True}] if v2 else [{}])
    # The request row names the model that answered on v2; today's graph keeps the session's.
    assert result.get("answered_model") == ("google/gemini-4-hydrogen" if v2 else None)


def test_a_v2_turn_a_writer_answered_names_the_writers_row(monkeypatch):
    from app.services import agent_turn_model

    hydrogen = "openrouter/google/gemini-4-hydrogen"
    rows = {"anthropic/claude-sonnet-5-5": "sonnet"}
    monkeypatch.setattr(agent_turn_model, "answered_slug", lambda route, asked: rows.get(route))
    # The writer ran on another slug than the session's, or the session has none: its row still wins.
    assert agent_runner.v2_answered_model({"writer_sonnet": "anthropic/claude-sonnet-5-5"}, hydrogen, None) == "sonnet"
    assert agent_runner.v2_answered_model({"writer_sonnet": "anthropic/claude-sonnet-5-5"}, hydrogen, "gpt-6") == "sonnet"
    # A route no row holds: the writer node's own slug, never the agent's model.
    assert agent_runner.v2_answered_model({"writer_sonnet": "unknown/route"}, hydrogen, None) == "sonnet"
    assert agent_runner.v2_answered_model(None, hydrogen, "sonnet") == "google/gemini-4-hydrogen"
    assert agent_runner.v2_answered_model(None, None, "sonnet") is None


def test_the_kept_graphs_never_serve_v2_to_todays_turn_and_back(monkeypatch):
    built: list[bool] = []

    def build(consultant_slug=None, consultant_picked=True, agent_v2=False):
        built.append(agent_v2)
        return SimpleNamespace(v2=agent_v2)

    monkeypatch.setattr("app.agents.graph.build_root_workflow", build)
    monkeypatch.setattr("app.services.agent_runner_cache.model_configs_snapshot", lambda: {"rows": {}})  # The cache moved
    agent_runner.reset_graphs()
    try:
        assert agent_runner._get_workflow(None, False, True).v2 is True
        assert agent_runner._get_workflow(None, False, False).v2 is False
        assert agent_runner._get_workflow(None, False, True).v2 is True  # kept, not rebuilt
        assert built == [True, False]
    finally:
        agent_runner.reset_graphs()


# --- the wiring ------------------------------------------------------------------------------ #
def _nodes(wf, out=None) -> dict:
    """{name: node} of every node under ``wf`` (nested workflows too)."""
    out = {} if out is None else out
    for edge in wf.edges:
        for part in edge:
            if isinstance(part, str):
                continue
            for node in (part.values() if isinstance(part, dict) else [part]):
                out[node.name] = node
                if isinstance(node, Workflow):
                    _nodes(node, out)
    return out


def _routes(wf, source: str) -> dict:
    for edge in wf.edges:
        if getattr(edge[0], "name", None) == source and isinstance(edge[1], dict):
            return {route: node.name for route, node in edge[1].items()}
    raise AssertionError(f"no routed edge from {source}")


def test_the_root_nests_agent_wf_for_v2_and_posts_wf_otherwise():
    from app.agents.graph.workflow import build_root_workflow

    assert _routes(build_root_workflow(agent_v2=True), "domain_entry") == {"POSTS": "agent_wf"}
    assert _routes(build_root_workflow(), "domain_entry") == {"POSTS": "posts_wf"}


def test_agent_wf_routes_each_button_to_todays_node_and_the_rest_to_the_agent():
    wf = v2_workflow.build_agent_workflow()
    assert _routes(wf, "agent_entry") == {
        "AGENT": "agent_source", "ARCHIVE_POSTS": "archive_posts", "PUBLISH_CONFIRMED": "publish_confirmed",
        "REPLY_SEND": "reply_send", "SCHEDULE": "schedule_context", "IMAGE_RUN": "image_run",
        "FORMAT": "format_post", "HELD_RUN": "executor",  # a held card's Approve (click_gate)
    }
    # A button's plan is built in code: no planner in v2.
    assert _routes(wf, "schedule_context") == {"APPLY": "schedule_apply"} and "schedule_planner" not in _nodes(wf)
    chain = [(e[0].name, e[1].name) for e in wf.edges if not isinstance(e[0], str) and not isinstance(e[1], dict)]
    assert ("agent_chat", "executor") in chain and ("executor", "agent_done") in chain
    assert _nodes(wf)["executor"].rerun_on_resume is True
    nodes = _nodes(wf)
    assert "intent_router" not in nodes and "consultant" not in nodes


def test_chat_agent_is_hydrogen_low_in_chat_mode_with_the_read_tools():
    agent = _nodes(v2_workflow.build_agent_workflow())["chat_agent"]
    assert isinstance(agent, Agent) and agent.mode == "chat"
    assert agent.model.model == "openrouter/google/gemini-4-hydrogen"
    assert agent.model._additional_args["extra_body"]["reasoning"]["effort"] == "low"
    assert isinstance(agent.model, AnsweringLlm) and agent.model._failover_enabled is False
    assert agent.model._additional_args["max_tokens"] and agent.model._additional_args["cache_control_injection_points"]
    names = [getattr(t, "__name__", getattr(t, "name", "")) for t in agent.tools]
    assert "hand_off_to_writer" not in names
    assert names[-16:] == ["find_calendar_posts", "look_at_photo", "watch_video", "read_document", "read_link", "get_post_setup", "get_my_settings",
                           "get_postory_help", "get_connect_link", "search_mentions", "get_my_replies",
                           "get_account_data", "use_skill", "use_connector", "apply_actions", ""]
    assert type(agent.tools[-1]).__name__ == "ToolConnectorsToolset"  # the turn's connector tools
    assert "refresh_channel" not in names  # a refresh is the data action, priced first
    # An accepted batch ends the turn before the per-turn block is built for a follow-up call (S3).
    from app.agents.graph.agent_v2.apply_tool import skip_reply_after_actions

    assert agent.before_model_callback[0] is skip_reply_after_actions
    assert {"web_search", "get_my_posts", "get_calendar", "get_free_slots", "propose_replies"} <= set(names)


def test_every_v2_author_is_conversational_and_no_v2_node_is_internal():
    nodes = _nodes(v2_workflow.build_agent_workflow())
    for name in ("chat_agent", "agent_wf", "agent_chat"):
        assert name in CONVERSATION_AUTHORS and not is_internal_graph_author(name)
    for name, node in nodes.items():
        if isinstance(node, Workflow) or not isinstance(node, Agent):
            assert not is_internal_graph_author(name), name
        elif name != "chat_agent":
            assert name.endswith("_planner") and is_internal_graph_author(name), name


def test_the_v2_root_keeps_the_state_event_author():
    from app.agents.graph.workflow import build_root_workflow
    from app.services.adk_session import STATE_EVENT_AUTHOR

    assert build_root_workflow(agent_v2=True).name == STATE_EVENT_AUTHOR


# --- agent_entry ----------------------------------------------------------------------------- #
@pytest.fixture
def no_board_read(monkeypatch):
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": [], "drafts": {}})


async def test_a_publish_click_takes_todays_branch_with_no_model(monkeypatch, no_board_read):
    from app.agents.shared.constants import PUBLISH_NOW_INTENT, TURN_INTENT_KEY
    from tests.support.fakes.graph import FakeCtx

    ctx = FakeCtx({TURN_INTENT_KEY: PUBLISH_NOW_INTENT, "posts": []})
    events = [e async for e in v2_nodes.agent_entry_node(ctx, None)]
    assert [e.actions.route for e in events] == ["PUBLISH_CONFIRMED"]


async def test_a_typed_turn_goes_to_the_agent_with_a_scoped_chip(monkeypatch, no_board_read):
    from tests.support.fakes.graph import FakeCtx

    monkeypatch.setattr(v2_nodes, "start_account_language", lambda ctx: None)
    events = [e async for e in v2_nodes.agent_entry_node(FakeCtx({"posts": [], "_turn_message": "hi"}), None)]
    assert events[0].content.parts[0].text == "[progress:chat_agent]"
    assert events[0].isolation_scope == v2_nodes.PROGRESS_SCOPE
    assert events[-1].actions.route == "AGENT"


# --- memory: the chat as the model gets it --------------------------------------------------- #
LONG_REPLY = "Five ideas: " + " ".join(f"idea-{n} {'x' * 380}" for n in range(1, 6))  # ~2,000 chars


class _Scripted(BaseLlm):
    """Replies in turn order; records each request's contents as (role, texts)."""

    model: str = "scripted"
    replies: list = []
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False) -> AsyncGenerator[LlmResponse, None]:
        self.seen.append([(c.role, [p.text for p in c.parts or [] if p.text]) for c in llm_request.contents])
        text = self.replies[min(len(self.seen) - 1, len(self.replies) - 1)]
        if isinstance(text, Exception):
            raise text
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


@pytest.fixture
def v2_graph(monkeypatch, no_board_read):
    """The real v2 root, its model scripted and every read a turn's sources make stubbed; ADK
    patched as every Runner of ours is (``adk_compat``, applied by ``get_runner``)."""
    from app.agents.adk_compat import apply_adk_compat_shims

    apply_adk_compat_shims()
    model = _Scripted(replies=[LONG_REPLY] + [f"reply {n}" for n in range(2, 20)], seen=[])
    monkeypatch.setattr(v2_workflow, "chat_model", lambda effort: model)
    monkeypatch.setattr(v2_workflow, "with_last_message_cache", lambda m: m)
    monkeypatch.setattr(v2_workflow, "chat_agent_instruction", lambda ctx: "PER-TURN BLOCK")
    monkeypatch.setattr(v2_nodes, "start_account_language", lambda ctx: None)
    monkeypatch.setattr("app.agents.graph.routing.refresh_connected_accounts", lambda state: None)

    from app.agents.graph.workflow import build_root_workflow

    return model, build_root_workflow(agent_v2=True)


async def _chat(root, messages: list[str]) -> InMemorySessionService:
    service = InMemorySessionService()
    await service.create_session(app_name="v2", user_id="u1", session_id="s1",
                                 state={"studio_source": "agent", "posts": [], "_session_id": "s1"})
    for message in messages:
        runner = Runner(agent=root, app_name="v2", session_service=service)
        async for _event in runner.run_async(user_id="u1", session_id="s1",
                                             new_message=types.Content(role="user", parts=[types.Part(text=message)])):
            pass
    return service


async def test_a_long_reply_reaches_the_next_turn_whole_and_ten_turns_later(v2_graph):
    model, root = v2_graph
    turns = ["give me 5 ideas", "tell me more about the second"] + [f"turn {n}" for n in range(3, 12)] + [
        "what was the third idea?"]
    await _chat(root, turns)

    second, last = model.seen[1], model.seen[-1]
    for request in (second, last):
        texts = [t for _role, parts in request for t in parts]
        assert LONG_REPLY in texts                     # the 2,000-char reply, whole
        assert "give me 5 ideas" in texts              # the first message, 11 turns back
        assert not any("[progress:" in t for t in texts)  # chips never reach the model
    # Oldest first, the newest message last but the per-turn block anchored before it.
    flat = [t for _role, parts in last for t in parts]
    assert flat.index("give me 5 ideas") < flat.index(LONG_REPLY) < flat.index("what was the third idea?")
    assert "PER-TURN BLOCK" in flat[-2] and flat[-1] == "what was the third idea?"
    # Each earlier turn once, as the user and the agent wrote it.
    assert [r for r, _p in last[:-2]] == ["user", "model"] * 11


async def test_todays_tail_reads_v2_replies_too(v2_graph):
    """A chat later read by today's readers (the summaries tail) keeps v2's replies."""
    _model, root = v2_graph
    service = await _chat(root, ["give me 5 ideas", "thanks"])
    session = await service.get_session(app_name="v2", user_id="u1", session_id="s1")
    tail = build_conversation_tail(session)
    assert "Assistant: Five ideas:" in tail and "Assistant: reply 2" in tail



def _reply(*parts, **extra):
    return LlmResponse(content=types.Content(role="model", parts=list(parts)), **extra)


async def _ask(monkeypatch, *answers):
    """AnsweringLlm over a route that gives ``answers`` in turn; what it yields and how many calls."""
    from app.agents.retrying_llm import RetryingLiteLlm

    calls = []

    async def route(self, request, stream=False):
        calls.append(request)
        yield answers[len(calls) - 1]

    monkeypatch.setattr(RetryingLiteLlm, "generate_content_async", route)
    llm = v2_workflow.chat_model("low")
    from google.adk.models.llm_request import LlmRequest

    out = [r async for r in llm.generate_content_async(LlmRequest())]
    return out, calls


async def test_an_empty_answer_is_asked_once_more(monkeypatch):
    good = _reply(types.Part(text="Hi!"))
    out, calls = await _ask(monkeypatch, _reply(), good)
    assert out == [good] and len(calls) == 2


async def test_reasoning_alone_is_empty_but_a_tool_call_answers(monkeypatch):
    call = _reply(types.Part(function_call=types.FunctionCall(name="get_calendar", args={})))
    out, calls = await _ask(monkeypatch, _reply(types.Part(text="thinking", thought=True)), call)
    assert out == [call] and len(calls) == 2
    out, calls = await _ask(monkeypatch, call)
    assert out == [call] and len(calls) == 1


async def test_an_answer_copying_the_history_is_asked_again_told_to_call_the_tool(monkeypatch):
    """Walk: 4 of 27 turns answered "[I called apply_actions with {...}]" as text, no call made."""
    from app.agents.graph.agent_v2.model import COPIED_HISTORY_NOTE, EmptyModelAnswer

    copied = _reply(types.Part(text='[I called apply_actions with {"actions": [...]}]'))
    call = _reply(types.Part(function_call=types.FunctionCall(name="apply_actions", args={})))
    out, calls = await _ask(monkeypatch, copied, call)
    assert out == [call] and len(calls) == 2
    assert calls[1].contents[-1].parts[0].text == COPIED_HISTORY_NOTE
    note = _reply(types.Part(text="(Postory data from an earlier turn, not a message: get_calendar returned {})"))
    with pytest.raises(EmptyModelAnswer):
        await _ask(monkeypatch, copied, note)
    plain = _reply(types.Part(text="Post 1 is set for tomorrow [9:00]."))
    assert (await _ask(monkeypatch, plain))[0] == [plain]


async def test_two_empty_answers_fail_the_turn(monkeypatch):
    from app.agents.graph.agent_v2.model import EmptyModelAnswer

    with pytest.raises(EmptyModelAnswer):
        await _ask(monkeypatch, _reply(), _reply(types.Part(text="  ")))


async def test_two_empty_answers_on_the_users_ollama_say_their_model_could_not_run_the_agent(monkeypatch):
    """Final qa: qwen3:0.6b copied the history twice and the user read the generic error. On their own
    Ollama server the turn fails with the line that says to turn on a larger model."""
    from app.services.llm import local_ai
    from app.services.llm.local_ai_errors import NO_ANSWER, SubscriptionError

    monkeypatch.setattr(local_ai, "act_engine", lambda *a, **k: "ollama")
    with pytest.raises(SubscriptionError) as raised:
        await _ask(monkeypatch, _reply(), _reply(types.Part(text="  ")))
    assert raised.value.provider == "ollama" and raised.value.code == NO_ANSWER
    assert "larger one" in raised.value.user_message


async def test_an_empty_answer_on_the_users_ollama_is_asked_again_told_the_listed_tools(monkeypatch):
    """qwen3:14b called ``create`` (an apply_actions kind) as a tool; Ollama dropped the call and
    sent an empty answer, and the same request asked again got the same. Its second ask names apply_actions."""
    from app.agents.graph.agent_v2.model import UNLISTED_TOOL_NOTE
    from app.services.llm import local_ai

    monkeypatch.setattr(local_ai, "act_engine", lambda *a, **k: "ollama")
    call = _reply(types.Part(function_call=types.FunctionCall(name="apply_actions", args={})))
    out, calls = await _ask(monkeypatch, _reply(), call)
    assert out == [call] and len(calls) == 2
    assert calls[1].contents[-1].parts[0].text == UNLISTED_TOOL_NOTE and "apply_actions" in UNLISTED_TOOL_NOTE


async def test_an_empty_answer_off_ollama_is_asked_again_unchanged(monkeypatch):
    good = _reply(types.Part(text="Hi!"))
    out, calls = await _ask(monkeypatch, _reply(), good)
    assert out == [good] and not calls[1].contents


# --- a failed turn (B1 qa round 1) ------------------------------------------------------------ #
def _event(author, text="", invocation="i1", scope=None, thought=False):
    parts = [types.Part(text=text, thought=thought)] if text else []
    return SimpleNamespace(author=author, invocation_id=invocation, isolation_scope=scope,
                           content=types.Content(role="user" if author == "user" else "model", parts=parts))


def test_a_message_whose_turn_failed_is_named_unanswered_and_the_agent_told_it_moved_on():
    from app.agents.graph.agent_v2.nodes import PREV_UNANSWERED_KEY, previous_turn_unanswered
    from app.agents.graph.agent_v2.prompt import UNANSWERED_LINE, unanswered_line

    failed = SimpleNamespace(events=[
        _event("user", "hi"), _event("chat_agent", "Hello!"),
        _event("user", "write about LinkedIn", "i2"), _event("agent_wf", "[progress:chat_agent]", "i2", "agent_v2_progress"),
        _event("chat_agent", "", "i2"), _event("chat_agent", "thinking", "i2", thought=True),
        _event("user", "what is planned?", "i3"),
    ])
    assert previous_turn_unanswered(failed, "i3")
    answered = SimpleNamespace(events=[*failed.events[:2], _event("user", "what is planned?", "i3")])
    assert not previous_turn_unanswered(answered, "i3")
    assert not previous_turn_unanswered(SimpleNamespace(events=[_event("user", "hi", "i3")]), "i3")
    assert unanswered_line({PREV_UNANSWERED_KEY: True}) == UNANSWERED_LINE
    assert unanswered_line({PREV_UNANSWERED_KEY: False}) == ""


async def test_after_a_failed_turn_the_agent_is_told_the_user_moved_on(v2_graph, monkeypatch):
    """The failed turn's message stays in the chat; the next turn's block says it got no reply,
    before the newest message (qa: the next turn answered the failed question first)."""
    from app.agents.graph.agent_v2.model import EmptyModelAnswer
    from app.agents.graph.agent_v2.prompt import UNANSWERED_LINE, unanswered_line

    model, root = v2_graph
    model.replies = ["Hello!", EmptyModelAnswer("nothing"), "Here is the plan."]
    monkeypatch.setattr(v2_workflow, "chat_agent_instruction", lambda ctx: unanswered_line(ctx.state) + "BLOCK")
    root = __import__("app.agents.graph.workflow", fromlist=["x"]).build_root_workflow(agent_v2=True)
    service = await _chat(root, ["hi"])
    with pytest.raises(EmptyModelAnswer):
        await _chat_more(service, root, "write a LinkedIn post about the launch")
    await _chat_more(service, root, "what is planned this week?")

    failed, after = model.seen[1], model.seen[2]
    assert not any(UNANSWERED_LINE in t for _r, parts in failed for t in parts)
    flat = [t for _r, parts in after for t in parts]
    # ADK anchors the block before the turn's run of user messages: the failed one stays in the
    # chat right after it, the newest last.
    assert UNANSWERED_LINE in flat[-3]
    assert flat[-2:] == ["write a LinkedIn post about the launch", "what is planned this week?"]


async def _chat_more(service, root, message: str) -> None:
    runner = Runner(agent=root, app_name="v2", session_service=service)
    async for _event in runner.run_async(user_id="u1", session_id="s1",
                                         new_message=types.Content(role="user", parts=[types.Part(text=message)])):
        pass
