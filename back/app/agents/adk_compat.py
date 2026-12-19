"""Compatibility shims for google-adk, applied before any Runner.run_async.

Only one shim so far — see below. Keep this module tiny and re-check every shim
on an ADK upgrade (each one documents what it works around and when it can go).
"""

import logging

logger = logging.getLogger(__name__)

_applied = False


def _disable_task_scope_resumption() -> None:
    """Stop ADK from treating our writer isolation scopes as a paused task agent.

    google-adk 2.4 added "active task scope" resumption to the node-runner path
    (``Runner._run_node_async``): before starting a turn it walks the session
    backwards and takes the first event with a non-empty ``isolation_scope`` that
    is not closed by a *successful* ``finish_task`` FunctionResponse to be a
    task-mode agent paused for the user's reply. The new user message is then
    routed into that OLD invocation instead of starting a new one.

    We use ``isolation_scope`` for something else entirely: each parallel writer
    attempt runs via ``ctx.run_node(override_isolation_scope=run_id)`` so writers
    cannot see each other's briefs (see pipeline/writers.run_writer_attempt).
    Nothing ever closes those scopes — ``finish_task`` only exists for
    ``mode="task"`` agents and every agent in our graph is ``mode="single_turn"``
    — so from 2.4+'s point of view every session that has ever written a post
    holds a permanently paused task. The consequence is severe and silent: turn 2
    reuses turn 1's invocation id, the graph replays turn 1's completed nodes,
    emits zero events and the user gets no answer at all (verified against a real
    session: 2.3.0 answered "Updated!", 2.5.0 produced 0 events).

    We have no task-mode agents and never call ``finish_task``, so this lookup
    can only ever be a false positive for us. Neutralizing it restores 2.3.0
    behaviour on this one path and touches nothing else.

    Still required on 2.9.0 (re-checked 2026-09-11): ``_find_active_task_scope``
    is still a module-level function called through the module global at both
    sites in ``runners.py``, so replacing the attribute still works. Its body was
    rewritten (a forward pass collects finished scopes, then a backward pass; an
    *error* terminal ``finish_task`` now closes a scope too) and its docstring now
    also describes ``<node_name>@<run_id>`` workflow-node scopes — ours are bare
    ``run_id`` values and no ``finish_task`` ever closes them, so the false
    positive is unchanged. test_adk_multi_turn_contract pins it either way.
    Re-checked on 2.12.0: still module-level; the runner's user
    event path (``_build_and_append_user_event``) and the node runner's
    function-level ``from ..runners import`` both read the module global. 2.12
    only adds rewind filtering and closes scopes of aborted invocations — we use
    neither, so ours still never close.
    Re-checked on 2.15.0: still module-level, called through the
    module global in ``runners.py`` and the function-level import in
    ``workflow/_node_runner_utils.py``. 2.15 changes nothing on this path (its
    workflow changes: a route matching several edges runs a node once,
    checkpoint coalescing, a resumed sub-agent keyed by its event path). Its
    single-turn ``user_content`` isolation does reach us — a scoped single_turn
    request no longer opens with the turn's message — and writers.py restores
    that message for create writers (_turn_message_first).

    Drop this shim when we adopt ``mode="task"`` agents or HITL resumption — at
    that point the scopes become real and the lookup has to run. Node
    idempotency drops with it: since 2.9.0 a failed node *reruns* on resume
    instead of replaying as complete, and this shim is the only reason that path
    is unreachable for us — it is what keeps every turn a fresh invocation, and
    node recovery is scoped to the current invocation id. Two nodes are not
    idempotent and must be made so before the shim is removed:
    ``manage_apply_node`` (pipeline/manage.py:132 — ``db.add``/``db.commit`` with
    a fresh uuid4 inside an op loop, so a rerun duplicates the user's draft) and
    ``thread_apply_node`` (pipeline/thread_edits.py:176 — recomputes
    ``turn_stamp``, defeating the ``already_snapshotted`` guard).
    """
    from google.adk import runners

    if getattr(runners._find_active_task_scope, "_postory_disabled", False):
        return

    def _no_active_task_scope(session):  # noqa: ANN001 — mirrors ADK's signature
        return None

    _no_active_task_scope._postory_disabled = True  # type: ignore[attr-defined]
    runners._find_active_task_scope = _no_active_task_scope


def apply_adk_compat_shims() -> None:
    """Idempotently apply every shim. Safe to call from any process."""
    global _applied
    if _applied:
        return
    _disable_task_scope_resumption()
    _applied = True
    logger.info("[ADK] Compatibility shims applied (task-scope resumption disabled)")
