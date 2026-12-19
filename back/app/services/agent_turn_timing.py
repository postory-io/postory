"""One timing event per finished agent turn: where its wall time went.

Failures and stops have their own events (``agent_request_failed`` /
``agent_request_cancelled``); a finished turn had none, so a slow turn could be
read only from ADK event timestamps, which are node START times. The stages:

- ``queue_ms``: dispatch (``TURN_RECORD_KEY.started_at``, ``services/sessions/chat``)
  to the Celery task's start;
- ``boot_ms``: the task's start to ``run_agent``'s (runner reset, the new loop);
- ``setup_ms``: ``run_agent``'s start to the runner's first event, of which
  ``setup_state_ms`` reads the session's state and sets the busy flag,
  ``setup_runner_ms`` gets the Runner (a kept graph, or the model rows' read and the
  graph's build) and the rest is ADK's own start (the session load, the user
  event's append, the first node);
- ``run_ms``: the first event to the last; ``merge_ms``: the post-run merge;
- ``teardown_ms``: ``run_agent``'s return to the record (the loop's teardown);
- ``record_ms``: the billing record until the task keys are cleared (the turn's
  end as the chat reads it); ``total_ms``: the task's start to that point;
- ``link_extract_ms`` / ``link_prefetch_saved_ms`` when a link was extracted.

Ids, a surface and a mode slug only: never message or post text.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from app.agents.shared.constants import TURN_RECORD_KEY
from app.services.analytics import capture as analytics_capture

logger = logging.getLogger(__name__)

EVENT = "agent_turn_timing"


def _ms(start: Optional[float], end: Optional[float]) -> Optional[int]:
    return round((end - start) * 1000) if start is not None and end is not None else None


class RunClock:
    """``run_agent``'s own marks, returned with its result as ``timing``."""

    def __init__(self, session_id: str) -> None:
        from app.agents.graph.pipeline.link_prefetch import pop_link_timing

        pop_link_timing(session_id)  # a link timing an earlier, failed turn left
        self.started = time.monotonic()
        self.runner_wanted: Optional[float] = None
        self.runner_ready: Optional[float] = None
        self.first_event: Optional[float] = None
        self.ran: Optional[float] = None

    def runner_wanted_now(self) -> None:
        self.runner_wanted = time.monotonic()

    def runner_ready_now(self) -> None:
        self.runner_ready = time.monotonic()

    def event(self) -> None:
        if self.first_event is None:
            self.first_event = time.monotonic()

    def run_done(self) -> None:
        self.ran = time.monotonic()

    def report(self, state: Any) -> dict[str, Any]:
        """The marks (monotonic) and the turn's facts read from its state at the start."""
        state = state or {}
        turn = state.get(TURN_RECORD_KEY)
        mode = state.get("mode")
        return {
            "run_started": self.started, "first_event": self.first_event, "ran": self.ran,
            "runner_wanted": self.runner_wanted, "runner_ready": self.runner_ready,
            "merged": time.monotonic(),
            "dispatched_at": turn.get("started_at") if isinstance(turn, dict) else None,
            "surface": state.get("surface"),
            "mode": mode.get("slug") if isinstance(mode, dict) else None,
            "studio_source": state.get("studio_source"),
        }


def capture_turn_timing(
    *, user_id: str, session_id: str, task_id: str, outcome: str, task_started: float,
    task_started_wall: float, recorded: float, cleared: float, timing: dict[str, Any],
    billable: bool = True,
) -> None:
    """Send ``agent_turn_timing``; a turn whose run returned no marks sends what it has."""
    from app.agents.graph.pipeline.link_prefetch import pop_link_timing

    dispatched_at = timing.get("dispatched_at")
    run_started, first_event = timing.get("run_started"), timing.get("first_event")
    ran, merged = timing.get("ran"), timing.get("merged")
    properties: dict[str, Any] = {
        "session_id": session_id,
        "task_id": task_id,
        "outcome": outcome,
        "billable": billable,
        "surface": timing.get("surface"),
        "mode": timing.get("mode"),
        "studio_source": timing.get("studio_source"),
        "queue_ms": (
            round((task_started_wall - float(dispatched_at)) * 1000)
            if isinstance(dispatched_at, (int, float)) else None
        ),
        "boot_ms": _ms(task_started, run_started),
        "setup_ms": _ms(run_started, first_event),
        "setup_state_ms": _ms(run_started, timing.get("runner_wanted")),
        "setup_runner_ms": _ms(timing.get("runner_wanted"), timing.get("runner_ready")),
        "run_ms": _ms(first_event, ran),
        "merge_ms": _ms(ran, merged),
        "teardown_ms": _ms(merged, recorded),
        "record_ms": _ms(recorded, cleared),
        "total_ms": _ms(task_started, cleared),
        **pop_link_timing(session_id),
    }
    logger.info("[TURN_TIMING] %s", properties)
    analytics_capture(distinct_id=user_id, event=EVENT, properties=properties)
