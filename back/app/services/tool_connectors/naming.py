"""The model-facing name of a connector's tool: ``<prefix>__<tool>``.

Pure functions on plain values — the agent-worker's toolset (stage B) names the
tools it offers with them and the broker maps a name back with the same ones,
so the two can never disagree. No model, no database, no secret: safe to import
in the agent-worker role.

The prefix is the catalog slug (``notion``); a custom server's is ``custom`` and
the first 6 hex digits of its connection id, so two custom servers never share
one. A name keeps ``[A-Za-z0-9_-]`` (what every model provider accepts), other
characters become ``_``; past 64 characters it is cut and ends in 8 hex digits
of the tool's own hash, so it stays unique.
"""

from __future__ import annotations

import hashlib
import re
import uuid

SEPARATOR = "__"
MAX_NAME_CHARS = 64
CUSTOM = "custom"

_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")


def prefix(provider_slug: str, connection_id: uuid.UUID | str) -> str:
    slug = _UNSAFE.sub("_", provider_slug or CUSTOM)[:20] or CUSTOM
    if slug == CUSTOM:
        return f"{CUSTOM}{str(connection_id).replace('-', '')[:6]}"
    return slug


def model_tool_name(provider_slug: str, connection_id: uuid.UUID | str, tool_name: str) -> str:
    name = f"{prefix(provider_slug, connection_id)}{SEPARATOR}{_UNSAFE.sub('_', tool_name)}"
    if len(name) <= MAX_NAME_CHARS:
        return name
    digest = hashlib.sha256(tool_name.encode("utf-8")).hexdigest()[:8]
    return f"{name[:MAX_NAME_CHARS - 9]}_{digest}"


def server_tool_name(provider_slug: str, connection_id: uuid.UUID | str, model_name: str,
                     tool_names: list[str]) -> str | None:
    """The server's own name among ``tool_names`` that ``model_name`` stands for, or None."""
    for name in tool_names:
        if model_tool_name(provider_slug, connection_id, name) == model_name:
            return name
    return None
