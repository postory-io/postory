"""Agent v2's graph ``agent_wf`` (option F; S2 reads, S3 the action batch).

Nested under ``domain_entry`` in place of ``posts_wf`` (``workflow.build_root_workflow(agent_v2=True)``)
for the Home chat (``services/agent_runner``'s gate). One agent, ``chat_agent``, answers the
turn with read tools and makes every change through one ``apply_actions`` batch, which ``executor``
runs through today's apply nodes; no router, no planner.

    START -> agent_entry -> AGENT -> agent_source -> agent_chat (START -> chat_agent) -> executor
                                                                                -> agent_done
                        \\-> a card button or the dev stub's plan: today's branch nodes, as posts_wf
                            wires them (image_run, archive_posts/publish_confirmed -> schedule_finalize,
                            reply_send, format_post, schedule_context -> apply -> schedule_finalize)

Memory: ``chat_agent`` is a chat-mode agent, so ADK gives it the chat itself — every earlier user
message, its own replies and tool rounds, and this workflow's lines (a button's result) quoted as
another agent's — not a hand-built tail (ADK manages the memory). ADK accepts a chat-mode
agent only as the first node of a workflow (it consumes no node input), hence the one-node
``agent_chat`` workflow after ``agent_source``. The per-turn facts (the board, the link and source,
photos, profile, preferences) are its anchored instruction (``prompt.chat_agent_instruction``).
The chat is bounded: ADK's compaction summarizes it past ~30k prompt tokens, a char backstop trims
the oldest turns past ~200k (``memory.py``).

Authorship: ``chat_agent`` authors the reply; this workflow's name, ``agent_wf``, authors its
FunctionNodes' messages (a button branch's finalizer). Both are in ``summaries.CONVERSATION_AUTHORS``
and out of ``event_authors._INTERNAL_AUTHORS``.
"""

from __future__ import annotations

from google.adk import Workflow
from google.adk.agents import Agent
from google.adk.tools import FunctionTool
from google.adk.workflow import DEFAULT_ROUTE, FunctionNode

from app.agents.graph.agent_v2.nodes import (
    AGENT_ROUTE,
    agent_done_node,
    agent_entry_node,
    agent_source_node,
    button_done_node,
)
from app.agents.graph.agent_v2.apply_tool import ApplyActionsTool, skip_reply_after_actions
from app.agents.graph.agent_v2.click_gate import HELD_ROUTE
from app.agents.graph.agent_v2.executor import executor_node
from app.agents.graph.agent_v2.generation_rules import guard_tool
from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds
from app.agents.graph.agent_v2.legacy_history import drop_graph_plumbing, present_postory_lines
from app.agents.graph.agent_v2.memory import trim_oldest_turns
from app.agents.graph.agent_v2.model import chat_model
from app.agents.graph.agent_v2.plan_card import plan_card_after_reads
from app.agents.graph.agent_v2.prompt import CHAT_AGENT_STATIC_INSTRUCTION, chat_agent_instruction
from app.agents.graph.agent_v2.account_reads import (
    get_account_data, get_connect_link, get_my_replies, search_mentions,
)
from app.agents.graph.agent_v2.tools import (
    find_calendar_posts, get_my_settings, get_post_setup, get_postory_help, look_at_photo, read_document, read_link, watch_video,
    use_skill,
)
from app.agents.graph.format_post import FORMAT_ROUTE, format_post_node
from app.agents.graph.pipeline.archive_offer import archive_confirmed_node
from app.agents.graph.pipeline.image_run import IMAGE_RUN_ROUTE, image_run_node
from app.agents.graph.pipeline.reply_send import REPLY_SEND_ROUTE, reply_send_node
from app.agents.graph.pipeline.schedule import (
    publish_confirmed_node,
    schedule_apply_node,
    schedule_context_node,
)
from app.agents.graph.schedule_finalize import schedule_finalize_node
from app.agents.model_config import with_last_message_cache
from app.agents.shared.llm_usage import log_model_usage
from app.agents.shared.outside_text import mark_outside_reads
from app.agents.shared.turn_instruction import anchored_turn_instruction
from app.agents.tools import get_my_posts
from app.agents.tools.data_tools import (
    get_calendar,
    get_free_slots,
    get_my_performance,
    get_post_stats,
    get_received_replies,
)
from app.agents.tools.reply_tools import get_replies_to_answer, propose_replies
from app.agents.tools.tool_connectors_toolset import ToolConnectorsToolset, use_connector

# From the leaf module (consultant.py: the package also has a submodule of that name).
from app.agents.tools.web_search import web_search
from app.edition_text import with_edition

AGENT_WORKFLOW_NAME = "agent_wf"
#: The one-node workflow that runs ``chat_agent`` in chat mode (module docstring).
CHAT_WORKFLOW_NAME = "agent_chat"
#: The reply's author. MUST be in summaries.CONVERSATION_AUTHORS and NOT in _INTERNAL_AUTHORS.
CHAT_AGENT_NAME = "chat_agent"
#: Its effort (Gemini 4 Hydrogen at low effort for v2).
CHAT_AGENT_EFFORT = "low"

def _untitled(node, names: bool = False):
    """A JSON schema without pydantic's ``title`` keys; ``names``: ``node`` maps property names (kept whole)."""
    if isinstance(node, list):
        return [_untitled(v) for v in node]
    if not isinstance(node, dict):
        return node
    return {k: _untitled(v, names=k in ("properties", "$defs")) for k, v in node.items() if names or k != "title"}


class LeanFunctionTool(FunctionTool):
    """A FunctionTool whose declaration drops pydantic's ``title`` on every schema node (68 titles,
    ~1.4k characters on every chat_agent call, that only restate the parameter's name)."""

    def _get_declaration(self):
        declaration = super()._get_declaration()
        if declaration is not None and declaration.parameters_json_schema:
            declaration.parameters_json_schema = _untitled(declaration.parameters_json_schema)
        return declaration


#: The consultant's tools (graph/consultant.py) but ``hand_off_to_writer`` and ``refresh_channel`` (a refresh
#: is the ``data`` action: priced first, on the user's yes), then v2's reads and its one mutation tool.
CHAT_AGENT_TOOLS = [
    *(LeanFunctionTool(f) for f in (
        web_search, get_my_posts, get_my_performance, get_received_replies,
        get_replies_to_answer, propose_replies,
        get_calendar, get_free_slots, get_post_stats,
        find_calendar_posts, look_at_photo, watch_video, read_document, read_link, get_post_setup, get_my_settings, get_postory_help,
        get_connect_link, search_mentions, get_my_replies, get_account_data,
        use_skill, use_connector,
    )),
    ApplyActionsTool(),
]
#: Tools listed per turn, not at graph build: the chat's connector tools (``tool_connectors_toolset``),
#: one shared toolset that reads the turn's state, so the cached graph holds nothing of a user's.
CHAT_AGENT_TOOLSETS = [ToolConnectorsToolset()]


def create_chat_agent() -> Agent:
    """The one agent of v2: a fresh Hydrogen-low model each graph build, in chat mode."""
    return Agent(
        name=CHAT_AGENT_NAME,
        # Its tool rounds re-send the turn so far: the last message is marked too (model_config);
        # an empty answer is asked once more (agent_v2/model.py).
        model=with_last_message_cache(chat_model(CHAT_AGENT_EFFORT)),
        # Chat mode: the session's conversation is its contents (module docstring).
        mode="chat",
        description="The Postory assistant: conversation and reads of the user's posts, numbers and calendar.",
        static_instruction=with_edition(CHAT_AGENT_STATIC_INSTRUCTION),
        # An accepted batch ends the turn with no follow-up call (apply_tool.py), first. Not
        # `instruction=`: the per-turn block keeps its place on a tool round's follow-up call
        # (shared/turn_instruction.py).
        # Today's graph's router and planner output in a chat it began goes (legacy_history.py), and
        # Postory's own lines lose ADK's "another agent" preamble; earlier turns' tool rounds go as
        # text (history.py: Hydrogen fails on them replayed); past ~200k chars the oldest turns go
        # (memory.py: the backstop of the App's compaction).
        before_model_callback=[skip_reply_after_actions, drop_graph_plumbing, present_postory_lines,
                               flatten_earlier_tool_rounds, trim_oldest_turns,
                               anchored_turn_instruction(chat_agent_instruction)],
        # A generate_post request runs reads and its batch alone (generation_rules.py).
        before_tool_callback=guard_tool,
        # An outside read marks the turn and the chat, and every read's links are kept for read_link's rule
        # (shared/outside_text.py: what leaves the chat after it waits for a click, click_gate.py).
        after_tool_callback=mark_outside_reads,
        # A reply after calendar reads alone carries their Plan card (plan_card.py).
        after_model_callback=[plan_card_after_reads, log_model_usage],
        tools=[*CHAT_AGENT_TOOLS, *CHAT_AGENT_TOOLSETS],
    )


def build_agent_workflow() -> Workflow:
    agent_entry = FunctionNode(func=agent_entry_node, name="agent_entry")
    agent_source = FunctionNode(func=agent_source_node, name="agent_source")
    agent_chat = Workflow(name=CHAT_WORKFLOW_NAME, edges=[("START", create_chat_agent())])
    # rerun_on_resume: writers run inside it, as in create_dispatch; its ledger skips what was done.
    executor = FunctionNode(func=executor_node, name="executor", rerun_on_resume=True)
    agent_done = FunctionNode(func=agent_done_node, name="agent_done")

    # A card button's or the dev stub's turn: today's nodes, wired as posts_wf wires them.
    archive_posts = FunctionNode(func=archive_confirmed_node, name="archive_posts")
    publish_confirmed = FunctionNode(func=publish_confirmed_node, name="publish_confirmed")
    reply_send = FunctionNode(func=reply_send_node, name="reply_send")
    image_run = FunctionNode(func=image_run_node, name="image_run")
    format_post = FunctionNode(func=format_post_node, name="format_post")
    # A placing button's or the dev stub's plan is built in code: schedule_context routes it straight to apply
    # (never to today's planner, which v2 does not build).
    schedule_context = FunctionNode(func=schedule_context_node, name="schedule_context")
    # rerun_on_resume: as in posts_wf (child writer nodes run inside them).
    schedule_apply = FunctionNode(func=schedule_apply_node, name="schedule_apply", rerun_on_resume=True)
    schedule_finalize = FunctionNode(func=schedule_finalize_node, name="schedule_finalize", rerun_on_resume=True)
    button_done = FunctionNode(func=button_done_node, name="button_done")

    return Workflow(
        name=AGENT_WORKFLOW_NAME,
        edges=[
            ("START", agent_entry),
            (agent_entry, {
                AGENT_ROUTE: agent_source,
                "ARCHIVE_POSTS": archive_posts,
                "PUBLISH_CONFIRMED": publish_confirmed,
                REPLY_SEND_ROUTE: reply_send,
                "SCHEDULE": schedule_context,
                IMAGE_RUN_ROUTE: image_run,
                FORMAT_ROUTE: format_post,
                # A held card's Approve: its actions, no model (click_gate).
                HELD_ROUTE: executor,
            }),
            (agent_source, {AGENT_ROUTE: agent_chat}),
            (agent_chat, executor),
            (executor, agent_done),
            (publish_confirmed, schedule_finalize),
            (archive_posts, schedule_finalize),
            (schedule_context, {"APPLY": schedule_apply}),
            (schedule_apply, {"FIND": schedule_context, DEFAULT_ROUTE: schedule_finalize}),
            (schedule_finalize, {DEFAULT_ROUTE: button_done}),
        ],
    )
