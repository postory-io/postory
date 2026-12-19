"""The graphs and Runners a chat turn runs on, kept across turns while the model rows
are unchanged (split from ``agent_runner``)."""

import logging
from typing import Any, Optional

from google.adk.runners import Runner

from app.agents.adk_compat import apply_adk_compat_shims
from app.agents.model_config import model_configs_generation, model_configs_snapshot, reset_model_configs
from app.services.adk_session import APP_NAME, get_session_service

logger = logging.getLogger(__name__)


# One graph per consultant slug: the slug is built into the graph (the Post
# assistant's model), so a graph built for one slug must never serve another (an
# in-process caller running several sessions at once gets each slug's own graph —
# one shared singleton would give every scenario the first scenario's consultant
# model).
#
# The graphs outlive the task (rebuilding one would cost every turn its
# model-config load and graph build, ~0.1 s). They hold nothing bound
# to a turn or an event loop: every instruction is a callable over the turn's
# state, per-invocation stashes are module-level dicts keyed by invocation, ADK's
# nodes keep no run state, and a model is a LiteLlm whose client calls
# ``litellm.acompletion`` (litellm caches its HTTP clients per loop; the turn worker
# runs one loop for its life) and reads its routes' keys per call. The router and
# planner models are module-level already. The one input from the DB is the model
# config (the consultant's rows), so the graphs are
# kept only while the enabled rows (re-read after ``CONFIG_TTL_S``) are unchanged. The key's last field: agent v2's
# graph (``agent_v2_turn``), never served to a turn of today's and back.
_workflows: dict[tuple[Optional[str], bool, bool], Any] = {}
_workflow_configs: Optional[dict[str, dict[str, str]]] = None

# The Runners, kept for the turn worker's life (one event loop, one session service):
# dropped when the model rows' generation changes, so a model switched off leaves
# within the config TTL.
_runners: dict[tuple[Optional[str], bool, bool], Runner] = {}
_runners_generation: Optional[str] = None


def _v2_arg(agent_v2: bool) -> dict:
    """``agent_v2`` for a graph call only when set: a caller of today's shape still serves the rest."""
    return {"agent_v2": True} if agent_v2 else {}


def _get_workflow(consultant_slug: Optional[str], consultant_picked: bool = True, agent_v2: bool = False) -> Any:
    """The root graph for ``consultant_slug`` (picked by the user or not), today's or agent
    v2's, rebuilt only when the model rows changed."""
    global _workflow_configs
    from app.agents.graph import build_root_workflow

    configs = model_configs_snapshot()
    if configs is None:
        # The rows could not be read: build as before (the fallback models), keep nothing.
        _workflows.clear()
        _workflow_configs = None
        return build_root_workflow(consultant_slug=consultant_slug, consultant_picked=consultant_picked,
                                   **_v2_arg(agent_v2))
    if configs != _workflow_configs:
        if _workflows:
            logger.info("[RUNNER] Model config changed; dropping %d cached graph(s)", len(_workflows))
        _workflows.clear()
        _workflow_configs = configs
    key = (consultant_slug, consultant_picked, agent_v2)
    workflow = _workflows.get(key)
    if workflow is None:
        workflow = build_root_workflow(consultant_slug=consultant_slug, consultant_picked=consultant_picked,
                                       **_v2_arg(agent_v2))
        _workflows[key] = workflow
    return workflow


def get_runner(consultant_slug: Optional[str] = None, consultant_picked: bool = True,
               agent_v2: bool = False) -> Runner:
    """
    Get or create the Runner for ``consultant_slug``.

    The root is the ADK 2 graph Workflow built from the enabled models in the DB.
    ``consultant_slug`` is the session's selected model, used for the agent that
    answers the user directly — the posts-domain consultant / Post assistant (see
    build_root_workflow); ``consultant_picked`` is whether the user chose it in the
    picker (a route before OpenRouter may treat the two apart: `direct_routes.claude_model`). ``agent_v2``: agent v2's graph (``agent_v2_turn``).
    The graph and the Runner are kept while the model rows are unchanged
    (``_get_workflow``, ``model_configs_generation``).

    Returns:
        Runner instance configured with the graph workflow.
    """
    global _runners_generation
    generation = model_configs_generation()
    if generation != _runners_generation:
        if _runners:
            logger.info("[RUNNER] Model config changed; dropping %d cached runner(s)", len(_runners))
        _runners.clear()  # a turn already running keeps the Runner it holds
        _runners_generation = generation
    key = (consultant_slug, consultant_picked, agent_v2)
    runner = _runners.get(key)
    if runner is None:
        # Must be in place before the first run_async — see adk_compat.
        apply_adk_compat_shims()

        logger.info("[RUNNER] Creating new Runner with graph workflow (consultant_slug=%s, agent_v2=%s)",
                    consultant_slug, agent_v2)
        workflow = _get_workflow(consultant_slug, consultant_picked, **_v2_arg(agent_v2))
        if agent_v2:
            # v2's memory is bounded by ADK's own compaction on its App (agent_v2/memory.py); today's
            # graph runs as it did.
            from google.adk.apps.app import App

            from app.agents.graph.agent_v2.memory import compaction_config

            runner = Runner(
                app=App(name=APP_NAME, root_agent=workflow, events_compaction_config=compaction_config()),
                session_service=get_session_service(),
            )
        else:
            runner = Runner(agent=workflow, app_name=APP_NAME, session_service=get_session_service())
        _runners[key] = runner

    return runner


def reset_runner() -> None:
    """Drop the Runners and mark the model config for a fresh read (tests, a process's
    shutdown); the graphs stay until that read differs from the rows they were built from."""
    _runners.clear()
    reset_model_configs()
    logger.info("[RUNNER] Runner and model config cache reset")


def reset_graphs() -> None:
    """Drop the kept graphs too (tests, or a caller that patches graph builders)."""
    global _workflow_configs
    _workflows.clear()
    _workflow_configs = None
    reset_runner()
