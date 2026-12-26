"""A worker recycle at --limit-max-requests drops and stalls no request.

Prod 2026-11-05 09:21:37: a worker hit its 500-request limit and uvicorn 0.40's
``Server.shutdown()`` closed a connection it had accepted but not parsed yet; nginx
read "upstream prematurely closed connection" and served the 503 page for a
``POST /mcp``. These tests run the real launcher (``app.serving.serve``) in a
subprocess with a tiny limit, two workers and a 30 s worker healthcheck, and
fire fresh HTTP/1.0 connections at it — one TCP connection per request, as nginx
does — through dozens of recycles.

The stock test proves the harness reproduces the drop (stock ``uvicorn.Server``);
the graceful one proves the launcher's classes serve every request: none closed
unanswered (``GracefulServer``), none left waiting 10 s while the supervisor sits
on a dead worker's ping (``GracefulSupervisor``). The last two prove each worker
draws its own limit and that recycles wait their turn on the shared clock.
"""

from __future__ import annotations

import asyncio
import pickle
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import uvicorn

from app.serving import GracefulServer

pytestmark = [pytest.mark.slow, pytest.mark.serial]

BACK = Path(__file__).resolve().parents[1]
BURST_S = 15.0  # at most: a burst ends once it has seen enough (a worker respawns in ~0.5 s)
CONCURRENCY = 64
STALL_S = 10.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(server_class: str, port: int, log: Path, workers: int = 2, recycle_gap_s: float = 0) -> subprocess.Popen:
    code = (
        "import uvicorn\n"
        "from app.serving import serve, GracefulServer\n"
        f"serve('tests.support.tiny_asgi:app', server_class={server_class}, host='127.0.0.1', port={port},"
        f" workers={workers}, limit_max_requests=5, recycle_gap_s={recycle_gap_s}, access_log=False)\n"
    )
    with log.open("w") as out:
        return subprocess.Popen([sys.executable, "-c", code], cwd=BACK, stdout=out, stderr=subprocess.STDOUT)


async def _one(port: int) -> tuple[str, str]:
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except ConnectionRefusedError:
        return "refused", ""
    try:
        writer.write(b"POST /mcp HTTP/1.0\r\nHost: back\r\nContent-Length: 2\r\n\r\n{}")
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), timeout=STALL_S)
    except (ConnectionResetError, BrokenPipeError):
        data = b""
    except TimeoutError:
        return "stalled", ""
    finally:
        writer.close()
    head, _, body = data.partition(b"\r\n\r\n")
    if head.startswith(b"HTTP/1.1 200") and body.startswith(b"pid="):
        return "ok", body.decode()
    return "dropped", ""


def _summary(results: list[tuple[str, str]]) -> dict:
    counts = {"ok": 0, "dropped": 0, "stalled": 0, "refused": 0}
    for outcome, _ in results:
        counts[outcome] += 1
    counts["workers"] = len({pid for outcome, pid in results if outcome == "ok"})
    return counts


async def _burst(port: int, burst_s: float, enough) -> dict:
    end = time.monotonic() + burst_s
    results: list[tuple[str, str]] = []

    async def client() -> None:
        while time.monotonic() < end:
            results.append(await _one(port))

    async def stop_when_enough() -> None:
        nonlocal end
        while time.monotonic() < end:
            await asyncio.sleep(0.25)
            if enough(_summary(results)):
                end = 0.0

    await asyncio.gather(stop_when_enough(), *(client() for _ in range(CONCURRENCY)))
    return _summary(results)


def _run(server_class: str, log: Path, burst_s: float = BURST_S, enough=lambda counts: False, **launch) -> dict:
    port = _free_port()
    proc = _start(server_class, port, log, **launch)
    try:
        deadline = time.monotonic() + 30
        while asyncio.run(_one(port))[0] != "ok":
            assert proc.poll() is None and time.monotonic() < deadline, log.read_text()[-2000:]
            time.sleep(0.2)
        return asyncio.run(_burst(port, burst_s, enough))
    finally:
        proc.terminate()
        proc.wait(timeout=30)


def test_stock_uvicorn_server_drops_accepted_requests_on_recycle(tmp_path):
    counts = _run("uvicorn.Server", tmp_path / "stock.log",
                  enough=lambda c: c["workers"] > 10 and c["dropped"] >= 1)
    print("stock", counts)
    assert counts["workers"] > 10, counts  # many recycles happened
    assert counts["dropped"] >= 1, f"the harness no longer reproduces the drop: {counts}"


def test_graceful_server_serves_every_request_across_recycles(tmp_path):
    counts = _run("GracefulServer", tmp_path / "graceful.log", enough=lambda c: c["workers"] >= 30)
    limits = [int(n) for n in re.findall(r"Maximum request limit of (\d+) exceeded", (tmp_path / "graceful.log").read_text())]
    print("graceful", counts, "limits", sorted(set(limits)))
    assert counts["workers"] > 10, counts
    assert counts["dropped"] == counts["stalled"] == counts["refused"] == 0, counts
    assert set(limits) <= {5, 6, 7} and len(set(limits)) > 1, limits  # each worker drew its own limit


def test_each_worker_copy_draws_its_own_limit_and_the_supervisor_keeps_the_base(monkeypatch):
    # A spawned worker unpickles its own copy of the supervisor's server and calls
    # run() on it; a respawn unpickles the supervisor's again.
    # log_config=None: a Config built in this process otherwise applies uvicorn's
    # LOGGING_CONFIG process-wide ("uvicorn" stops propagating), and later tests'
    # caplog loses every uvicorn.error record.
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: None)
    config = uvicorn.Config("tests.support.tiny_asgi:app", workers=4, limit_max_requests=500, log_config=None)
    parent = GracefulServer(config)
    drawn = []
    for _ in range(40):
        worker = pickle.loads(pickle.dumps(parent))
        worker.run()
        assert worker.config.limit_max_requests is None  # uvicorn's own check is off; on_tick's runs
        drawn.append(worker.limit)
    assert parent.config.limit_max_requests == 500
    assert all(500 <= n <= 750 for n in drawn), drawn
    assert len(set(drawn)) > 10, drawn


def test_workers_recycle_one_gap_apart(tmp_path):
    # Four workers at limit 5 under a 64-connection burst would recycle every few ms
    # (the graceful test sees ~50 recycles in 15 s with two). Recycles 1 s apart
    # allow at most one per second: ~4 + 5 workers seen in a 5 s burst.
    counts = _run("GracefulServer", tmp_path / "gap.log", burst_s=5.0, workers=4, recycle_gap_s=1.0)
    print("gap", counts)
    assert counts["dropped"] == counts["stalled"] == counts["refused"] == 0, counts
    assert 5 <= counts["workers"] <= 4 + 5 + 2, counts
