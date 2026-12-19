"""What MCP and ``/api/v1`` may change on a tool connection.

``service.update`` is the web's change (Settings → Connectors, the signed-in user
at the screen). An AI app or an API key may change less, on purpose:

* "Always allow" on a tool that can write (no ``readOnlyHint: true``) is the
  user's own act in the web app: a model that a connector's data may steer must
  never be able to turn approval off for a write (``POLICY_IN_APP_ONLY``);
* approving a changed tool list (``approve_snapshot``) is not offered at all: the
  user must see the change.

Both transports run :func:`update` through ``mcp/tool_connector_ops.py``; the web
route may call it with ``in_app=True`` when it takes ``name``.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models.tool_connector import ToolConnection
from app.services.tool_connectors import snapshot
from app.services.tool_connectors.errors import UNKNOWN_TOOL, ToolConnectorError
from app.services.tool_connectors.service import get

#: "Always allow" asked for a tool that can write, by an AI app or an API key.
POLICY_IN_APP_ONLY = "tool_connector_policy_in_app_only"

NAME_MAX_CHARS = 80


def _name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > NAME_MAX_CHARS:
        raise ToolConnectorError(
            "invalid_argument", f"name is 1 to {NAME_MAX_CHARS} characters.", field="name",
        )
    return name


def _check_always(tools: list[dict], policies: dict[str, str]) -> None:
    by_name = {t["name"]: t for t in tools}
    for tool_name, policy in policies.items():
        tool = by_name.get(tool_name)
        if tool is None:
            raise ToolConnectorError(UNKNOWN_TOOL, "This connection has no tool by that name.", tool=tool_name[:128])
        if policy != snapshot.ALWAYS or snapshot.is_destructive(tool):
            continue  # a destructive tool's own refusal (422 policy_locked) is set_policies'
        if not snapshot.is_read_only(tool):
            raise ToolConnectorError(
                POLICY_IN_APP_ONLY,
                "This tool can change data in the connected service, so only the user can set it to always "
                "run, in Postory's Settings → Connectors.",
                tool=tool_name[:128],
            )


def update(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, *, enabled: bool | None = None,
           policies: dict[str, str] | None = None, name: str | None = None,
           in_app: bool = False) -> tuple[ToolConnection, list[str]]:
    """Change what was sent (on/off, tools' policies, the name) under the row
    lock; ``(row, the fields that changed)``. A value already so is no change,
    so a repeat is a success. ``in_app=False`` (MCP, API) refuses "always" on a
    write tool; "always" on a destructive tool is refused for everyone
    (``snapshot.set_policies``)."""
    row = get(db, user_id, connection_id, lock=True)
    changed: list[str] = []
    new_name = _name(name) if name is not None else None
    if policies:
        tools = row.tools_snapshot or []
        if not in_app:
            _check_always(tools, policies)
        updated = snapshot.set_policies(tools, policies)
        if [t.get("policy") for t in updated] != [t.get("policy") for t in tools]:
            row.tools_snapshot = updated
            changed.append("policies")
    if enabled is not None and row.is_enabled != enabled:
        row.is_enabled = enabled
        changed.append("enabled")
    if new_name is not None and row.name != new_name:
        row.name = new_name
        changed.append("name")
    db.commit()
    return row, changed
