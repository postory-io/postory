"""The chat turn queue and each turn's lifecycle, in Redis.

One home for where a turn waits and what state it is in. A turn is a payload
``{task_id, session_id, user_id, message, model_slug, enqueued_at}`` in ``turns:queue``
(a list: ``LPUSH`` here, the turn worker's ``BLMOVE`` from the other end into its own
``turns:processing:{worker_id}``), and a hash ``turn:state:{task_id}`` holding its state
(``queued`` → ``running`` → ``done`` | ``failed``, or ``queued`` → ``cancelled``), the
payload, its session, user and the worker that claimed it.

Every transition is one Lua script, so a reader never sees half of one: the enqueue
writes the state before the push (a fast consumer never meets a turn with no record),
the claim, the cancel and the finish are compare-and-set on the state. ``queued`` and
``running`` carry no TTL (a turn waiting an hour is still there); only a terminal
state expires, after ``TERMINAL_TTL`` (Celery's old ``result_expires``).

A slot token starting ``sync:`` is work the API itself runs while holding the
session's slot (Customize post preparing its chat before it enqueues the turn):
``running`` while its heartbeat lives (``agent_task_liveness.stale_reason``).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Optional

from app.services.task_redis import TASK_TTL, get_redis

logger = logging.getLogger(__name__)

QUEUE_KEY = "turns:queue"
PROCESSING_PREFIX = "turns:processing:"
STATE_PREFIX = "turn:state:"
CANCEL_PENDING_PREFIX = "turn:cancel_pending:"
CANCEL_CLAIM_PREFIX = "turn:cancel_claim:"
#: Every turn worker that ever claimed a turn and was not yet recovered or exited cleanly.
WORKERS_KEY = "turnworkers"
ALIVE_PREFIX = "turnworker:alive:"
#: Set by a rollback (``scripts/turn_deploy refuse on``): no new turn is accepted while the queue drains.
REFUSE_KEY = "turns:refuse"

#: The longest the queue grows before a send is refused (the chat's own busy answer).
TURN_QUEUE_MAX = 200
TERMINAL_TTL = 3600
#: A Stop's API side closes a queued turn within this; past it the sweep does.
CANCEL_CLAIM_TTL = 60
#: Who closes a cancelled queued turn (the claim's value): the Stop's request, else the sweep.
CANCEL_CLAIM_API, CANCEL_CLAIM_SWEEP = "api", "sweep"
#: How long a queued turn's Stop holds the session while it is closed.
CANCEL_HOLD_TTL = 300
BEGUN_TTL = TASK_TTL * 2

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
TERMINAL = (DONE, FAILED, CANCELLED)


def state_key(task_id: str) -> str:
    return STATE_PREFIX + task_id


def processing_key(worker_id: str) -> str:
    return PROCESSING_PREFIX + worker_id


def alive_key(worker_id: str) -> str:
    return ALIVE_PREFIX + worker_id


class TurnQueueFull(Exception):
    """The queue is at ``TURN_QUEUE_MAX`` (or a rollback drains it): the send is refused."""


def make_payload(task_id: str, session_id: str, user_id: str, message: str,
                 model_slug: Optional[str], generation_id: Any = None) -> str:
    """``generation_id``: the post generation whose turn it is (``post_generations``), in the
    payload only then."""
    return json.dumps({
        "task_id": task_id, "session_id": session_id, "user_id": str(user_id),
        "message": message, "model_slug": model_slug, "enqueued_at": time.time(),
        **({"generation_id": str(generation_id)} if generation_id is not None else {}),
    })


_ENQUEUE = """
if redis.call('EXISTS', KEYS[3]) == 1 then return -2 end
if redis.call('LLEN', KEYS[2]) >= tonumber(ARGV[4]) then return -1 end
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
if ARGV[5] ~= '' then
  if redis.call('GET', KEYS[4]) ~= ARGV[5] then return -3 end
  local ttl = redis.call('TTL', KEYS[4])
  if ttl < 1 then ttl = tonumber(ARGV[6]) end
  redis.call('SET', KEYS[4], ARGV[7], 'EX', ttl)
end
redis.call('HSET', KEYS[1], 'state', 'queued', 'session_id', ARGV[2], 'user_id', ARGV[3], 'payload', ARGV[1])
redis.call('LPUSH', KEYS[2], ARGV[1])
return 1
"""


def has_room() -> bool:
    """Whether a turn would be accepted now (checked before the send writes anything)."""
    r = get_redis()
    pipe = r.pipeline()
    pipe.exists(REFUSE_KEY)
    pipe.llen(QUEUE_KEY)
    refused, length = pipe.execute()
    return not refused and int(length) < TURN_QUEUE_MAX


def enqueue(payload: str, *, swap_slot_from: str | None = None) -> None:
    """Record the turn ``queued`` and push it, in one script. ``swap_slot_from``: the
    ``sync:`` token the API held the session's slot with while it prepared the chat;
    the slot passes to the turn in the same script. Raises ``TurnQueueFull``."""
    data = json.loads(payload)
    task_id, session_id = data["task_id"], data["session_id"]
    result = int(get_redis().eval(
        _ENQUEUE, 4, state_key(task_id), QUEUE_KEY, REFUSE_KEY, f"task:session:{session_id}",
        payload, session_id, data["user_id"], TURN_QUEUE_MAX, swap_slot_from or "", TASK_TTL, task_id,
    ))
    if result in (-1, -2):
        raise TurnQueueFull("refused" if result == -2 else "full")
    if result == -3:
        raise RuntimeError(f"slot of session {session_id} no longer held by {swap_slot_from}")
    if result == 0:
        logger.warning("[TURN_QUEUE] turn %s already enqueued", task_id)
    else:
        logger.info("[TURN_QUEUE] queued task=%s session=%s", task_id, session_id)


_CLAIM_START = """
local s = redis.call('HGET', KEYS[1], 'state')
if not s then return 'missing' end
if s ~= 'queued' then return s end
if redis.call('EXISTS', KEYS[2]) == 1 then return 'cancel_flag' end
if redis.call('GET', KEYS[3]) ~= ARGV[1] then return 'not_owner' end
redis.call('HSET', KEYS[1], 'state', 'running', 'worker', ARGV[2], 'started_at', ARGV[4])
redis.call('SET', KEYS[4], '1', 'EX', ARGV[3])
return 'claimed'
"""


def claim_start(task_id: str, session_id: str, worker_id: str) -> str:
    """``queued`` → ``running`` for ``worker_id``, only while no Stop flag is set and the
    session's slot is this turn's. ``claimed`` on success; else the reason: the state it
    is in (another claim won, a Stop's cancel won), ``cancel_flag`` (a Stop is landing),
    ``not_owner`` (the slot is gone) or ``missing`` (no record). Sets ``task:begun``
    with the transition: a turn is begun exactly when it left ``queued`` by a claim."""
    return str(get_redis().eval(
        _CLAIM_START, 4, state_key(task_id), f"task:cancelled:{task_id}",
        f"task:session:{session_id}", f"task:begun:{task_id}",
        task_id, worker_id, BEGUN_TTL, time.time(),
    ))


_CANCEL = """
local s = redis.call('HGET', KEYS[1], 'state')
if not s then return 'missing' end
if s ~= 'queued' then return s end
redis.call('HSET', KEYS[1], 'state', 'cancelled')
redis.call('EXPIRE', KEYS[1], ARGV[4])
redis.call('SET', KEYS[2], redis.call('HGET', KEYS[1], 'payload'))
redis.call('SET', KEYS[6], ARGV[6], 'EX', ARGV[5])
redis.call('SET', KEYS[3], ARGV[1], 'EX', ARGV[3])
if redis.call('GET', KEYS[5]) == ARGV[1] then
  redis.call('SREM', KEYS[4], ARGV[2])
  redis.call('DEL', KEYS[5])
end
return 'queued'
"""


def cancel(task_id: str, session_id: str, user_id: str) -> str:
    """A Stop: ``queued`` → ``cancelled``, and in the same script the session held
    (``task:rescue``) until the turn is closed, ``turn:cancel_pending`` written with its
    payload for whoever closes it (``finish_cancel``; the sweep, if this API dies first),
    and the slot released. Returns ``queued`` when it cancelled a queued turn, else the
    state it found (``running``: the turn's worker stops it on its flag) or ``missing``."""
    return str(get_redis().eval(
        _CANCEL, 6, state_key(task_id), CANCEL_PENDING_PREFIX + task_id, f"task:rescue:{session_id}",
        f"task:user:{user_id}", f"task:session:{session_id}", CANCEL_CLAIM_PREFIX + task_id,
        task_id, session_id, CANCEL_HOLD_TTL, TERMINAL_TTL, CANCEL_CLAIM_TTL, CANCEL_CLAIM_API,
    ))


_FINISH = """
local s = redis.call('HGET', KEYS[1], 'state')
local allowed = false
for i = 4, #ARGV do
  if (s or 'missing') == ARGV[i] then allowed = true end
end
if not allowed then return s or 'missing' end
redis.call('HSET', KEYS[1], 'state', ARGV[1], 'error', ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 'ok'
"""


def finish(task_id: str, status: str, user_message: str | None = None,
           from_states: tuple[str, ...] = (RUNNING,)) -> bool:
    """CAS ``from_states`` (``running``) → ``status`` (``done`` | ``failed``), with the
    error the chat shows; the terminal state expires after ``TERMINAL_TTL``. ``missing``
    in ``from_states`` writes a state for a turn that had none."""
    return get_redis().eval(
        _FINISH, 1, state_key(task_id), status, user_message or "", TERMINAL_TTL, *from_states,
    ) == "ok"


def remove_processing(worker_id: str, payload: str) -> None:
    """Drop the turn from the worker's processing list (idempotent)."""
    get_redis().lrem(processing_key(worker_id), 0, payload)


_REQUEUE = """
if redis.call('HGET', KEYS[3], 'state') ~= 'queued' then return 0 end
if redis.call('LREM', KEYS[1], 0, ARGV[1]) == 0 then return 0 end
redis.call('RPUSH', KEYS[2], ARGV[1])
return 1
"""


def requeue(worker_id: str, payload: str) -> bool:
    """A dead worker's never-claimed turn back to the head of the queue (next out)."""
    task_id = json.loads(payload)["task_id"]
    return bool(get_redis().eval(
        _REQUEUE, 3, processing_key(worker_id), QUEUE_KEY, state_key(task_id), payload,
    ))


_LOST = """
if redis.call('HGET', KEYS[1], 'state') ~= 'queued' then return 0 end
local raw = redis.call('HGET', KEYS[1], 'payload')
if not raw then return 0 end
if redis.call('LPOS', KEYS[2], raw) then return 0 end
for _, w in ipairs(redis.call('SMEMBERS', KEYS[3])) do
  if redis.call('LPOS', ARGV[1] .. w, raw) then return 0 end
end
return 1
"""


def queued_turn_lost(task_id: str) -> bool:
    """A ``queued`` turn that is neither waiting in the queue nor held by a worker: it
    can never run (the only test of a stale queued turn — its age is none)."""
    return bool(get_redis().eval(_LOST, 3, state_key(task_id), QUEUE_KEY, WORKERS_KEY, PROCESSING_PREFIX))


@dataclass
class TurnStatus:
    """A turn's state as every reader takes it (``state`` one of the five, ``error`` a
    failed turn's chat line; ``unrecorded``: the slot names a turn with no record — the
    send holds the slot and has not enqueued yet, or the record is lost — read ``queued``,
    and ``agent_task_liveness.stale_reason`` bounds it by the slot's age)."""

    state: str
    error: Optional[str] = None
    unrecorded: bool = False
    worker: Optional[str] = None


def status(task_id: str) -> TurnStatus:
    """The turn's state. A ``sync:`` slot token is the API's own work: ``running``."""
    if task_id.startswith("sync:"):
        return TurnStatus(RUNNING)
    record = get_redis().hgetall(state_key(task_id))
    if record:
        return TurnStatus(record.get("state") or FAILED, record.get("error") or None,
                          worker=record.get("worker") or None)
    return TurnStatus(QUEUED, unrecorded=True)


def worker_alive(worker_id: Optional[str]) -> bool:
    return bool(worker_id) and bool(get_redis().exists(alive_key(worker_id)))


def queued_payloads() -> list[dict[str, Any]]:
    """The turns waiting in the queue, oldest first (the sweep renews their slots)."""
    out = []
    for raw in reversed(get_redis().lrange(QUEUE_KEY, 0, -1)):
        try:
            out.append(json.loads(raw))
        except ValueError:
            logger.error("[TURN_QUEUE] unreadable queued payload %r", raw[:200])
    return out


def running_count() -> dict[str, int]:
    """What a deploy's drain waits on (``scripts/turn_deploy``): the queue's length, the
    turns each worker's processing list holds — a dead worker's too, until the sweep has
    recovered them (``dead:<id>``) — and the Stops of queued turns not yet closed."""
    r = get_redis()
    counts = {"queued": int(r.llen(QUEUE_KEY)), "cancels": len(pending_cancels())}
    for worker_id in r.smembers(WORKERS_KEY):
        held = int(r.llen(processing_key(worker_id)))
        alive = bool(r.exists(alive_key(worker_id)))
        if alive or held:
            counts[worker_id if alive else f"dead:{worker_id}"] = held
    return counts


def start_cancel_claim(task_id: str) -> bool:
    """The sweep's turn at closing a Stop the API left half-done: only once the API's
    own claim (``CANCEL_CLAIM_TTL``, renewed while it closes) has lapsed."""
    return bool(get_redis().set(CANCEL_CLAIM_PREFIX + task_id, CANCEL_CLAIM_SWEEP, nx=True,
                                ex=CANCEL_CLAIM_TTL * 2))


_RENEW_CLAIM = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('EXPIRE', KEYS[1], ARGV[2]) end
return 0
"""


@contextmanager
def cancel_claim_held(task_id: str, owner: str):
    """Keep ``owner``'s claim on closing this cancelled turn alive while the block runs: a
    slow close is never joined by a second closer that found the first one's claim lapsed."""
    key, ttl = CANCEL_CLAIM_PREFIX + task_id, CANCEL_CLAIM_TTL * (2 if owner == CANCEL_CLAIM_SWEEP else 1)
    stop = threading.Event()

    def renew() -> None:
        while not stop.wait(CANCEL_CLAIM_TTL / 3):
            try:
                get_redis().eval(_RENEW_CLAIM, 1, key, owner, ttl)
            except Exception:  # noqa: BLE001 — the next tick tries again
                logger.warning("[TURN_QUEUE] cancel claim renewal failed task=%s", task_id, exc_info=True)

    threading.Thread(target=renew, name=f"cancel-claim:{task_id}", daemon=True).start()
    try:
        yield
    finally:
        stop.set()


_TAKE_CANCEL_HOLD = """
local hold = redis.call('GET', KEYS[1])
if hold == ARGV[1] then redis.call('EXPIRE', KEYS[1], ARGV[2]) return 1 end
if hold then return 0 end
local slot = redis.call('GET', KEYS[2])
if slot and slot ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""


def take_cancel_hold(session_id: str, task_id: str) -> bool:
    """The session held for closing this cancelled turn: its own hold renewed, or taken
    again (a retry after it lapsed) while no newer turn holds its slot. A newer turn that
    already ended left no slot: the rescue reads the session's turn record for that
    (``agent_run_rescue._close_superseded``)."""
    return bool(get_redis().eval(_TAKE_CANCEL_HOLD, 2, f"task:rescue:{session_id}",
                                 f"task:session:{session_id}", task_id, CANCEL_HOLD_TTL))


def cancel_pending(task_id: str) -> Optional[dict[str, Any]]:
    raw = get_redis().get(CANCEL_PENDING_PREFIX + task_id)
    return json.loads(raw) if raw else None


def end_cancel(task_id: str) -> None:
    r = get_redis()
    r.delete(CANCEL_PENDING_PREFIX + task_id, CANCEL_CLAIM_PREFIX + task_id)


def pending_cancels() -> list[str]:
    return [str(k).removeprefix(CANCEL_PENDING_PREFIX)
            for k in get_redis().scan_iter(match=CANCEL_PENDING_PREFIX + "*", count=200)]


__all__ = [
    "CANCELLED", "DONE", "FAILED", "QUEUED", "QUEUE_KEY", "REFUSE_KEY", "RUNNING",
    "TERMINAL", "TURN_QUEUE_MAX", "TurnQueueFull", "TurnStatus", "WORKERS_KEY", "alive_key", "cancel",
    "claim_start", "enqueue", "finish", "has_room", "make_payload", "processing_key", "queued_payloads",
    "queued_turn_lost", "remove_processing", "requeue", "running_count", "status", "worker_alive",
]
