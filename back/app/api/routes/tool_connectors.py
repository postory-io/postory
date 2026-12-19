"""Settings → Connectors: the user's tool connections.

Thin over ``services/tool_connectors/service.py``. Every route but the CIMD client
document is the signed-in user's own, user-scoped; no answer carries a token, an
API key or a client secret (the response models have no field for one).

OAuth: ``POST /connections/start`` answers an ``authorize_url`` for the browser;
the provider redirects to the FRONTEND page ``/settings/connectors/callback``
(no public backend callback: the app's token lives in localStorage), which POSTs
``{code, state, iss}`` to ``POST /oauth/complete`` here.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.tool_connectors import (
    ToolConnectorActivityResponse,
    ToolConnectorCatalogResponse,
    ToolConnectorCompleteOAuthRequest,
    ToolConnectorConnectionDetail,
    ToolConnectorConnectionsResponse,
    ToolConnectorConnectionView,
    ToolConnectorStartConnectionRequest,
    ToolConnectorStartConnectionResponse,
    ToolConnectorUpdateConnectionRequest,
)
from app.services.coded_http_error import CodedHTTPException
from app.services.tool_connectors import oauth, service
from app.services.tool_connectors.errors import UNKNOWN_PROVIDER, ToolConnectorError

router = APIRouter(prefix="/tool-connectors", tags=["Tool connectors"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _refusal(exc: ToolConnectorError) -> CodedHTTPException:
    return CodedHTTPException(status_code=exc.status_code, detail=exc.detail, code=exc.code, fields=exc.fields)


def _view(row) -> ToolConnectorConnectionView:
    return ToolConnectorConnectionView(**service.view(row))


@router.get("/catalog", response_model=ToolConnectorCatalogResponse)
def get_catalog(current_user: CurrentUser, db: DbSession) -> ToolConnectorCatalogResponse:
    """The one-click connectors, each with the user's connection to it, if any."""
    return ToolConnectorCatalogResponse(entries=service.catalog_view(db, current_user.id))


@router.get("/connections", response_model=ToolConnectorConnectionsResponse)
def list_connections(current_user: CurrentUser, db: DbSession) -> ToolConnectorConnectionsResponse:
    """The user's connections with their approved tools and policies."""
    rows = service.list_connections(db, current_user.id)
    return ToolConnectorConnectionsResponse(connections=[_view(r) for r in rows], limit=service.MAX_CONNECTIONS)


@router.get("/connections/{connection_id}", response_model=ToolConnectorConnectionDetail)
def get_connection(connection_id: UUID, current_user: CurrentUser, db: DbSession) -> ToolConnectorConnectionDetail:
    """One connection with each tool's input schema and annotations, and a pending
    review's changed fields old and new."""
    try:
        row = service.get(db, current_user.id, connection_id)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    return ToolConnectorConnectionDetail(**service.view(row, detail=True))


@router.post("/connections/start", response_model=ToolConnectorStartConnectionResponse)
@limiter.limit("30/hour")
async def start_connection(
    request: Request, body: ToolConnectorStartConnectionRequest, current_user: CurrentUser, db: DbSession,
) -> ToolConnectorStartConnectionResponse:
    """Connect a catalog server (``slug``) or a custom one (``custom``: url, name,
    optional API key). OAuth answers ``authorize_url``; a key or a server that asks
    for no auth connects at once."""
    if not body.slug and body.custom is None:
        raise CodedHTTPException(status_code=422, detail="Name a connector or a custom server.", code=UNKNOWN_PROVIDER)
    custom = body.custom
    try:
        answer = await service.start(
            db, current_user.id, slug=None if custom else body.slug,
            name=custom.name if custom else None, url=custom.url if custom else None,
            api_key=custom.api_key if custom else body.api_key,
        )
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    connection = answer.get("connection")
    return ToolConnectorStartConnectionResponse(
        status=answer["status"], authorize_url=answer.get("authorize_url"),
        connection=ToolConnectorConnectionView(**connection) if connection else None,
    )


@router.post("/oauth/complete", response_model=ToolConnectorConnectionView)
@limiter.limit("30/hour")
async def complete_oauth(
    request: Request, body: ToolConnectorCompleteOAuthRequest, current_user: CurrentUser, db: DbSession,
) -> ToolConnectorConnectionView:
    """Finish an OAuth connect with what the provider sent to the callback page."""
    try:
        row = await service.complete(db, current_user.id, code=body.code, state=body.state, iss=body.iss)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    return _view(row)


@router.patch("/connections/{connection_id}", response_model=ToolConnectorConnectionView)
def update_connection(
    connection_id: UUID, body: ToolConnectorUpdateConnectionRequest, current_user: CurrentUser, db: DbSession,
) -> ToolConnectorConnectionView:
    """Turn a connection on or off, or set tools' policies (always, ask, off)."""
    try:
        row = service.update(db, current_user.id, connection_id, enabled=body.enabled, policies=body.policies)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    return _view(row)


@router.post("/connections/{connection_id}/approve-snapshot", response_model=ToolConnectorConnectionView)
def approve_snapshot(connection_id: UUID, current_user: CurrentUser, db: DbSession) -> ToolConnectorConnectionView:
    """Approve the changed tool list under review."""
    try:
        row = service.approve_snapshot(db, current_user.id, connection_id)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    return _view(row)


@router.post("/connections/{connection_id}/refresh-tools", response_model=ToolConnectorConnectionView)
@limiter.limit("60/hour")
async def refresh_tools(
    request: Request, connection_id: UUID, current_user: CurrentUser, db: DbSession,
) -> ToolConnectorConnectionView:
    """List the server's tools again; a change waits for review."""
    try:
        row = await service.refresh_tools(db, current_user.id, connection_id)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None
    return _view(row)


@router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(connection_id: UUID, current_user: CurrentUser, db: DbSession) -> None:
    """Revoke at the server where it can, then delete the connection and its tokens."""
    try:
        await service.disconnect(db, current_user.id, connection_id)
    except ToolConnectorError as exc:
        raise _refusal(exc) from None


@router.get("/activity", response_model=ToolConnectorActivityResponse)
def activity(
    current_user: CurrentUser, db: DbSession,
    limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10_000),
) -> ToolConnectorActivityResponse:
    """The user's connector calls and events, newest first."""
    return ToolConnectorActivityResponse(**service.activity(db, current_user.id, limit=limit, offset=offset))


@router.get("/client-metadata.json", include_in_schema=False)
def client_metadata() -> dict:
    """Our OAuth client-ID metadata document (CIMD): public, static, no secret."""
    return oauth.client_document()
