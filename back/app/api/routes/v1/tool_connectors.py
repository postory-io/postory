"""``/api/v1/tool-connectors`` — the user's tool connectors, the outside services
(Notion, Canva, a custom MCP server…) Postory's own chat reads for posts: the MCP
tools ``list_tool_connectors``, ``get_tool_connector_link``,
``update_tool_connector``, ``disconnect_tool_connector`` and
``list_tool_connector_activity`` (
``mcp/tool_connector_ops.py``). Manage only: a connector's own tools are not
callable through this API. Connecting is an OAuth consent in the user's browser:
``GET /tool-connectors/link/{slug}`` answers the page that starts it.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import invoke
from app.mcp import tools_tool_connectors  # noqa: F401 — registers the operations
from app.mcp.tool_connector_ops import ACTIVITY_DEFAULT, ACTIVITY_MAX, ACTIVITY_MAX_OFFSET, ConnectorSlug, Policy
from app.services.tool_connectors.manage import NAME_MAX_CHARS

router = public_router("Tool connectors")

ConnectionPath = Annotated[str, Path(
    max_length=36, description="A connection's `connection_id` from `GET /tool-connectors`.",
)]


class UpdateToolConnectorBody(BaseModel):
    """Only what is sent changes."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    enabled: Optional[bool] = Field(None, description="`false`: Postory's chat does not use it.")
    policies: Optional[dict[Annotated[str, Field(max_length=128)], Policy]] = Field(
        None, max_length=200,
        description="Tool name -> `always` (runs without asking), `ask` (the user approves each call) or `off`, "
        "for the tools named only. `always` on a tool that is not `read_only`: `403 "
        "tool_connector_policy_in_app_only`; on a `destructive` one: `422 tool_connector_policy_locked`.",
    )
    name: Optional[str] = Field(None, max_length=NAME_MAX_CHARS, description="What the user calls it.")


class ToolConnectorsAnswer(Answer):
    #: Each: ``connection_id``, ``slug``, ``name``, ``status``, ``enabled``, ``auth_kind``,
    #: ``scopes``, ``tool_counts`` (``total``, ``always``, ``ask``, ``off``), with ``?connection_id=`` also
    #: ``tools`` (``name``, ``read_only``, ``destructive``, ``policy``, ``changed``),
    #: ``review`` (tool names ``added``, ``removed``, ``changed``; null with none), ``last_error_code``.
    connections: list[dict[str, Any]]
    count: int
    #: How many connectors one user may keep.
    limit: int
    #: Each: ``slug``, ``name``, ``description``, ``connection_id`` (the user's, or null).
    catalog: list[dict[str, Any]]
    #: Settings → Connectors in Postory.
    settings_url: str


class ToolConnectorLinkAnswer(Answer):
    slug: str
    name: str
    #: Postory's Settings → Connectors with this connector's connect opened.
    connect_url: str
    #: The user's connection to it already, or null.
    connection_id: Optional[str] = None
    status: Optional[str] = None
    #: ``true``: the user has ``limit`` connectors; one must go before a new one connects.
    limit_reached: bool
    limit: int


class ToolConnectorAnswer(Answer):
    #: As the list's, its ``tools`` those the call's ``policies`` named.
    connection: dict[str, Any]
    #: The fields this call changed (``enabled``, ``policies``, ``name``); empty when all were already so.
    changed: list[str]


class ToolConnectorRemovedAnswer(Answer):
    connection_id: str
    slug: str
    name: str
    disconnected: bool = True
    #: ``true``: the service confirmed the revocation; the tokens are deleted either way.
    revoked_at_server: bool


class ToolConnectorActivityAnswer(Answer):
    #: ``type`` ``call`` (``tool``, ``kind``, ``decision``, ``status``, ``duration_ms``, ``error_code``)
    #: or ``event`` (``event``); each with ``id``, ``connection_id``, ``connection_name``, ``created_at``.
    items: list[dict[str, Any]]
    #: The next page's ``offset``; null on the last page.
    next_offset: Optional[int] = None


@router.get(
    "/tool-connectors", response_model=ToolConnectorsAnswer, openapi_extra=op("list_tool_connectors", errors=(404,)),
)
async def get_tool_connectors(
    caller: ApiCaller,
    connection_id: Annotated[Optional[str], Query(
        max_length=36, description="One connection alone, with its `tools` and their policies.",
    )] = None,
) -> Response:
    """The user's tool connectors (outside services whose tools Postory's own
    chat uses for posts) with their `tool_counts`, and the `catalog` of services
    that can be connected; `connection_id` adds that one's `tools` and policies.
    No token or tool description is answered. Free."""
    return await invoke("list_tool_connectors", caller, connection_id=connection_id)


@router.get(
    "/tool-connectors/activity", response_model=ToolConnectorActivityAnswer,
    openapi_extra=op("list_tool_connector_activity"),
)
async def get_tool_connector_activity(
    caller: ApiCaller,
    limit: Annotated[int, Query(
        ge=1, le=ACTIVITY_MAX, description=f"At most this many items, 1-{ACTIVITY_MAX} (default {ACTIVITY_DEFAULT}).",
    )] = ACTIVITY_DEFAULT,
    offset: Annotated[int, Query(
        ge=0, le=ACTIVITY_MAX_OFFSET, description="Items to skip: the previous page's `next_offset`.",
    )] = 0,
) -> Response:
    """Postory's chat's calls to the user's tool connectors and the connectors'
    events (connected, disconnected, tool_changed…), newest first; no arguments
    or results. Next page: `offset` = `next_offset`. Free."""
    return await invoke("list_tool_connector_activity", caller, limit=limit, offset=offset)


@router.get(
    "/tool-connectors/link/{slug}", response_model=ToolConnectorLinkAnswer,
    openapi_extra=op("get_tool_connector_link"),
)
async def get_tool_connector_link(caller: ApiCaller, slug: Annotated[ConnectorSlug, Path()]) -> Response:
    """A link (`connect_url`, Postory's Settings → Connectors) where the user
    connects `slug` in a browser signed in to Postory, signing in to that service
    there; `custom`: any HTTPS MCP server. `GET /tool-connectors` then lists it.
    Never writes."""
    return await invoke("get_tool_connector_link", caller, slug=slug)


@router.patch(
    "/tool-connectors/{connection_id}", response_model=ToolConnectorAnswer,
    openapi_extra=op("update_tool_connector", errors=(404,)),
)
async def patch_tool_connector(caller: ApiCaller, connection_id: ConnectionPath, body: UpdateToolConnectorBody) -> Response:
    """Turn a tool connector on or off, set its tools' policies, or rename it;
    only what is sent changes, and a value already so is a success. A tool
    changed under `review` is approved in Postory's Settings → Connectors only."""
    return await invoke("update_tool_connector", caller, connection_id=connection_id,
                        **body.model_dump(exclude_none=True))


@router.delete(
    "/tool-connectors/{connection_id}", response_model=ToolConnectorRemovedAnswer,
    openapi_extra=op("disconnect_tool_connector", errors=(404,)),
)
async def delete_tool_connector(caller: ApiCaller, connection_id: ConnectionPath) -> Response:
    """Disconnect a tool connector: Postory revokes its sign-in at the service
    where it can (`revoked_at_server`) and deletes it with its tokens."""
    return await invoke("disconnect_tool_connector", caller, connection_id=connection_id)
