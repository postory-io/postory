"""Redis helpers for message task key management."""

import json
import logging
import redis
from app.config import settings

logger = logging.getLogger(__name__)

TASK_TTL = 600  # 10 minutes safety TTL
CHAT_MAX_CONCURRENT = 3


def mark_task_rescued(task_id: str) -> None:
    """Record that the worker itself already wrote this task's final rescue reply."""
    get_redis().set(f"task:rescued:{task_id}", "1", ex=TASK_TTL)


def was_task_rescued(task_id: str) -> bool:
    return bool(get_redis().get(f"task:rescued:{task_id}"))

_redis_client: redis.Redis | None = None


# A slow or unreachable Redis fails a call in 2 s instead of hanging it: the turn worker
# runs 16 turns on one event loop, where these sync calls (slot, flags, in-progress
# mirror) run, so one stalled read would freeze them all. Nothing on this
# client blocks server-side (no BLPOP-style command; redis-py locks poll client-side).
REDIS_SOCKET_TIMEOUT_S = 2


def get_redis() -> redis.Redis:
    """Get or create a singleton Redis client."""
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(
            settings.redis_url, decode_responses=True,
            socket_timeout=REDIS_SOCKET_TIMEOUT_S, socket_connect_timeout=REDIS_SOCKET_TIMEOUT_S,
        )
    return _redis_client


_ACQUIRE_SCRIPT = """
local user_key = KEYS[1]
local session_key = KEYS[2]
local rescue_key = KEYS[3]
local edit_key = KEYS[4]
local busy_key = KEYS[5]
local session_id = ARGV[1]
local task_id = ARGV[2]
local max_concurrent = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])

if redis.call('EXISTS', rescue_key) == 1 then
  return -1
end
if redis.call('EXISTS', edit_key) == 1 then
  return -2
end
if redis.call('EXISTS', busy_key) == 1 then
  return -3
end
if redis.call('SISMEMBER', user_key, session_id) == 1 then
  return -4
end
if redis.call('SCARD', user_key) >= max_concurrent then
  return -5
end
redis.call('SADD', user_key, session_id)
redis.call('EXPIRE', user_key, ttl)
redis.call('SET', session_key, task_id, 'EX', ttl)
return 1
"""


def acquire_user_task_reason(user_id: str, session_id: str, task_id: str) -> int:
    """Atomic slot result: 1 acquired; -1 rescue, -2 edit, -3 busy,
    -4 same session, -5 global cap."""
    r = get_redis()
    user_key = f"task:user:{user_id}"
    session_key = f"task:session:{session_id}"
    result = int(r.eval(
        _ACQUIRE_SCRIPT, 5, user_key, session_key, f"task:rescue:{session_id}",
        f"task:edit:{session_id}", f"adk:session:busy:{session_id}",
        session_id, task_id, CHAT_MAX_CONCURRENT, TASK_TTL,
    ))
    if result == 1:
        logger.info(f"[TASK_REDIS] Acquired task slot user={user_id} session={session_id} task={task_id}")
    return result


def try_acquire_user_task(user_id: str, session_id: str, task_id: str) -> bool:
    """Whether this task acquired a slot; preserve the boolean caller contract."""
    return acquire_user_task_reason(user_id, session_id, task_id) == 1


EDIT_LEASE_TTL = 60
_ACQUIRE_EDIT_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 or redis.call('EXISTS', KEYS[2]) == 1
   or redis.call('EXISTS', KEYS[4]) == 1 then
  return 0
end
if redis.call('SET', KEYS[3], ARGV[1], 'NX', 'EX', ARGV[2]) then
  return 1
end
return -1
"""
_RENEW_EDIT_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('EXPIRE', KEYS[1], ARGV[2])
"""
_RELEASE_EDIT_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('DEL', KEYS[1])
"""


def acquire_edit_lease(session_id: str, token: str, ttl: int = EDIT_LEASE_TTL) -> int:
    """1 acquired, 0 generation/rescue active, -1 another editor owns it."""
    return int(get_redis().eval(
        _ACQUIRE_EDIT_SCRIPT, 4,
        f"task:session:{session_id}", f"task:rescue:{session_id}",
        f"task:edit:{session_id}", f"adk:session:busy:{session_id}", token, ttl,
    ))


_RENEW_TASK_SLOT_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('EXPIRE', KEYS[1], ARGV[2])
redis.call('EXPIRE', KEYS[2], ARGV[2])
return 1
"""


def renew_task_slot(user_id: str, session_id: str, task_id: str) -> bool:
    """Renew only the still-owned slot and the user's concurrency set."""
    return bool(get_redis().eval(
        _RENEW_TASK_SLOT_SCRIPT, 2,
        f"task:session:{session_id}", f"task:user:{user_id}",
        task_id, TASK_TTL,
    ))


def renew_edit_lease(session_id: str, token: str, ttl: int = EDIT_LEASE_TTL) -> bool:
    return bool(get_redis().eval(_RENEW_EDIT_SCRIPT, 1, f"task:edit:{session_id}", token, ttl))


def release_edit_lease(session_id: str, token: str) -> bool:
    return bool(get_redis().eval(_RELEASE_EDIT_SCRIPT, 1, f"task:edit:{session_id}", token))


def edit_lease_owned(session_id: str, token: str) -> bool:
    return get_redis().get(f"task:edit:{session_id}") == token


def get_user_active_sessions(user_id: str) -> list[str]:
    """Get the set of session IDs currently running a chat task for a user."""
    return list(get_redis().smembers(f"task:user:{user_id}"))


def get_session_task(session_id: str) -> str | None:
    """Get active task ID for a session, or None."""
    return get_redis().get(f"task:session:{session_id}")


_RELEASE_SCRIPT = """
local user_key = KEYS[1]
local session_key = KEYS[2]
local session_id = ARGV[1]
local task_id = ARGV[2]

if task_id ~= '' and redis.call('GET', session_key) ~= task_id then
  return 0
end
redis.call('SREM', user_key, session_id)
redis.call('DEL', session_key)
return 1
"""


def clear_task_keys(user_id: str, session_id: str, task_id: str | None = None) -> bool:
    """Release this session's slot, optionally only if ``task_id`` still owns it.

    Cancelling a run revokes the Celery task and clears these keys straight away
    so the user can send again — but the revoked worker is still unwinding, and
    used to clear the keys a SECOND time from its own handler. If the user had
    already sent a replacement message by then, that second clear released the
    NEW run's slot: two runs on one session, both appending to the same ADK
    transcript.

    Passing the task id makes the release compare-and-delete, so a late clear
    from a dead run cannot touch a slot that has since been re-acquired. Called
    without one (e2e cleanup, stale-slot reaping) it is unconditional, as
    before. Returns whether the slot was actually released.
    """
    released = get_redis().eval(
        _RELEASE_SCRIPT, 2,
        f"task:user:{user_id}", f"task:session:{session_id}",
        session_id, task_id or "",
    )
    if released:
        logger.info(f"[TASK_REDIS] Cleared task keys user={user_id} session={session_id}")
    else:
        logger.info(
            f"[TASK_REDIS] Skipped clearing task keys user={user_id} session={session_id} "
            f"— slot no longer owned by task={task_id}"
        )
    return bool(released)


CANCEL_FLAG_TTL = 60  # 1 minute — enough for task exception handler to check


def set_task_cancelled(task_id: str) -> None:
    """Mark a task as user-cancelled so the exception handler skips error logging."""
    get_redis().set(f"task:cancelled:{task_id}", "1", ex=CANCEL_FLAG_TTL)


def is_task_cancelled(task_id: str) -> bool:
    """Check if a task was cancelled by the user."""
    return bool(get_redis().get(f"task:cancelled:{task_id}"))


# A cancelled run keeps writing for a moment after the cancel frees its slot: its
# SIGTERM handler rescues the partial output into the session. A turn sent inside
# that window would run beside it — two runs on one session. The hold is what a new turn waits on; the rescue releases it, and
# the TTL bounds it when the run died without getting that far.
RESCUE_HOLD_TTL = 60

_RELEASE_HOLD_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


def hold_for_rescue(session_id: str, task_id: str) -> None:
    """Mark ``session_id`` busy until ``task_id``'s cancel handler has finished."""
    get_redis().set(f"task:rescue:{session_id}", task_id, ex=RESCUE_HOLD_TTL)


def release_rescue_hold(session_id: str, task_id: str) -> None:
    """Release the hold, only if ``task_id`` is the run that holds it.

    Never raises: it runs inside the task's SIGTERM handler, where an exception
    would replace the SystemExit the worker needs — the TTL covers a miss.
    """
    try:
        get_redis().eval(_RELEASE_HOLD_SCRIPT, 1, f"task:rescue:{session_id}", task_id)
    except Exception:
        logger.warning(f"[TASK_REDIS] Rescue hold release failed session={session_id}", exc_info=True)


def rescue_hold_task(session_id: str) -> str | None:
    """The task whose rescue holds ``session_id``, if one does."""
    return get_redis().get(f"task:rescue:{session_id}")


def is_rescue_pending(session_id: str) -> bool:
    """Whether a cancelled run is still writing into ``session_id``."""
    return bool(rescue_hold_task(session_id))


_CLAIM_ORPHAN_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
if not redis.call('SET', KEYS[2], '1', 'NX', 'EX', ARGV[2]) then
  return 0
end
redis.call('SET', KEYS[3], ARGV[1], 'EX', ARGV[3])
return 1
"""

_EXTEND_ORPHAN_HOLD_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
  return 0
end
return redis.call('EXPIRE', KEYS[1], ARGV[2])
"""


def claim_orphan_rescue(session_id: str, task_id: str, claim_ttl: int, hold_ttl: int) -> bool:
    """Atomically claim this still-current task and block replacement turns."""
    return bool(get_redis().eval(
        _CLAIM_ORPHAN_SCRIPT, 3,
        f"task:session:{session_id}", f"task:orphaned:{task_id}",
        f"task:rescue:{session_id}", task_id, claim_ttl, hold_ttl,
    ))


_CLAIM_SLOTLESS_ORPHAN_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
if redis.call('EXISTS', KEYS[3]) == 1 then return 0 end
if redis.call('EXISTS', KEYS[4]) == 0 or redis.call('EXISTS', KEYS[5]) == 1 then return 0 end
local busy_ttl = redis.call('TTL', KEYS[2])
if busy_ttl <= 0 or busy_ttl > tonumber(ARGV[2]) then return 0 end
if not redis.call('SET', KEYS[6], '1', 'NX', 'EX', ARGV[3]) then return 0 end
redis.call('SET', KEYS[3], ARGV[1], 'EX', ARGV[4])
return 1
"""


def claim_slotless_orphan_rescue(session_id: str, task_id: str, *, max_busy_ttl: int,
                                 claim_ttl: int, hold_ttl: int) -> bool:
    """Claim a dead runner after its slot expires, with heartbeat and age proof."""
    return bool(get_redis().eval(
        _CLAIM_SLOTLESS_ORPHAN_SCRIPT, 6,
        f"task:session:{session_id}", f"adk:session:busy:{session_id}",
        f"task:rescue:{session_id}", f"task:hbseen:{task_id}",
        f"task:hb:{task_id}", f"task:orphaned:{task_id}",
        task_id, max_busy_ttl, claim_ttl, hold_ttl,
    ))


def extend_orphan_rescue_hold(session_id: str, task_id: str, hold_ttl: int) -> bool:
    """A delayed rescue only runs while its own hold still protects the session."""
    return bool(get_redis().eval(
        _EXTEND_ORPHAN_HOLD_SCRIPT, 1,
        f"task:rescue:{session_id}", task_id, hold_ttl,
    ))


PUBLISH_TASK_TTL = 600  # 10 minutes
PUBLISH_RESULT_TTL = 300  # 5 minutes
PUBLISH_MAX_CONCURRENT = 5


def try_acquire_publish_task(user_id: str, task_id: str) -> bool:
    """Add a publish task to the user's active set. Returns False if at limit (5)."""
    r = get_redis()
    key = f"publish:user:{user_id}"
    pipe = r.pipeline()
    pipe.scard(key)
    pipe.sadd(key, task_id)
    results = pipe.execute()
    current_count = results[0]
    if current_count >= PUBLISH_MAX_CONCURRENT:
        r.srem(key, task_id)
        logger.warning(f"[PUBLISH_REDIS] User {user_id} at publish limit ({PUBLISH_MAX_CONCURRENT})")
        return False
    r.expire(key, PUBLISH_TASK_TTL)
    logger.info(f"[PUBLISH_REDIS] Acquired publish slot user={user_id} task={task_id} ({current_count + 1}/{PUBLISH_MAX_CONCURRENT})")
    return True


def get_user_publish_tasks(user_id: str) -> set[str]:
    """Get all active publish task IDs for a user."""
    return get_redis().smembers(f"publish:user:{user_id}")


def clear_publish_task(user_id: str, task_id: str) -> None:
    """Remove a publish task from the user's active set."""
    r = get_redis()
    r.srem(f"publish:user:{user_id}", task_id)
    logger.info(f"[PUBLISH_REDIS] Cleared publish task user={user_id} task={task_id}")


def set_publish_result(task_id: str, result: dict) -> None:
    """Store a publish task result in Redis."""
    r = get_redis()
    r.set(f"publish:result:{task_id}", json.dumps(result), ex=PUBLISH_RESULT_TTL)
    logger.info(f"[PUBLISH_REDIS] Set result task={task_id} status={result.get('status')}")


def get_publish_result(task_id: str) -> dict | None:
    """Get a publish task result from Redis, or None."""
    r = get_redis()
    data = r.get(f"publish:result:{task_id}")
    if data:
        return json.loads(data)
    return None
