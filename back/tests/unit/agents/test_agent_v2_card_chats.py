"""A card's chat past its first turn is agent v2's.

The runner's gate by the chat's source and its turn index, the turn's mode for the graph's
source gates (``state_helpers.AGENT_V2_TURN_KEY``), and the history bridge: today's graph's
router and planner output out of chat_agent's request (``agent_v2/legacy_history.py``).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from google.adk.events import Event
from google.adk.flows.llm_flows.context._contents import _get_contents
from google.adk.models.llm_request import LlmRequest
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph.agent_v2 import workflow as v2_workflow
from app.agents.graph.agent_v2.legacy_history import drop_graph_plumbing, is_graph_plumbing
from app.agents.shared.state_helpers import AGENT_V2_TURN_KEY, allows_research, get_studio_source, is_assist_source
from app.services import agent_runner
from app.services.networks.registry import acting_for
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_agent_v2_graph import _Runner, no_board_read, v2_graph  # noqa: F401  (fixtures)

#: The chat's graph runs on a catalogue row.
pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("model_rows")]

USER = SimpleNamespace(id=uuid.uuid4(), is_admin=False, is_app_reviewer=False)


# --- the gate -------------------------------------------------------------------------------- #
@pytest.mark.parametrize("source, earlier, flag, v2", [
    ("idea", False, True, False),    # the card's (an AI app's) generation: today's graph
    ("idea", True, True, True),      # every later turn: the one agent
    ("link", False, True, False),    # a feed item's or a link card's first turn
    ("link", True, True, True),
    ("draft", False, True, False),   # Customize's first turn
    ("draft", True, True, True),
    ("agent", False, True, True),    # a Home chat, every turn
    ("assist", True, True, False),   # the Post assistant keeps today's graph
    (None, True, True, False),       # a chat from before the Studio cards
    ("idea", True, False, False),    # the kill switch
])
def test_a_cards_chat_is_v2s_past_its_first_turn(monkeypatch, source, earlier, flag, v2):
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", flag)
    with acting_for(USER):
        assert agent_runner.agent_v2_turn({"studio_source": source}, earlier) is v2
    with acting_for(None):
        assert agent_runner.agent_v2_turn({"studio_source": source}, earlier) is False


def test_the_gate_reads_the_chats_own_source_never_the_turns_mode(monkeypatch):
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", True)
    with acting_for(USER):
        assert agent_runner.agent_v2_turn({"studio_source": "assist", AGENT_V2_TURN_KEY: True}, True) is False


def test_the_turns_mode_is_written_only_when_it_changes():
    assert agent_runner.v2_turn_delta({"studio_source": "idea"}, True) == {AGENT_V2_TURN_KEY: True}
    assert agent_runner.v2_turn_delta({AGENT_V2_TURN_KEY: True}, True) == {}
    assert agent_runner.v2_turn_delta({AGENT_V2_TURN_KEY: True}, False) == {AGENT_V2_TURN_KEY: False}
    assert agent_runner.v2_turn_delta({}, False) == {} and agent_runner.v2_turn_delta(None, False) == {}


def test_a_v2_turn_of_a_cards_chat_runs_in_the_agent_mode():
    """Research, the reply tools' redraft: the Home chat's gates, whatever source the chat began from."""
    idea = {"studio_source": "idea"}
    assert get_studio_source(idea) == "idea" and not is_assist_source(idea) and not allows_research(idea)
    v2 = {**idea, AGENT_V2_TURN_KEY: True}
    assert get_studio_source(v2) == "agent" and is_assist_source(v2) and allows_research(v2)
    assert get_studio_source({**idea, AGENT_V2_TURN_KEY: False}) == "idea"


class _Sessions:
    """The runner's session service: the chat's state, and its events for the turn index."""

    def __init__(self, state, events=()):
        self.state, self.events = state, list(events)

    async def get_session(self, **kwargs):
        return SimpleNamespace(state=self.state, events=self.events)


class _Recording(_Runner):
    def __init__(self, calls):
        self.calls = calls

    async def run_async(self, **kwargs):
        self.calls.append(kwargs)
        async for event in super().run_async(**kwargs):
            yield event


@pytest.mark.parametrize("state, earlier, v2, delta", [
    ({"studio_source": "idea"}, False, False, None),                     # the first turn
    ({"studio_source": "idea"}, True, True, True),                       # the follow-up
    ({"studio_source": "link", AGENT_V2_TURN_KEY: True}, True, True, None),  # already v2: nothing rewritten
    ({"studio_source": "draft"}, True, True, True),
])
async def test_run_agent_routes_a_cards_chat_by_its_turn_index(monkeypatch, fake_redis, state, earlier, v2, delta):
    asked: list[dict] = []
    runs: list[dict] = []

    def get_runner(consultant_slug=None, consultant_picked=True, **kwargs):
        asked.append(kwargs)
        return _Recording(runs)

    async def update(*a, **kw):
        return None

    async def rows_fresh():  # the model rows' TTL re-read opens a DB session
        return None

    earlier_events = [SimpleNamespace(author="user")] if earlier else []
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", True)
    monkeypatch.setattr(agent_runner, "get_runner", get_runner)
    monkeypatch.setattr(agent_runner, "get_session_service", lambda: _Sessions(dict(state), earlier_events))
    monkeypatch.setattr(agent_runner, "update_session_state", update)
    monkeypatch.setattr(agent_runner, "refresh_model_configs", rows_fresh)
    monkeypatch.setattr(agent_runner, "_turn_user", lambda user_id: USER)
    await agent_runner.run_agent("s-card", USER.id, "make it shorter")
    assert asked == ([{"agent_v2": True}] if v2 else [{}])
    assert runs[0]["state_delta"].get(AGENT_V2_TURN_KEY) is delta


async def test_the_turn_index_is_read_only_for_a_cards_chat(monkeypatch):
    read: list = []

    async def probe(*a, **kw):
        read.append(a)
        return True

    monkeypatch.setattr("app.services.adk_session_queries.has_user_message", probe)
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", True)
    assert await agent_runner._earlier_turn(USER.id, "s", {"studio_source": "agent"}) is False
    assert await agent_runner._earlier_turn(USER.id, "s", {"studio_source": "assist"}) is False
    assert read == []
    assert await agent_runner._earlier_turn(USER.id, "s", {"studio_source": "link"}) is True
    monkeypatch.setattr(agent_runner.settings, "agent_v2_enabled", False)
    assert await agent_runner._earlier_turn(USER.id, "s", {"studio_source": "link"}) is False
    assert len(read) == 1


async def test_has_user_message_on_a_service_with_no_engine():
    from app.services.adk_session_queries import has_user_message

    assert await has_user_message(USER.id, "s", _Sessions({}, [SimpleNamespace(author="posts_wf")])) is False
    assert await has_user_message(USER.id, "s", _Sessions({}, [SimpleNamespace(author="user")])) is True


# --- the history bridge ---------------------------------------------------------------------- #
def _ev(author, text, invocation="i1", scope=None):
    return Event(author=author, invocation_id=invocation, isolation_scope=scope,
                 content=types.Content(role="user" if author == "user" else "model", parts=[types.Part(text=text)]))


ROUTER_JSON = '{"intent":"CREATE","reason":"a link alone"}'
PLANNER_JSON = '{"sub_mode":"FROM_LINK","brief":"Write a listicle"}'


def _posts_wf_turn(invocation="i1"):
    """The first turn of a link card's chat as today's graph leaves it."""
    return [
        _ev("user", "https://example.com/article", invocation),
        _ev("posts_wf", "[progress:intent_router]", invocation),
        _ev("intent_router", ROUTER_JSON, invocation),
        _ev("posts_wf", "[progress:extract_link_content]", invocation),
        _ev("post_planner", PLANNER_JSON, invocation),
        _ev("writer_sonnet", '{"post":"draft"}', invocation, scope="post1-try1"),
        _ev("posts_wf", "Created!", invocation),
    ]


def test_plumbing_is_told_by_author_and_part_kind():
    events = _posts_wf_turn()
    assert [is_graph_plumbing(e) for e in events] == [False, True, True, True, True, False, False]
    # v2's own chip is scoped (never in the agent's chat anyway); a reply naming a chip is a reply.
    assert not is_graph_plumbing(_ev("agent_wf", "[progress:chat_agent]", scope="agent_v2_progress"))
    assert not is_graph_plumbing(_ev("studio_reply", "Here is how [progress:x] reads"))
    assert not is_graph_plumbing(_ev("chat_agent", "Hi!"))


def _texts(contents) -> str:
    return "\n".join(p.text or "" for c in contents for p in c.parts or [])


def test_the_bridge_leaves_the_conversation_and_drops_the_plumbing():
    events = [*_posts_wf_turn(), _ev("user", "make it shorter", "i2")]
    request = LlmRequest(contents=_get_contents(None, events, v2_workflow.CHAT_AGENT_NAME))
    assert ROUTER_JSON in _texts(request.contents)  # ADK quotes it as another agent's message
    drop_graph_plumbing(SimpleNamespace(session=SimpleNamespace(events=events)), request)
    flat = _texts(request.contents)
    assert ROUTER_JSON not in flat and PLANNER_JSON not in flat and "[progress:" not in flat
    assert "https://example.com/article" in flat and "Created!" in flat
    assert request.contents[-1].parts[0].text == "make it shorter"
    # No session (a unit caller): the request as it was.
    untouched = LlmRequest(contents=list(request.contents))
    assert drop_graph_plumbing(None, untouched) is None and untouched.contents == request.contents


def test_chat_agent_drops_the_plumbing_before_its_history_is_flattened():
    from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds

    callbacks = v2_workflow.create_chat_agent().before_model_callback
    assert callbacks.index(drop_graph_plumbing) < callbacks.index(flatten_earlier_tool_rounds)


def test_a_todays_turn_with_only_the_routers_output_is_unanswered():
    from app.agents.graph.agent_v2.nodes import previous_turn_unanswered

    failed = SimpleNamespace(events=[*_posts_wf_turn()[:3], _ev("user", "hello?", "i2")])
    assert previous_turn_unanswered(failed, "i2")
    answered = SimpleNamespace(events=[*_posts_wf_turn(), _ev("user", "hello?", "i2")])
    assert not previous_turn_unanswered(answered, "i2")


async def test_a_v2_turn_after_todays_first_turn_sees_its_reply_not_its_plumbing(v2_graph):
    """Through ADK's Runner on the real v2 root: what chat_agent's model is sent on the follow-up."""
    model, root = v2_graph
    model.replies = ["Shorter now."]
    service = InMemorySessionService()
    session = await service.create_session(app_name="v2", user_id="u1", session_id="s1",
                                           state={"studio_source": "link", "posts": [], "_session_id": "s1",
                                                  AGENT_V2_TURN_KEY: True})
    for event in _posts_wf_turn():
        await service.append_event(session, event)
    runner = Runner(agent=root, app_name="v2", session_service=service)
    async for _event in runner.run_async(user_id="u1", session_id="s1", new_message=types.Content(
            role="user", parts=[types.Part(text="make it shorter")])):
        pass
    flat = "\n".join(t for _role, parts in model.seen[-1] for t in parts)
    assert "https://example.com/article" in flat and "Created!" in flat and "make it shorter" in flat
    assert ROUTER_JSON not in flat and PLANNER_JSON not in flat and "[progress:" not in flat
