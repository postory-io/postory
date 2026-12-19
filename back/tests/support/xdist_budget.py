"""Clamp an explicit `pytest -n N` to the container's memory budget.

The dev `back` container is capped by cgroup (docker-compose.yml `mem_limit`), and an
xdist worker of this suite peaks at ~830 MiB on a few files and grows to ~1.7 GiB over a large run
(2 GiB budgeted, as a whole-suite runner does). `-n 4` (or `-n auto`) beside the running
uvicorn exceeds the cap: the kernel OOM-kills workers and xdist reports every test a
dead worker held as FAILED ("worker gwN crashed"), which reads as a flaky suite.

xdist's controller holds its own ~350 MiB beside the workers (docker-compose.yml back-test), so it is
reserved first; and when one worker is all that fits, the run goes serial (`-n 0`): `-n 1` only adds
the controller and runs no faster. Without the
controller reserve, or with a worker budgeted at its small-file peak, workers are OOM-killed and no
test runs: the budget is a large run's worker, since the clamp runs before collection and cannot
see the run's size.

Pure helpers + one hook body; no `app` import (root conftest's ordering rule).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

CGROUP_DIR = Path("/sys/fs/cgroup")
WORKER_BYTES = 2048 * 1024 * 1024
# A runner that knows its run is small may say so by XDIST_WORKER_MIB.
WORKER_MIB_ENV = "XDIST_WORKER_MIB"
CONTROLLER_BYTES = 400 * 1024 * 1024


def _read_int(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(raw) if raw.isdigit() else None   # "max" (unlimited) → None


def worker_budget(cgroup_dir: Path = CGROUP_DIR, worker_bytes: int = WORKER_BYTES) -> tuple[int, int] | None:
    """(workers that fit beside xdist's controller, cgroup cap in bytes), or None when there
    is no cap to respect.

    None on a host or CI runner (no cgroup v2 file, or `memory.max` is "max"). Never
    below 1: a serial run is always allowed.
    """
    cap = _read_int(cgroup_dir / "memory.max")
    used = _read_int(cgroup_dir / "memory.current")
    if cap is None or used is None:
        return None
    return max(1, (cap - used - CONTROLLER_BYTES) // worker_bytes), cap


def clamp_workers(config, cgroup_dir: Path = CGROUP_DIR, stream=None) -> None:
    """Cut xdist's worker list to the budget. Controller only; call from pytest_configure.

    xdist resolves `-n N|auto` in its tryfirst `pytest_cmdline_main` into
    `config.option.tx = ["popen"] * N`, which runs before `pytest_configure`; the
    NodeManager reads `tx` at session start, so cutting it here takes effect.
    """
    if hasattr(config, "workerinput"):
        return
    asked = getattr(config.option, "numprocesses", None)
    tx = list(getattr(config.option, "tx", None) or [])
    if not isinstance(asked, int) or asked <= 1 or len(tx) <= 1 or set(tx) != {"popen"}:
        return
    mib = os.environ.get(WORKER_MIB_ENV, "")
    worker_bytes = int(mib) * 1024 * 1024 if mib.isdigit() else WORKER_BYTES
    budget = worker_budget(cgroup_dir, worker_bytes)
    if budget is None:
        return
    workers, cap = budget
    if workers >= len(tx):
        return
    if workers < 2:
        # Serial: xdist's trylast pytest_configure then registers no distributed session.
        workers = 0
        config.option.dist = "no"
    config.option.tx = ["popen"] * workers
    config.option.numprocesses = workers
    print(
        f"xdist memory budget: -n {asked} asked, -n {workers} used "
        f"(cgroup memory.max {cap // (1024 * 1024)} MiB, ~{worker_bytes // (1024 * 1024)} MiB per worker "
        f"+ ~{CONTROLLER_BYTES // (1024 * 1024)} MiB controller)",
        file=stream or sys.stderr,
    )
