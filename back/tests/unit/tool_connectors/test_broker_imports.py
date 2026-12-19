"""The agent-worker side of the broker imports no decrypt path.

The worker holds no TOKEN_ENCRYPTION_KEY on purpose; what it imports to call the
broker — ``broker_client``, ``broker_signing``, ``naming`` — must not pull in the
modules that read a connection's secrets (``tokens``, ``credentials``) or call a
server (``broker``, ``oauth``, ``mcp_client``), in a fresh interpreter in that role.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BACK = Path(__file__).resolve().parents[3]

WORKER_SIDE = (
    "app.services.tool_connectors.broker_client",
    "app.services.tool_connectors.broker_signing",
    "app.services.tool_connectors.naming",
)
NEVER = (
    "app.services.tool_connectors.tokens",
    "app.services.tool_connectors.credentials",
    "app.services.tool_connectors.broker",
    "app.services.tool_connectors.broker_approval",
    "app.services.tool_connectors.oauth",
    "app.services.tool_connectors.mcp_client",
    "app.services.tool_connectors.service",
    "app.models.tool_connector",
)

_PROBE = """
import importlib, json, sys
for name in {worker!r}:
    importlib.import_module(name)
from app.config import settings
from app.services.tool_connectors import broker_client
print(json.dumps({{"loaded": sorted(m for m in {never!r} if m in sys.modules),
                  "worker": settings.is_agent_worker, "key": bool(settings.token_encryption_key),
                  "available": broker_client.available()}}))
"""


def test_the_worker_side_imports_no_token_reader():
    env = {**os.environ, "SERVICE_ROLE": "agent-worker", "TOKEN_ENCRYPTION_KEY": "", "TOOL_BROKER_SECRET": "s"}
    probe = _PROBE.format(worker=WORKER_SIDE, never=NEVER)
    done = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, timeout=120,
                          cwd=BACK)
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report == {"loaded": [], "worker": True, "key": False, "available": True}
