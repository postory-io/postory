"""Cross-process progress stores for active agent runs.

ADK only persists session state to the DB after a run completes, so the GET
endpoints can't see pending posts/updates/archives during execution. The chat
run executes in a Celery worker while the FE polls the FastAPI process, so
these stores live in Redis (same client as the session busy flag) and the FE
can poll progressively across the process boundary. The runner clears them
when the run ends; TTLs stop a crashed worker from leaking entries.

If Redis is unreachable, writes fall back to per-process dicts — the sync
in-request paths (quick actions, post customize) keep working, only the
cross-process live view degrades.
"""

import json
import logging
import threading
from typing import Any

from app.services.task_redis import get_redis

logger = logging.getLogger(__name__)

# Outlives the Celery soft time limit (540s) with margin, so entries never
# outlive a crashed run for long but always survive a live one.
_TTL_SECONDS = 900

_POSTS_KEY_PREFIX = "adk:inprogress:posts:"
_ARCHIVED_KEY_PREFIX = "adk:inprogress:archived:"
_UPDATES_KEY_PREFIX = "adk:inprogress:updates:"
#: A calendar action's committed results (``schedule_ops.run_plan``, ``create_place._place``).
_ACTIONS_KEY_PREFIX = "adk:inprogress:actions:"
#: Set while such an action's worker thread runs; the rescue waits for it to clear.
_ACTING_KEY_PREFIX = "adk:inprogress:acting:"
_ACTING_TTL_SECONDS = 60
#: The running turn's skills-used entry (``turn_skills.record_used``).
_SKILLS_KEY_PREFIX = "adk:inprogress:skills:"

# In-process fallback used only when Redis is unreachable.
_fallback_lock = threading.Lock()
_fallback_posts: dict[str, list[dict[str, Any]]] = {}
_fallback_archived: dict[str, set[str]] = {}
_fallback_updates: dict[str, list[dict[str, Any]]] = {}


def _push_json(key: str, item: dict[str, Any]) -> bool:
    """Append a JSON item to a Redis list with the safety TTL."""
    pipe = get_redis().pipeline()
    pipe.rpush(key, json.dumps(item))
    pipe.expire(key, _TTL_SECONDS)
    pipe.execute()
    return True


def _read_json_list(key: str) -> list[dict[str, Any]]:
    return [json.loads(item) for item in get_redis().lrange(key, 0, -1)]


def _delete_key(key: str) -> None:
    try:
        get_redis().delete(key)
    except Exception:
        logger.warning(f"[IN_PROGRESS] Redis delete failed for {key}", exc_info=True)


def add_in_progress_post(session_id: str, post: dict[str, Any]) -> None:
    """Track a newly created post for progressive display during agent run."""
    try:
        _push_json(_POSTS_KEY_PREFIX + session_id, post)
        return
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for posts push; in-process fallback",
            exc_info=True,
        )
    with _fallback_lock:
        _fallback_posts.setdefault(session_id, []).append(post)


def get_in_progress_posts(session_id: str) -> list[dict[str, Any]]:
    """Get posts being created in an active agent run."""
    posts: list[dict[str, Any]] = []
    try:
        posts = _read_json_list(_POSTS_KEY_PREFIX + session_id)
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for posts read", exc_info=True
        )
    with _fallback_lock:
        posts.extend(_fallback_posts.get(session_id, []))
    return posts


def clear_in_progress_posts(session_id: str) -> None:
    """Clear after agent run completes and posts are merged to DB."""
    _delete_key(_POSTS_KEY_PREFIX + session_id)
    with _fallback_lock:
        _fallback_posts.pop(session_id, None)


def add_in_progress_archived_ids(session_id: str, post_ids: list[str]) -> None:
    """Mark posts as archived for progressive display during agent run."""
    if not post_ids:
        return
    try:
        pipe = get_redis().pipeline()
        pipe.sadd(_ARCHIVED_KEY_PREFIX + session_id, *post_ids)
        pipe.expire(_ARCHIVED_KEY_PREFIX + session_id, _TTL_SECONDS)
        pipe.execute()
        return
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for archived push; in-process fallback",
            exc_info=True,
        )
    with _fallback_lock:
        _fallback_archived.setdefault(session_id, set()).update(post_ids)


def get_in_progress_archived_ids(session_id: str) -> set[str]:
    """Get IDs of posts archived during an active agent run."""
    ids: set[str] = set()
    try:
        ids = set(get_redis().smembers(_ARCHIVED_KEY_PREFIX + session_id))
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for archived read", exc_info=True
        )
    with _fallback_lock:
        ids |= _fallback_archived.get(session_id, set())
    return ids


def remove_in_progress_archived_ids(session_id: str, post_ids: list[str]) -> None:
    """Un-hide posts a run archived and then put back (a failed replace).

    Left in the set, the GET endpoint hides them for the rest of the run and the
    rescue path of a run that dies later archives them again.
    """
    if not post_ids:
        return
    try:
        get_redis().srem(_ARCHIVED_KEY_PREFIX + session_id, *post_ids)
    except Exception:
        logger.warning("[IN_PROGRESS] Redis srem failed for archived ids", exc_info=True)
    with _fallback_lock:
        _fallback_archived.get(session_id, set()).difference_update(post_ids)


def clear_in_progress_archived_ids(session_id: str) -> None:
    """Clear after agent run completes."""
    _delete_key(_ARCHIVED_KEY_PREFIX + session_id)
    with _fallback_lock:
        _fallback_archived.pop(session_id, None)


def add_in_progress_update(session_id: str, update: dict[str, Any]) -> None:
    """Track a pending update for progressive display during agent run."""
    try:
        _push_json(_UPDATES_KEY_PREFIX + session_id, update)
        return
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for updates push; in-process fallback",
            exc_info=True,
        )
    with _fallback_lock:
        _fallback_updates.setdefault(session_id, []).append(update)


def get_in_progress_updates(session_id: str) -> list[dict[str, Any]]:
    """Get pending updates from an active agent run."""
    updates: list[dict[str, Any]] = []
    try:
        updates = _read_json_list(_UPDATES_KEY_PREFIX + session_id)
    except Exception:
        logger.warning(
            "[IN_PROGRESS] Redis unavailable for updates read", exc_info=True
        )
    with _fallback_lock:
        updates.extend(_fallback_updates.get(session_id, []))
    return updates


def clear_in_progress_updates(session_id: str) -> None:
    """Clear after agent run completes and updates are merged to DB."""
    _delete_key(_UPDATES_KEY_PREFIX + session_id)
    with _fallback_lock:
        _fallback_updates.pop(session_id, None)


def read_in_progress(
    session_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    """Snapshot all three stores at once: (posts, updates, archived ids).

    The rescue path for a cancelled/timed-out/crashed run has to read every
    store before any of them is cleared; taking the snapshot in one call keeps
    that ordering impossible to get wrong at the call site.
    """
    return (
        get_in_progress_posts(session_id),
        get_in_progress_updates(session_id),
        get_in_progress_archived_ids(session_id),
    )


def clear_in_progress(session_id: str) -> None:
    """Clear every store for a session (run finished, one way or another)."""
    clear_in_progress_posts(session_id)
    clear_in_progress_updates(session_id)
    clear_in_progress_archived_ids(session_id)
    _delete_key(_ACTIONS_KEY_PREFIX + session_id)
    _delete_key(_ACTING_KEY_PREFIX + session_id)
    _delete_key(_SKILLS_KEY_PREFIX + session_id)


# ─── A turn's applied skills ─────────────────────────────────────────────────
#
# What a turn applied is logged in state (``turn_skills.record_used``), which reaches the
# DB only with a later event: a Stop right after the image model got a skill (the image
# kept and charged) lost the log, and the "Stopped" reply had no Applied chip.
# The turn's entry is mirrored here; ``agent_run_rescue`` writes it. Redis only.

def set_in_progress_skills(session_id: str, entry: dict[str, Any]) -> None:
    """Mirror the running turn's skills-used entry (``{turn_id, skills, …}``), replacing the last."""
    if not session_id or not entry:
        return
    try:
        get_redis().set(_SKILLS_KEY_PREFIX + session_id, json.dumps(entry), ex=_TTL_SECONDS)
    except Exception:
        logger.warning("[IN_PROGRESS] Redis unavailable for the skills mirror", exc_info=True)


def get_in_progress_skills(session_id: str) -> dict[str, Any] | None:
    try:
        raw = get_redis().get(_SKILLS_KEY_PREFIX + session_id)
        entry = json.loads(raw) if raw else None
    except Exception:
        logger.warning("[IN_PROGRESS] Redis unavailable for the skills read", exc_info=True)
        return None
    return entry if isinstance(entry, dict) else None


# ─── Calendar actions ────────────────────────────────────────────────────────
#
# A schedule or placement commits on a worker thread that keeps going after a Stop
# (asyncio cancels the await, never the thread), and its results reach state only
# after the thread returns — so a stopped turn lost them: the draft it saved and the
# delivery it queued were real while the board and the reply said nothing was done,
# and a resend scheduled the post twice. Each committed result is
# mirrored here; ``agent_run_rescue`` applies them. Redis only: with Redis down the
# rescue says what it can, as for the other stores.

def add_in_progress_action(session_id: str, entry: dict[str, Any]) -> None:
    """Mirror one committed piece of a calendar action: ``results`` (ActionResult dicts),
    ``marks`` (``{board post id: fields}``), ``board_posts``, ``accounts`` (names)."""
    if not session_id or not entry:
        return
    try:
        _push_json(_ACTIONS_KEY_PREFIX + session_id, entry)
    except Exception:
        logger.warning("[IN_PROGRESS] Redis unavailable for an action mirror", exc_info=True)


def get_in_progress_actions(session_id: str) -> list[dict[str, Any]]:
    try:
        return _read_json_list(_ACTIONS_KEY_PREFIX + session_id)
    except Exception:
        logger.warning("[IN_PROGRESS] Redis unavailable for actions read", exc_info=True)
        return []


def set_acting(session_id: str, on: bool) -> None:
    """Mark (or clear) a calendar action's worker thread running for this session."""
    if not session_id:
        return
    try:
        if on:
            get_redis().set(_ACTING_KEY_PREFIX + session_id, "1", ex=_ACTING_TTL_SECONDS)
        else:
            get_redis().delete(_ACTING_KEY_PREFIX + session_id)
    except Exception:
        logger.warning("[IN_PROGRESS] Redis unavailable for the acting mark", exc_info=True)


def wait_until_idle(session_id: str, timeout: float = 15.0) -> None:
    """Block until no calendar action's thread runs for the session (its mark is
    gone), at most ``timeout`` seconds: the rescue then reads every result it committed."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if not get_redis().exists(_ACTING_KEY_PREFIX + session_id):
                return
        except Exception:
            return
        time.sleep(0.25)


def turn_token(session_id: str) -> str:
    """The running turn's busy token (its task id), read when an action starts: the run
    drops the busy flag on a Stop while the action's thread still runs."""
    try:
        return str(get_redis().get(f"adk:session:busy:{session_id}") or "") if session_id else ""
    except Exception:
        return ""


def turn_stopped(token: str) -> bool:
    """The turn with that busy token was stopped (its task's cancel flag)."""
    from app.services.task_redis import is_task_cancelled

    try:
        return bool(token) and is_task_cancelled(token)
    except Exception:
        return False
