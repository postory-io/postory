"""Graph agent wiring: how the five planners, the two conversational agents, the
domain entry nodes and the three sub-workflows are actually assembled.

Everything here is structure, not prose. The graph's silent-failure modes all
live in the wiring rather than in any single node: a planner built without
``output_schema`` degrades to free-text (the tolerant parsers then swallow it), a
missing ``retry_config`` turns one flaky structured-output reply into a failed
turn, a ``rerun_on_resume=False`` dispatch node loses its child results on
resume, a route arm dropped from a dispatch dict makes a whole intent
unreachable, and a new agent missing from ``_INTERNAL_AUTHORS`` dumps raw planner
JSON into the user's chat.

Complements ``test_graph_events.py``, which walks the LIVE graph and refuses to
classify an unknown agent node. That file proves *every* node is classified; this
one proves the classification and the topology are the right ones.
"""

import logging
from types import SimpleNamespace

import pytest
from google.adk import Workflow
from google.adk.workflow import DEFAULT_ROUTE
from google.adk.models.lite_llm import LiteLlm

from app.agents.graph.consultant import (
    CONSULTANT_STATIC_INSTRUCTION,
    consultant_instruction,
)
from app.agents.graph.studio_reply import STUDIO_REPLY_NAME
from app.agents.shared.event_authors import EDIT_PLANNER_NAME
from app.agents.graph.pipeline.edit_plan_resolution import create_edit_planner
from app.agents.graph.pipeline.manage import MANAGE_PLANNER_NAME, create_manage_planner
from app.agents.graph.pipeline.planner import POST_PLANNER_NAME, create_post_planner
from app.agents.graph.pipeline.schedule import create_schedule_planner
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.shared.event_authors import IMAGE_PLANNER_NAME, SCHEDULE_PLANNER_NAME
from app.agents.graph.pipeline.image_planner import ImagePlan, create_image_planner
from app.agents.graph.pipeline.manage_schemas import ManagePlan
from app.agents.graph.pipeline.schemas import (
    EditPlan,
    PostPlan,
)
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.thread_edits import (
    THREAD_PLANNER_NAME,
    create_thread_planner,
)
from app.agents.graph.pipeline.writers import _writer_name
from app.agents.graph.posts_workflow import POSTS_WORKFLOW_NAME, build_posts_workflow
from app.agents.graph.routing import ASSIST_ROUTE, INTENTS
from app.agents.shared.event_authors import INTENT_ROUTER_NAME
from app.agents.graph.intent_router import ROUTES, create_intent_router
from app.agents.graph.route_decision import RouteDecision
from app.agents.shared.constants import CHAT_AGENT_MODEL
from app.agents.graph.workflow import build_root_workflow, is_internal_graph_author
from app.agents.shared.constants import FAST_MODEL, FAST_MODEL_EFFORT
from app.agents.model_config import get_model_for_agent
from app import edition
from app.services.llm.openrouter import openrouter_claude_id
from tests.factories.graph_wiring import api_name_for, seed_model_configs

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")



def consultant_prompt(ctx):
    """What the consultant model reads: its static system prompt, then the per-turn
    block (date, profile, preferences) ADK sends after it."""
    return CONSULTANT_STATIC_INSTRUCTION + "\n\n" + consultant_instruction(ctx)


# --------------------------------------------------------------------------- #
# Graph introspection helpers
# --------------------------------------------------------------------------- #
def _dispatch_dicts(wf: Workflow) -> dict[str, dict]:
    """{source node name: branch dict} for every dispatching edge of ``wf``."""
    out: dict[str, dict] = {}
    for edge in wf.edges:
        source, target = edge[0], edge[-1]
        if isinstance(target, dict):
            out[source if isinstance(source, str) else source.name] = target
    return out


def _nodes(wf: Workflow) -> dict[str, object]:
    """{node name: node} for every node referenced by ``wf``'s own edges."""
    found: dict[str, object] = {}
    for edge in wf.edges:
        for part in edge:
            if isinstance(part, str):
                continue
            for node in (part.values() if isinstance(part, dict) else [part]):
                name = getattr(node, "name", None)
                if name:
                    found[name] = node
    return found


def _subworkflows(wf: Workflow) -> dict[str, Workflow]:
    return {n: node for n, node in _nodes(wf).items() if isinstance(node, Workflow)}


# --------------------------------------------------------------------------- #
# the five structured planners/routers
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# consultant instruction blocks
# --------------------------------------------------------------------------- #
def _consultant_state(**extra):
    state = {
        "surface": "posts",
        "_social_connection_data": {
            "bio": "I build indie SaaS tools.",
            "enriched_bio": "Niches: indie hacking, developer tooling.",
        },
        "language": [{"name": "English"}, {"name": "Ukrainian"}],
        "social_connection_id": "connection-1",
        "social_connection_platform": "x",
        "social_connection_username": "bob",
    }
    state.update(extra)
    return state


def _ctx(state):
    """A ReadonlyContext double: the instruction builders only read ``.state``."""
    return SimpleNamespace(state=state)


def test_the_consultant_system_prompt_is_the_same_for_every_user_and_call():
    """The static part is the cached prefix: nothing per user or per call may enter
    it. A clock to the second near its top made every consultant call (a tool
    round's second call too) read 0 cached tokens."""
    from app.agents.graph.consultant import create_consultant_agent

    agent = create_consultant_agent(None)
    assert agent.static_instruction == CONSULTANT_STATIC_INSTRUCTION
    assert "## Current date and time" not in CONSULTANT_STATIC_INSTRUCTION
    assert "I build indie SaaS tools." not in CONSULTANT_STATIC_INSTRUCTION
    turn = consultant_instruction(_ctx(_consultant_state(_turn_clock="2026-10-26 10:00:00 (UTC)")))
    assert "2026-10-26 10:00:00 (UTC)" in turn and "I build indie SaaS tools." in turn


@pytest.mark.parametrize("provider,marked", [
    ("anthropic", True), ("google", True), ("openai", False), ("x-ai", False),
])
def test_only_claude_and_gemini_get_the_system_prompt_cache_mark(monkeypatch, provider, marked):
    """OpenAI and xAI cache a prefix on their own; Claude and Gemini behind
    OpenRouter only at a marked breakpoint."""
    seed_model_configs(monkeypatch, {"opus": provider})
    args = get_model_for_agent("opus")._additional_args
    assert ("cache_control_injection_points" in args) is marked


def test_consultant_instruction_renders_every_state_backed_block():
    """These blocks are the only personalization the consultant gets. If a
    state key is renamed, the builder keeps returning a valid prompt with "not
    set" in it — no exception, no failing test, just generic advice forever."""
    text = consultant_prompt(_ctx(_consultant_state()))

    assert "I build indie SaaS tools." in text
    assert "Niches: indie hacking, developer tooling." in text
    assert "English, Ukrainian" in text
    assert "Selected account: " in text and "(@bob)" in text


# --------------------------------------------------------------------------- #
# root workflow topology
# --------------------------------------------------------------------------- #
def test_root_dispatches_to_its_one_named_sub_workflow():
    """The root is a pure domain dispatcher. Its arm must be a nested Workflow
    (not a bare agent), because the nesting is what stamps finalize events with
    the sub-workflow name that ``CONVERSATION_AUTHORS`` allow-lists."""
    root = build_root_workflow()
    dispatch = _dispatch_dicts(root)

    assert list(dispatch) == ["domain_entry"]
    arms = dispatch["domain_entry"]
    assert set(arms) == {"POSTS"}
    assert isinstance(arms["POSTS"], Workflow)
    assert arms["POSTS"].name == POSTS_WORKFLOW_NAME == "posts_wf"


def test_the_turns_model_runs_the_agents_that_talk_and_no_other(monkeypatch):
    """The picked model runs the Post assistant and studio_reply too, at its
    row's effort; the router stays on the chat's background model (Gemini Helium), low,
    the planners on the fast model."""
    from tests.test_graph_model_config import seed_model_configs as seed_rows

    seed_rows(monkeypatch, {"opus": ("openai", "gpt-x", "medium")})
    root = build_root_workflow(consultant_slug="opus")
    arms = _dispatch_dicts(root)["domain_entry"]

    posts_nodes = _nodes(arms["POSTS"])
    # The open edition runs Claude on OpenRouter (``direct_routes.claude_model``).
    fast_route = FAST_MODEL if edition.CLOUD else (
        "openrouter/" + openrouter_claude_id(FAST_MODEL.removeprefix("anthropic/")))
    for name in ("consultant", STUDIO_REPLY_NAME, INTENT_ROUTER_NAME, POST_PLANNER_NAME):
        assert isinstance(posts_nodes[name].model, LiteLlm)
        assert posts_nodes[name].model.model == (
            {POST_PLANNER_NAME: fast_route, INTENT_ROUTER_NAME: CHAT_AGENT_MODEL}.get(name, "openrouter/openai/gpt-x"))
    for name, effort in (("consultant", "medium"), (STUDIO_REPLY_NAME, "medium"), (INTENT_ROUTER_NAME, "low")):
        assert posts_nodes[name].model._additional_args["extra_body"]["reasoning"]["effort"] == effort


# --------------------------------------------------------------------------- #
# posts sub-workflow topology
# --------------------------------------------------------------------------- #
def test_posts_workflow_routes_every_intent_and_relays_link_failures():
    """Two dispatch dicts carry the whole posts domain.

    ``route_mapper`` must expose exactly the classifier intents — an intent
    the router can return but the graph cannot route is a dead end mid-turn.
    ``link_context`` must keep its FAIL arm straight to finalize, or an
    extraction error (paywall, 404) falls through to the planner and the user
    gets posts written about a page nobody could read."""
    wf = build_posts_workflow()
    dispatch = _dispatch_dicts(wf)

    assert set(dispatch["route_mapper"]) == set(ROUTES) == set(INTENTS) | {ASSIST_ROUTE}
    assert set(dispatch["route_mapper"]) == {
        # conversation in idea/link/draft projects: tool-less studio_reply
        "CONSULT",
        # conversation in Studio input, Post-assistant (or legacy) chats: the consultant
        "ASSIST",
        "CREATE",
        "EDIT",
        "THREAD_EDIT",
        "MANAGE",
        # the calendar: schedule, queue, move, cancel, delete, show
        "SCHEDULE",
        # "check this account" — answered with a short reply
        # instead of being written up as three posts about the handle.
        "ACCOUNT_CHECK",
        # an image asked for in words: planned and offered as cards
        "IMAGE",
    }
    # Questions, edits and thread edits first bring an old chat's read source up to
    # date, then reach their branch.
    successor = {
        edge[0].name: edge[-1].name for edge in wf.edges
        if not isinstance(edge[0], str) and not isinstance(edge[-1], dict)
    }
    assert dispatch["route_mapper"]["CONSULT"].name == "consult_source"
    assert successor["consult_source"] == STUDIO_REPLY_NAME
    assert dispatch["route_mapper"]["EDIT"].name == "edit_source"
    assert successor["edit_source"] == "edit_context"
    assert dispatch["route_mapper"]["THREAD_EDIT"].name == "thread_source"
    assert successor["thread_source"] == "thread_context"
    # The Post assistant reads the message's link before it answers.
    assert dispatch["route_mapper"]["ASSIST"].name == "assist_source"
    assert successor["assist_source"] == "consultant"
    # A dev-stub plan (``stub_turn``) stands in for the planner: APPLY goes straight
    # to the dispatch, as the schedule branch's does.
    assert set(dispatch["link_context"]) == {"PLAN", "APPLY", "FAIL"}
    assert dispatch["link_context"]["PLAN"].name == POST_PLANNER_NAME
    assert dispatch["link_context"]["APPLY"].name == "create_dispatch"
    assert dispatch["link_context"]["FAIL"].name == "create_finalize"
    # The schedule branch: planned by a model, run in code; a dev-stub plan and the
    # archive offer's click skip the router (and the planner). A search (``find``) goes
    # back to the context once with its candidates.
    assert dispatch["route_mapper"]["SCHEDULE"].name == "schedule_context"
    assert set(dispatch["schedule_context"]) == {"PLAN", "APPLY"}
    assert dispatch["schedule_context"]["PLAN"].name == "schedule_planner"
    assert successor["schedule_planner"] == "schedule_apply"
    assert dispatch["schedule_apply"]["FIND"] is dispatch["route_mapper"]["SCHEDULE"]
    assert dispatch["schedule_apply"][DEFAULT_ROUTE].name == "schedule_finalize"
    assert successor["archive_posts"] == "schedule_finalize"
    assert dispatch["posts_entry"]["SCHEDULE"] is dispatch["route_mapper"]["SCHEDULE"]
    assert dispatch["posts_entry"]["ARCHIVE_POSTS"].name == "archive_posts"
    # A create turn places its posts, then draws the image asked for, before the reply
    # (create_place reads the plan's placement or the chat's default;
    # create_draw / edit_draw draw what the branch queued).
    assert successor["create_dispatch"] == "create_place"
    assert successor["create_place"] == "create_draw"
    assert successor["create_draw"] == "create_finalize"
    assert successor["edit_dispatch"] == "edit_draw"
    assert successor["edit_draw"] == "edit_finalize"


def test_consultant_hands_off_into_the_same_create_pipeline():
    """The Post assistant's ``hand_off_to_writer`` is only useful if the brief lands
    in the SAME link_context -> planner -> dispatch chain a direct CREATE uses — a
    second link_context instance would be a second planner nobody tests, and ADK
    refuses two nodes with one name anyway. DONE must be a silent terminal node, not
    a dangling route (that logs an ADK warning on every conversational turn)."""
    wf = build_posts_workflow()
    dispatch = _dispatch_dicts(wf)
    nodes = _nodes(wf)

    assert set(dispatch["handoff_map"]) == {"WRITE", "DONE"}
    assert dispatch["handoff_map"]["WRITE"] is dispatch["route_mapper"]["CREATE"]
    assert dispatch["handoff_map"]["DONE"].name == "assist_done"
    assert "handoff_map" in nodes and "assist_done" in nodes
    assert {t.__name__ for t in nodes["consultant"].tools} == {
        "web_search",
        "get_my_posts",
        "get_my_performance",
        "get_received_replies",
        "refresh_channel",
        "get_replies_to_answer",
        "propose_replies",
        "get_calendar",
        "get_free_slots",
        "get_post_stats",
        "hand_off_to_writer",
    }
    assert nodes[STUDIO_REPLY_NAME].tools == []


@pytest.mark.parametrize("node_name", ["create_dispatch", "edit_dispatch", "schedule_apply"])
def test_fan_out_nodes_rerun_on_resume(node_name):
    """Both dispatch nodes schedule children dynamically via ``ctx.run_node``.
    Without ``rerun_on_resume`` the parent is not re-entered on resume and the
    child writer results are dropped — the user pays for generations whose output
    never lands."""
    node = _nodes(build_posts_workflow())[node_name]
    assert node.rerun_on_resume is True


def test_apply_only_nodes_do_not_rerun_on_resume():
    """Nodes with no child run stay apply-only; thread_apply retries the planner
    before mutating, so it must rerun to consume that child response."""
    nodes = _nodes(build_posts_workflow())
    assert nodes["thread_apply"].rerun_on_resume is True
    for name in ("manage_apply", "create_finalize"):
        assert nodes[name].rerun_on_resume is False, name


# --------------------------------------------------------------------------- #
# author classification, built from the exported constants
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "name",
    [
        INTENT_ROUTER_NAME,
        POST_PLANNER_NAME,
        EDIT_PLANNER_NAME,
        THREAD_PLANNER_NAME,
        MANAGE_PLANNER_NAME,
        SCHEDULE_PLANNER_NAME,
        IMAGE_PLANNER_NAME,
    ],
)
def test_planner_name_constants_classify_as_internal(name):
    """Deliberately driven from the constants, not literals: the deny-list is
    built from the same constants, so this pins that the *agents* named by them
    are internal even if someone renames a constant's value."""
    assert is_internal_graph_author(name)


@pytest.mark.parametrize("slug", ["sonnet", "gemini-3.5-flash", "opus"])
def test_every_writer_name_classifies_as_internal(slug):
    assert is_internal_graph_author(_writer_name(slug))


@pytest.mark.parametrize(
    "name",
    [
        "assistant_wf",  # legacy Account Assistant chats keep their messages
        POSTS_WORKFLOW_NAME,
        "postory_root",
        "consultant",
        STUDIO_REPLY_NAME,
        "health_assistant",
        None,  # ADK leaves author unset on some events
        "",
    ],
)
def test_sub_workflows_and_conversational_agents_stay_user_facing(name):
    """Opposite polarity to the deny-list above. A sub-workflow marked internal
    hides its own "Created!"/"Updated!" finalize message from the user — the turn
    looks like it did nothing while having archived their posts. An unset author
    (``None``/``""``) must take the same user-facing default rather than becoming
    a prefix/membership crash or a swallowed event."""
    assert not is_internal_graph_author(name)
