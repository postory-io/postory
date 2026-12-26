"""Record the chat turns a route queues instead of pushing them to Redis.

Each record keeps the shape the old Celery dispatch had, ``{"args": [session_id,
user_id, message, model_slug], "task_id": ...}``, plus the queued ``payload``.
"""

from __future__ import annotations

import json

import pytest


def record_turns(monkeypatch: pytest.MonkeyPatch, enqueue=None) -> list[dict]:
    """Patch ``turn_queue.enqueue`` (read through the module by every caller); ``enqueue``
    replaces the recorder (a test's failing push)."""
    from app.services import turn_queue

    calls: list[dict] = []

    def _record(payload: str) -> None:
        p = json.loads(payload)
        calls.append({"args": [p["session_id"], p["user_id"], p["message"], p.get("model_slug")],
                      "task_id": p["task_id"], "payload": p})

    monkeypatch.setattr(turn_queue, "enqueue", enqueue or _record)
    monkeypatch.setattr(turn_queue, "has_room", lambda: True)  # never the shared Redis's own queue
    return calls


async def run_queued_turns(worker_id: str = "w-test") -> list[str]:
    """Claim and run every queued turn as a turn worker would — its liveness beat once,
    then ``turn.run_turn`` — and return the states they ended in."""
    from app.services import turn_queue as q
    from app.services.task_redis import get_redis
    from app.turn_worker import turn
    from app.turn_worker.liveness import HeldTurn, Liveness

    r = get_redis()
    ended = []
    while raw := r.lmove(q.QUEUE_KEY, q.processing_key(worker_id), "RIGHT", "LEFT"):
        payload = json.loads(raw)
        if not await turn.claim(payload, raw, worker_id):
            continue
        held = [HeldTurn(payload["task_id"], payload["session_id"], str(payload["user_id"]))]
        Liveness(worker_id, lambda: held).beat_once()
        ended.append(await turn.run_turn(payload, raw, worker_id))
    return ended


def set_turn_state(r, task_id: str, state: str, error: str | None = None, worker: str | None = None) -> None:
    """Write a turn's ``turn_queue`` record as the queue and the turn worker leave it (a
    queued turn with no record is ``unrecorded``: write none)."""
    from app.services import turn_queue

    r.hset(turn_queue.state_key(task_id), mapping={
        "state": state, **({"error": error} if error else {}), **({"worker": worker} if worker else {}),
    })
