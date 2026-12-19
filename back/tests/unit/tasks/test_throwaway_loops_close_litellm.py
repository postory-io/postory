"""Every throwaway event loop in worker code closes its litellm clients.

litellm caches one aiohttp-backed client per loop and never closes it; a loop
that ends without ``close_loop_litellm_clients`` leaves an open session that GC
later reports as "Unclosed client session" at ERROR. Closed it at
three call sites and missed the rest, so this scans the source instead: in
``app/tasks`` (and ``loop_safe_locks``' runner) a coroutine runs on a throwaway
loop only through ``run_closing``, and a function that makes its own
``asyncio.new_event_loop()`` ends it with ``close_throwaway_loop`` (or awaits
``close_loop_litellm_clients`` on it, as ``tasks/agent.py``'s drained teardown does).
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.edition import source_files, source_path

APP = Path(__file__).resolve().parents[3] / "app"
SCANNED = source_files("tasks") + [APP / "services" / "loop_safe_locks.py"]
TEARDOWNS = {"close_throwaway_loop", "close_loop_litellm_clients"}


def _is_asyncio_attr(node: ast.AST, attr: str) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == attr
        and isinstance(node.value, ast.Name)
        and node.value.id == "asyncio"
    )


def _called_names(fn: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            names.add(f.id if isinstance(f, ast.Name) else getattr(f, "attr", ""))
    return names


def violations(source: str, where: str = "<src>") -> list[str]:
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        # Any reference, not only a call: ``pool.submit(asyncio.run, coro)`` too.
        if _is_asyncio_attr(node, "run"):
            found.append(f"{where}:{node.lineno} bare asyncio.run — use run_closing")
        if isinstance(node, ast.ImportFrom) and node.module == "asyncio":
            for alias in node.names:
                if alias.name in {"run", "new_event_loop"}:
                    found.append(f"{where}:{node.lineno} from asyncio import {alias.name}")
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        makes_loop = any(
            isinstance(n, ast.Call) and _is_asyncio_attr(n.func, "new_event_loop")
            for n in ast.walk(fn)
        )
        if makes_loop and not (_called_names(fn) & TEARDOWNS):
            found.append(
                f"{where}:{fn.lineno} {fn.name} makes a new_event_loop() and never "
                "closes its litellm clients — end it with close_throwaway_loop(loop)"
            )
    return found


def test_no_throwaway_loop_in_worker_code_skips_the_litellm_teardown():
    assert len(SCANNED) > 30  # the scan really reads the tasks package
    found = []
    for path in SCANNED:
        found += violations(path.read_text(), str(source_path(path)))
    assert found == []


def test_the_scan_flags_each_bare_form():
    assert violations("import asyncio\ndef t():\n    return asyncio.run(work())\n")
    assert violations("import asyncio\ndef t(pool):\n    pool.submit(asyncio.run, work())\n")
    assert violations("from asyncio import run\n")
    assert violations(
        "import asyncio\ndef t():\n    loop = asyncio.new_event_loop()\n"
        "    try:\n        loop.run_until_complete(work())\n    finally:\n        loop.close()\n"
    )
    assert not violations(
        "import asyncio\ndef t():\n    loop = asyncio.new_event_loop()\n"
        "    try:\n        loop.run_until_complete(work())\n"
        "    finally:\n        close_throwaway_loop(loop)\n"
    )
    assert not violations("def t():\n    return run_closing(work())\n")
