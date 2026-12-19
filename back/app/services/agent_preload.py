"""The turn worker's warmup and its readiness, without model calls."""

import importlib
import json
import logging
import os
import pkgutil
import time
from pathlib import Path

from app.services.agent_preload_edition import FIRST_TURN
from app.services.llm import direct_routes

READY_DIRECTORY = Path("/tmp/postory-agent-preload")
READY_FILE = READY_DIRECTORY / "turn-worker.json"
#: The marker is rewritten on every liveness beat (10 s): older than this, the worker is stuck.
READY_FRESH_S = 30.0
# Imported, never built or called: no DB or model call. A module-level fast_model() (graph.consultant)
# may read its direct routes' keys at import (`direct_routes.claude_model`; RetryingLiteLlm re-reads
# them at call time). agent_runner reaches
# the graph lazily (app.agents.graph resolves build_root_workflow on first use,
# PEP 562), so without its defining module here the first turn paid the graph import
# on the shared event loop (local 0.2-0.4 s, prod ~1.3 s). asyncpg
# is the driver ADK's session engine loads when a turn builds it. The direct routes' modules
# (`direct_routes.PRELOAD_MODULES`): a turn's first helper call (reply language, link summary,
# posting language, web search) imported them inside a coroutine, stalling the event loop.
PRELOAD_MODULES = (
    "app.services.agent_runner", "app.agents.graph.workflow", "asyncpg", *direct_routes.PRELOAD_MODULES,
)
#: Every module of these packages, and these modules, too: what a first turn imported inside its functions (a traced
#: turn). A container holds no bytecode of app/, so each one compiled on the loop (prod 200-250 ms a time).
PRELOAD_PACKAGES = (
    "app.agents", "app.turn_worker", "app.services.sessions", "app.services.connectors",
    "app.services.chat_attachments",
)
PRELOAD_FIRST_TURN = (
    "app.services.turn_finish", "app.services.studio_plan", "app.services.studio_plan_group",
    "app.services.studio_replies", "app.services.studio_drafts", "app.services.voice_corpus",
    "app.services.bluesky.publish", "app.services.publish_media_networks", "app.services.studio_publish",
    "app.services.turn_recovery",
    "app.mcp.tools_renewals",
    # The edition's own (the cloud's billing: its comment says why); named there, as the open core has none of them
    # (open copy 12-19: the worker named them here and never started).
    *FIRST_TURN,
)


def preload_names() -> list[str]:
    """The modules the preload imports: the named ones, then each of :data:`PRELOAD_PACKAGES`' modules."""
    names = [*PRELOAD_MODULES, *PRELOAD_FIRST_TURN]
    for package in PRELOAD_PACKAGES:
        path = importlib.import_module(package).__path__
        names += [found.name for found in pkgutil.walk_packages(path, package + ".")
                  if not found.name.endswith("__main__")]
    return names


def process_start_ticks(pid: int) -> int:
    # comm can contain spaces or parentheses; fields after its final ')' begin
    # at state (3), so starttime (22) is offset 19.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    if fields[0] in {"Z", "X"}:
        raise ProcessLookupError(pid)
    return int(fields[19])


def preload_agent_stack(logger=None) -> int:
    """Import the agent stack once, before the worker claims a turn; its ms. Raises:
    a worker that cannot import its stack must not start."""
    logger = logger or logging.getLogger(__name__)
    started = time.monotonic()
    for name in preload_names():
        importlib.import_module(name)
    duration_ms = round((time.monotonic() - started) * 1000)
    logger.info("[PRELOAD] agent stack imported pid=%s duration_ms=%s", os.getpid(), duration_ms)
    return duration_ms


def write_ready(worker_id: str, path: Path = READY_FILE) -> None:
    """This process is ready and its liveness beats: rewritten, atomically, on each beat."""
    pid = os.getpid()
    marker = {"pid": pid, "start_ticks": process_start_ticks(pid), "worker_id": worker_id, "at": time.time()}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(marker))
    tmp.replace(path)


def readiness(path: Path = READY_FILE, now: float | None = None) -> dict:
    """Whether the marker is this container's live worker process's, and fresh."""
    try:
        marker = json.loads(path.read_text())
        pid = int(marker["pid"])
        if marker.get("start_ticks") != process_start_ticks(pid):
            return {"ready": False, "reason": "process_restarted", "pid": pid}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return {"ready": False, "reason": "no_marker"}
    age = (now if now is not None else time.time()) - float(marker.get("at") or 0)
    if age > READY_FRESH_S:
        return {"ready": False, "reason": "stale_marker", "age_s": round(age, 1), "pid": pid}
    return {"ready": True, "pid": pid, "worker_id": marker.get("worker_id"), "age_s": round(age, 1)}
