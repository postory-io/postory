"""The turn worker process: one event loop running up to ``TURN_CONCURRENCY`` chat
turns at once.

The agent stack is imported once, before the first claim. A turn is claimed only when
a slot is free (the semaphore is taken before ``BLMOVE``), so a turn never waits in
this process's memory while the queue could hand it to another worker. Each turn is
its own ``asyncio.Task``; the graphs, Runners, the ADK session service and litellm's
clients live for the process, and are closed only at its end.

SIGTERM (a deploy) and an RSS over ``RSS_LIMIT_BYTES`` drain: no new claim, the turns
running finish (each within its 540 s limit plus the 60 s it may take to unwind,
inside compose's 610 s grace), then the process exits. A turn stuck past its hard
limit keeps its keys: the worker stops claiming, lets the others finish and ends
itself; the recovery of its processing list closes the stuck turn. So does a turn whose
end could not be settled (its row unwritten, an error outside its own handling): its
entry stays in the processing list and the worker drains.

Every entry of this worker's processing list is a turn it runs, or one left for the
recovery. A ``BLMOVE`` whose answer was lost (a Redis timeout after the move) may still
have moved a turn there: before its next claim the worker reads its list and runs any
entry it does not know (:meth:`TurnWorker._adopt`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import uuid
from typing import Optional

from app.config import settings
from app.services import turn_queue, turn_threads
from app.turn_worker.liveness import HeldTurn, Liveness, Watchdog, _exit

logger = logging.getLogger(__name__)

#: Threads for the turns' blocking calls (anyio's ``run_off_loop`` and the loop's executor).
THREADS = 64
#: A graceful exit past this resident size (the container's limit is above it).
RSS_LIMIT_BYTES = int(1.6 * 1024 ** 3)
BLMOVE_TIMEOUT_S = 2


def rss_bytes() -> int:
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


class TurnWorker:
    def __init__(self, concurrency: int, worker_id: Optional[str] = None):
        self.concurrency = concurrency
        self.id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.held: dict[str, HeldTurn] = {}
        self.tasks: set[asyncio.Task] = set()
        self.draining = asyncio.Event()
        self.stuck: set[str] = set()
        #: Raw payloads of this worker's processing list it runs now, or left for the recovery.
        self.known: set[str] = set()
        #: A claim from the queue failed after it may have moved a turn: read the list first.
        self.unsure = False
        self.liveness: Optional[Liveness] = None
        self.watchdog: Optional[Watchdog] = None

    def held_turns(self) -> list[HeldTurn]:
        return list(dict(self.held).values())  # read by the liveness thread

    def drain(self, why: str) -> None:
        if not self.draining.is_set():
            logger.info("[TURN_WORKER] draining (%s): %d turn(s) running", why, len(self.tasks))
            self.draining.set()

    async def _turn(self, payload: dict, raw: str, sem: asyncio.Semaphore) -> None:
        from app.turn_worker.turn import claim, run_turn

        task_id = payload["task_id"]
        left = False
        try:
            if not await claim(payload, raw, self.id):
                self.known.discard(raw)
                return
            self.held[task_id] = HeldTurn(task_id, payload["session_id"], str(payload["user_id"]))
            ended = await run_turn(payload, raw, self.id)
            if ended is None:
                self.stuck.add(task_id)
                self.drain(f"turn {task_id} stuck past its hard limit")
                left = True
                return  # held: its keys and its processing entry stay until this process ends
            self.held.pop(task_id, None)
            self.known.discard(raw)
        except Exception:
            # Its end was not settled (a row not written, a claim or finalizer error): its entry
            # stays in the processing list, its keys renewed (held), and the worker drains so the
            # recovery settles it from what it reached once this process is gone.
            logger.error("[TURN_WORKER] turn not settled task=%s; left to the recovery", task_id, exc_info=True)
            left = True
            self.drain(f"turn {task_id} not settled")
        finally:
            if left:
                self.held.setdefault(task_id, HeldTurn(task_id, payload["session_id"], str(payload["user_id"])))
            sem.release()
            if rss_bytes() > RSS_LIMIT_BYTES:
                self.drain(f"rss {rss_bytes() >> 20} MiB")

    def _start(self, raw: str, sem: asyncio.Semaphore) -> None:
        """Run one entry of the processing list (the permit taken is the turn's)."""
        self.known.add(raw)
        try:
            payload = json.loads(raw)
            payload["task_id"], payload["session_id"]  # noqa: B018 — required fields
        except (ValueError, KeyError, TypeError):
            logger.error("[TURN_WORKER] unreadable turn payload dropped %r", raw[:200])
            turn_queue.remove_processing(self.id, raw)
            self.known.discard(raw)
            sem.release()
            return
        task = asyncio.create_task(self._turn(payload, raw, sem), name=f"turn:{payload['task_id']}")
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _adopt(self, client, sem: asyncio.Semaphore) -> bool:
        """After a failed claim: an entry of the processing list this worker does not know (the
        lost answer's turn) is run with the permit held; True when one was. Raises when the
        list cannot be read (the claim waits until it can)."""
        unknown = [raw for raw in await client.lrange(turn_queue.processing_key(self.id), 0, -1)
                   if raw not in self.known]
        if not unknown:
            self.unsure = False
            return False
        logger.warning("[TURN_WORKER] running a turn a lost claim answer moved here (%d unknown)", len(unknown))
        self._start(unknown[-1], sem)  # the oldest first (LEFT is the newest)
        return True

    async def _claim_loop(self, sem: asyncio.Semaphore) -> None:
        import redis.asyncio as aioredis

        client = aioredis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2,
                                   socket_timeout=BLMOVE_TIMEOUT_S + 3)
        processing = turn_queue.processing_key(self.id)
        try:
            while not self.draining.is_set():
                await sem.acquire()
                if self.draining.is_set():
                    sem.release()
                    break
                try:
                    if self.unsure and await self._adopt(client, sem):
                        continue
                    raw = await client.blmove(turn_queue.QUEUE_KEY, processing, BLMOVE_TIMEOUT_S,
                                              src="RIGHT", dest="LEFT")
                except Exception:
                    # The move may have happened with its answer lost: the list is read first next time.
                    self.unsure = True
                    sem.release()
                    logger.warning("[TURN_WORKER] claim from the queue failed", exc_info=True)
                    await asyncio.sleep(1)
                    continue
                if raw is None:
                    sem.release()
                    continue
                self._start(raw, sem)
        finally:
            await client.aclose()

    async def run(self) -> int:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(turn_threads.TurnTrackingExecutor(max_workers=THREADS,
                                                                    thread_name_prefix="turn"))
        from anyio import to_thread

        to_thread.current_default_thread_limiter().total_tokens = THREADS
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.drain, signal.Signals(sig).name)

        from app.services.agent_preload import write_ready
        from app.services.task_redis import get_redis

        self.watchdog = Watchdog(loop)
        ticker = asyncio.create_task(self.watchdog.ticker(), name="turn-watchdog-tick")
        self.watchdog.start()
        get_redis().sadd(turn_queue.WORKERS_KEY, self.id)
        self.liveness = Liveness(self.id, self.held_turns, on_beat=lambda: write_ready(self.id))
        self.liveness.beat_once()  # alive before the first claim; raises when Redis is down
        self.liveness.start()
        logger.info("[TURN_WORKER] ready worker=%s concurrency=%d", self.id, self.concurrency)

        sem = asyncio.Semaphore(self.concurrency)
        await self._claim_loop(sem)
        running = [t for t in self.tasks if not t.done()]
        if running:
            await asyncio.wait(running)
        ticker.cancel()
        if self.stuck:
            _exit(f"stuck turn(s) {sorted(self.stuck)} hold their keys; the recovery closes them")
        await self._close()
        return 0

    async def _close(self) -> None:
        """A clean end: nothing held, so the worker leaves the recovery's set."""
        from app.services.task_redis import get_redis

        self.liveness.stop()
        self.watchdog.stop()
        r = get_redis()
        if not r.llen(turn_queue.processing_key(self.id)):
            r.srem(turn_queue.WORKERS_KEY, self.id)
        r.delete(turn_queue.alive_key(self.id))  # anything left is recovered now
        try:
            from app.services.adk_session import close_session_service
            from app.services.llm.litellm_clients import close_loop_litellm_clients

            await close_session_service()
            await close_loop_litellm_clients()
        except Exception:
            logger.warning("[TURN_WORKER] closing the process's clients failed", exc_info=True)
        logger.info("[TURN_WORKER] stopped worker=%s", self.id)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from app.services import error_reporting

    error_reporting.setup()
    from app.services.agent_preload import preload_agent_stack

    preload_agent_stack(logger)
    warm_caches()
    return asyncio.run(TurnWorker(settings.turn_concurrency).run())


def _warm_adk_session_query() -> None:
    """One ADK ``get_session`` on a throwaway loop: SQLAlchemy builds its mapper and statement
    caches (process-wide) here, not inside the first turn on the shared loop (218 ms in the
    S5 load test). Its pool is disposed with that loop; the worker's loop makes
    its own."""
    from app.services.adk_session import APP_NAME, close_session_service, get_session_service, reset_session_service

    async def one() -> None:
        try:
            await get_session_service().get_session(app_name=APP_NAME, user_id="warm-up", session_id="warm-up")
        finally:
            await close_session_service()

    try:
        asyncio.run(one())
    finally:
        reset_session_service()


def _warm_link_pattern() -> None:
    """X's link pattern, one alternative per top-level domain: 0.22 s to compile (prod 0.7-0.9 s), and the first
    message with a "." in it compiled it on the loop."""
    from app.services.post_length import x_links

    x_links("example.com")


def _warm_chat_graph() -> None:
    """The chat's graph and its tools' declarations, built once and dropped: pydantic's schemas and ADK's lazy
    imports behind them load here. No session, no Runner."""
    from google.adk.flows.llm_flows import auto_flow  # noqa: F401 — an agent's first call imports it
    from google.adk.tools import FunctionTool

    from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS
    from app.agents.graph.workflow import build_root_workflow

    build_root_workflow(agent_v2=settings.agent_v2_enabled)
    for tool in CHAT_AGENT_TOOLS:
        (tool if hasattr(tool, "_get_declaration") else FunctionTool(tool))._get_declaration()


def _warm_model_clients() -> None:
    """The certificate bundle every TLS client reads, the Gemini client's way. No connection is
    opened."""
    import ssl

    import certifi

    ssl.create_default_context(cafile=certifi.where())


def warm_caches() -> None:
    """Read, before the loop starts, what a turn's code reads cached and would otherwise
    first load on the shared loop: the internal user ids (the first event already carries
    the flag), the LLM providers' key state and direct routes, the model rows, and what a first
    turn builds once (a pattern, schemas, certificates). Best effort each."""
    from app.agents import model_config
    from app.services import analytics
    from app.services.llm import direct_routes, provider_state

    for name, warm in (
        ("internal user ids", analytics.warm),
        ("direct routes", direct_routes.warm_up),
        ("openrouter key state", lambda: provider_state.read("openrouter")),
        ("model rows", model_config._ensure_configs),
        ("ADK session query", _warm_adk_session_query),
        ("X link pattern", _warm_link_pattern),
        ("chat graph", _warm_chat_graph),
        ("model clients", _warm_model_clients),
    ):
        try:
            warm()
        except Exception:
            logger.warning("[TURN_WORKER] warming %s failed", name, exc_info=True)
