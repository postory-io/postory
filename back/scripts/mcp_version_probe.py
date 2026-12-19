"""Print actual MCP initialize metadata from this image, without credentials.

Run as ``python -m scripts.mcp_version_probe``. The installed SDK's in-memory
transport sends legacy initialize to the bound Postory server. No HTTP grant,
tool call or database access is needed. Only the initialization analytics
callback is suppressed in this probe process, so a metadata read creates no
Product analytics event. It does not alter the running API server's middleware.
"""

import asyncio
import json
from unittest.mock import patch


async def probe() -> dict:
    from fastmcp import Client

    from app.mcp.server import mcp
    from app.mcp.version import build_revision

    with patch("app.mcp.telemetry.initialize"):
        async with Client(mcp, mode="legacy", auto_initialize=False, timeout=10) as client:
            result = await client.initialize()
    return {
        "serverInfo": {"name": result.server_info.name, "version": result.server_info.version},
        "build_revision": build_revision(),
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(probe())))
