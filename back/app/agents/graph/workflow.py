"""Root graph Workflow: a thin domain dispatcher nesting per-domain sub-workflows.

Topology:
    START -> domain_entry (deterministic surface -> domain routing)
      POSTS     -> posts_wf      (classify -> create/edit/thread/manage/consult/reject;
                                  format is a posts-local mode)
                   or agent_wf   (agent v2: one agent; the Home chat, agent_runner's gate)
Adding a domain (tasks, scheduling) = one dispatch arm + one sub-workflow module.

Authorship note (ADK rule): a Workflow sets ctx.event_author = its OWN name, so a
nested sub-workflow's FunctionNode events are authored by the CHILD name
("posts_wf"), NOT "postory_root". LLM/Agent nodes keep their agent
name even when nested. _INTERNAL_AUTHORS lists only the LLM plumbing authors;
user-facing finalize messages (authored by the sub-workflow name) must stay OUT
of it — and IN summaries.CONVERSATION_AUTHORS so they feed the conversation tail.
"""

import logging
from typing import Optional

from google.adk import Workflow
from google.adk.workflow import FunctionNode

from app.agents.graph.posts_workflow import build_posts_workflow
from app.agents.graph.routing import domain_entry
from app.agents.shared.event_authors import (
    EDIT_PLANNER_NAME as EDIT_PLANNER_NAME,
    INTENT_ROUTER_NAME as INTENT_ROUTER_NAME,
    MANAGE_PLANNER_NAME as MANAGE_PLANNER_NAME,
    POST_PLANNER_NAME as POST_PLANNER_NAME,
    THREAD_PLANNER_NAME as THREAD_PLANNER_NAME,
    _INTERNAL_AUTHORS as _INTERNAL_AUTHORS,
    _INTERNAL_AUTHOR_PREFIXES as _INTERNAL_AUTHOR_PREFIXES,
    is_internal_graph_author as is_internal_graph_author,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Workflow factory
# ---------------------------------------------------------------------------

def build_root_workflow(
    consultant_slug: Optional[str] = None, consultant_picked: bool = True, agent_v2: bool = False,
) -> Workflow:
    """Build the root graph: a thin domain dispatcher nesting per-domain sub-workflows.

    ``consultant_slug`` is the turn's model. It drives every agent that talks to the user (v2's
    chat_agent, the Post assistant, studio_reply: `model_config.chat_model_for`); routers and
    planners keep the fast models. None → the default. ``consultant_picked``: whether
    the user chose that model in the picker. ``agent_v2``: the posts domain is
    agent v2's ``agent_wf`` (one agent, ``graph/agent_v2``) instead of ``posts_wf`` — an
    Home chat (``agent_runner``'s gate).
    """
    entry = FunctionNode(func=domain_entry, name="domain_entry")
    if agent_v2:
        from app.agents.graph.agent_v2.workflow import build_agent_workflow

        posts_wf = build_agent_workflow(consultant_slug, consultant_picked)
    else:
        posts_wf = build_posts_workflow(consultant_slug, consultant_picked)

    logger.info("[GRAPH] Building root workflow%s", " (agent v2)" if agent_v2 else "")

    return Workflow(
        name="postory_root",
        edges=[
            ("START", entry),
            (entry, {
                "POSTS": posts_wf,
            }),
        ],
    )
