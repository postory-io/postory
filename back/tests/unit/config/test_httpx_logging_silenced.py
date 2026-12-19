"""httpx/httpcore must never log at INFO — the URLs they log carry live secrets.

`app.main` calls `logging.basicConfig(level=INFO)`, which makes every named logger
without an explicit level emit INFO. httpx's INFO line is the *full* request URL,
query string included, and several of our outbound calls put credentials there:
the Threads long-lived-token exchange sends the Meta app `client_secret` plus the
user access token as query params (`app/services/connectors/threads_oauth.py`), and Google token
verification sends the `ya29.*` user token. Every connect/refresh would then write
a permanent app credential in cleartext to the container log.

Both entrypoints are pinned: the API (`app.main`) and the worker (`app.celery_app`).
Celery reconfigures logging on its own, so the worker does not leak today — the
pin is there so a future logging change cannot silently reopen the hole. Each
entrypoint is verified in its *own* interpreter, because logger levels are process
global: whichever module imported first would otherwise cover for the other.
"""

from __future__ import annotations

import logging
import subprocess
import sys

import pytest

SILENCED_LOGGERS = ("httpx", "httpcore")

# Printed by the child interpreter as "<name>=<level>" lines, one per logger.
_PROBE = """
import logging
import {module}  # noqa: F401
for name in {loggers!r}:
    logger = logging.getLogger(name)
    print(f"{{name}}={{logger.level}}:{{logger.isEnabledFor(logging.INFO)}}")
"""


def _levels_after_importing(module: str) -> dict[str, tuple[int, bool]]:
    """Import `module` in a fresh interpreter, report each logger's level state."""
    result = subprocess.run(
        [sys.executable, "-c", _PROBE.format(module=module, loggers=SILENCED_LOGGERS)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    levels = {}
    for line in result.stdout.strip().splitlines():
        if "=" not in line:
            continue
        name, _, state = line.partition("=")
        level, _, enabled = state.partition(":")
        levels[name] = (int(level), enabled == "True")
    return levels


def test_importing_both_entrypoints_leaves_httpx_and_httpcore_silenced():
    """The in-process check: whatever else the suite imported, by the time both
    entrypoints are loaded neither httpx nor httpcore may be enabled for INFO.
    """
    import app.celery_app  # noqa: F401
    import app.main  # noqa: F401

    for name in SILENCED_LOGGERS:
        logger = logging.getLogger(name)
        assert logger.level >= logging.WARNING, f"{name} logs at {logger.level}"
        assert logger.isEnabledFor(logging.INFO) is False


@pytest.mark.parametrize("module", ["app.main", "app.celery_app"])
def test_each_entrypoint_silences_httpx_on_its_own(module):
    """Attribution, in a fresh interpreter each: neither entrypoint may rely on the
    other having been imported first. The API process never imports the worker
    module and vice versa, so a pin in only one of them protects only one process.
    """
    levels = _levels_after_importing(module)

    assert set(levels) == set(SILENCED_LOGGERS)
    for name, (level, enabled_for_info) in levels.items():
        assert level >= logging.WARNING, f"{module} leaves {name} at {level}"
        assert enabled_for_info is False
