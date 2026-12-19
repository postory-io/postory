"""The production launcher: uvicorn's multi-worker server, with a worker recycle
that drops and stalls nothing.

The production image runs ``python -m app.serving``: ``uvicorn app.main:app`` with
the same options, through uvicorn's own multiprocess path (``uvicorn.main.run``:
``Config`` -> ``Server`` -> ``bind_socket`` -> ``Multiprocess``), with two classes
swapped for the three flaws a ``--limit-max-requests`` recycle has in uvicorn 0.40
(the third in ``GracefulServer.run`` and ``on_tick``).

1. ``GracefulServer`` — the worker. A worker at its limit calls
   ``Server.shutdown()``, which closes the listeners and at once calls
   ``connection.shutdown()`` on every connection; the HTTP protocols close the
   transport of any connection whose ``cycle`` is None — accepted, its request not
   parsed yet. A reverse proxy may open a fresh connection per request, so such a
   connection carries a request a few ms later: closing it drops that request (the
   proxy answers 502/503). This shutdown stops accepting first, gives those connections up to
   ``REQUEST_GRACE_S`` to deliver their request, then runs the stock shutdown, which
   serves a request in flight to its end (``keep_alive = False``). The listen
   socket is shared and stays open in the supervisor, so the backlog goes to the
   other workers meanwhile.

2. ``GracefulSupervisor`` — the parent. Its health check pings each worker and
   waits up to ``timeout_worker_healthcheck`` (30 s here) for the pong. A ping
   that lands while a recycled worker is exiting is never answered, so the
   supervisor blocks the whole 30 s and respawns no worker meanwhile — with every
   worker recycling close together, the API has no worker for up to 30 s
   (measured: ``is_alive`` took 30.01 s on a worker whose exitcode was 0). This
   check also wakes on the worker's exit, so a dead worker is respawned at once.

3. Recycles together — ``GracefulServer.run``/``on_tick``. With one shared limit,
   even load brings all workers to it at once, and with every worker exiting and
   re-importing the app (tens of seconds) the API answers nothing meanwhile. Each worker draws its own limit (base .. base * (1 +
   ``LIMIT_JITTER``), afresh on every respawn), and a worker at its limit recycles
   only when no other worker began one in the last ``RECYCLE_GAP_S`` — a clock the
   workers share; until then it keeps serving. Jitter alone was not enough: when
   one worker is down the others take its load and reach their limits sooner, so
   recycles still line up without the shared gap.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import os
import random
import socket
import time
from multiprocessing.connection import wait

import uvicorn
from uvicorn.supervisors.multiprocess import Multiprocess, Process, logger

# A fresh proxy connection sends its request within milliseconds of connecting;
# the grace ends as soon as no accepted connection is still waiting for one.
REQUEST_GRACE_S = 1.0

# A worker's limit is drawn from base .. base * 1.5. The spread is far wider than a
# worker's re-import, so recycles rarely overlap; the mean keeps the memory-creep
# bound within 25% of the base's.
LIMIT_JITTER = 0.5

# A worker recycle takes ~20 s (exit, then re-importing the app), so recycles 30 s
# apart leave at most one worker down. It caps recycles at 2 a minute, more than a
# heavy burst needs. A worker held past its limit meanwhile only serves a few more
# requests.
RECYCLE_GAP_S = 30.0

# The production options (the production image's Dockerfile explains each one).
PROD_OPTIONS: dict = {
    "host": "0.0.0.0",
    "port": 5551,
    "workers": int(os.environ.get("WEB_CONCURRENCY") or 4),
    "forwarded_allow_ips": "*",
    "timeout_worker_healthcheck": 30,
    "limit_max_requests": 500,
}


def _awaiting_request(connection: object) -> bool:
    # H11Protocol and HttpToolsProtocol both hold the current request/response
    # cycle in `cycle`; None until the first request's headers are parsed.
    return getattr(connection, "cycle", False) is None


class GracefulServer(uvicorn.Server):
    # serve() sets both before spawning; each worker unpickles them with the server.
    recycle_clock = None  # shared multiprocessing.Value: when the last recycle began
    recycle_gap_s = RECYCLE_GAP_S

    def run(self, sockets: list[socket.socket] | None = None) -> None:
        # Runs in the worker, on its own unpickled copy of the config: the
        # supervisor's stays at the base, so every respawn draws afresh. The
        # limit moves to `limit` so uvicorn's own check never fires; on_tick's does.
        base = self.config.limit_max_requests
        self.limit = base + random.randint(0, int(base * LIMIT_JITTER)) if base else None
        self.config.limit_max_requests = None
        super().run(sockets=sockets)

    async def on_tick(self, counter: int) -> bool:
        if await super().on_tick(counter):
            return True
        if self.limit is None or self.server_state.total_requests < self.limit or not self._take_recycle_turn():
            return False
        logger.warning(f"Maximum request limit of {self.limit} exceeded. Terminating process.")
        return True

    def _take_recycle_turn(self) -> bool:
        if self.recycle_clock is None:
            return True
        with self.recycle_clock.get_lock():
            now = time.monotonic()  # CLOCK_MONOTONIC: one clock for every process on the host
            if now - self.recycle_clock.value < self.recycle_gap_s:
                return False
            self.recycle_clock.value = now
            return True

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        for server in self.servers:
            server.close()  # stop accepting; super() closing it again is a no-op
        loop = asyncio.get_running_loop()
        deadline = loop.time() + REQUEST_GRACE_S
        while not self.force_exit and loop.time() < deadline:
            if not any(_awaiting_request(c) for c in self.server_state.connections):
                break
            await asyncio.sleep(0.005)
        await super().shutdown(sockets=sockets)


def _answers_ping(process: Process, timeout: float) -> bool:
    """uvicorn's ``Process.is_alive``, but an exit ends the wait as a pong does."""
    if not process.process.is_alive():
        return False
    process.parent_conn.send(b"ping")
    if process.parent_conn in wait([process.parent_conn, process.process.sentinel], timeout):
        process.parent_conn.recv()
        return True
    return False


class GracefulSupervisor(Multiprocess):
    def keep_subprocess_alive(self) -> None:
        # uvicorn 0.40's loop, with `_answers_ping` for `process.is_alive`.
        if self.should_exit.is_set():
            return
        for idx, process in enumerate(self.processes):
            if _answers_ping(process, self.config.timeout_worker_healthcheck):
                continue
            process.kill()
            process.join()
            if self.should_exit.is_set():
                return
            logger.info(f"Child process [{process.pid}] died")
            process = Process(self.config, self.target, self.sockets)
            process.start()
            self.processes[idx] = process


def serve(
    app: str = "app.main:app",
    server_class: type[uvicorn.Server] = GracefulServer,
    supervisor_class: type[Multiprocess] = GracefulSupervisor,
    recycle_gap_s: float = RECYCLE_GAP_S,
    **overrides,
) -> None:
    """Run ``app`` as uvicorn's multi-worker server, prod options unless overridden.

    ``server_class`` must be importable by name: each worker is a spawned process
    that unpickles ``server.run``.
    """
    config = uvicorn.Config(app, **{**PROD_OPTIONS, **overrides})
    server = server_class(config=config)
    if config.workers > 1:
        # A spawn-context Value pickles into each worker (inheritance), so all share it.
        server.recycle_clock = multiprocessing.get_context("spawn").Value("d", float("-inf"))
        server.recycle_gap_s = recycle_gap_s
        sock = config.bind_socket()
        supervisor_class(config, target=server.run, sockets=[sock]).run()
    else:
        server.run()


if __name__ == "__main__":
    # Import by name, so a worker unpickles `app.serving.GracefulServer`, not `__main__`'s copy.
    from app.serving import serve as _serve

    _serve()
