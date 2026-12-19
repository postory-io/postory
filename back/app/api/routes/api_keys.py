"""AI apps → API keys (``/api/api-keys``): the web's list, create, rotate, revoke.

Ordinary authenticated Postory API on the login session, thin handlers over
``services/api_keys.py``. Never reachable with an API key or an MCP token
(``get_current_active_user`` refuses both), so a key cannot mint, widen or
revoke keys. Create and rotate answer the plaintext key once; nothing else
ever returns it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.mcp.oauth_policy import mcp_issuer
from app.mcp.scopes import MCP_SCOPES, SCOPE_PUBLISH
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.storable_text import StorableTextModel
from app.services import api_keys as service, cloud_copies

router = APIRouter(prefix="/api-keys", tags=["api-keys"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class KeyCopy(BaseModel):
    """One's own copy of Postory working with a key."""

    url: Optional[str] = None
    version: Optional[str] = None
    last_seen_at: datetime


class ApiKeyResponse(BaseModel):
    id: str
    grant_id: str
    name: str
    #: ``api_key``, or ``copy_key`` for one's own copy of Postory.
    kind: str
    #: ``pst_<lookup>_…<last four>`` — never the secret.
    display: str
    scopes: list[str]
    #: ``active`` | ``revoked`` (a sign-out everywhere or password reset ends
    #: every key, as it ends every AI app connection).
    status: str
    paused_at: Optional[datetime] = None
    created_at: datetime
    rotated_at: Optional[datetime] = None
    #: After a rotation, the old key keeps working until then.
    previous_valid_until: Optional[datetime] = None
    last_used_at: Optional[datetime] = None
    last_used_tool: Optional[str] = None
    #: Queued deliveries a revoke cancelled; 0 elsewhere.
    cancelled_schedules: int = 0
    #: A ``copy_key`` in use: the copy linked with it.
    copy_link: Optional[KeyCopy] = None


class ApiKeysResponse(BaseModel):
    keys: list[ApiKeyResponse]
    #: The scope vocabulary, so the create form renders the server's names.
    available_scopes: list[str]
    #: Where a key is used as a Bearer token over MCP.
    server_url: str
    max_keys: int
    #: Whether a key for one's own copy of Postory (``kind: copy_key``) can be made.
    copies_offered: bool = False


class CreateApiKeyRequest(StorableTextModel):
    #: Trimmed first, so a name of spaces alone is refused (422).
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    #: The optional rows ticked; "Postory drafts" is always added.
    scopes: list[str] = Field(default_factory=list, max_length=10)
    #: ``copy_key``: a key one's own copy of Postory links with; it takes no scopes and opens nothing else.
    kind: Literal["api_key", "copy_key"] = service.KEY_KIND


class UpdateApiKeyRequest(StorableTextModel):
    #: The optional rows ticked, as on create.
    scopes: list[str] = Field(max_length=10)


class ApiKeySecretResponse(BaseModel):
    """A created or rotated key: the only answer that carries the plaintext."""

    key: ApiKeyResponse
    secret: str


def _keys(db: Session, user: User) -> ApiKeysResponse:
    return ApiKeysResponse(
        keys=[ApiKeyResponse(**row) for row in service.list_keys(db, user)],
        available_scopes=list(MCP_SCOPES),
        server_url=mcp_issuer(),
        max_keys=service.MAX_LIVE_KEYS,
        copies_offered=cloud_copies.offered(user),
    )


@router.get("", response_model=ApiKeysResponse)
def list_api_keys(current_user: CurrentUser, db: DbSession) -> ApiKeysResponse:
    """The user's live API keys, newest first."""
    return _keys(db, current_user)


@router.post("", response_model=ApiKeySecretResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("20/hour")
def create_api_key(
    request: Request, body: CreateApiKeyRequest, current_user: CurrentUser, db: DbSession,
) -> ApiKeySecretResponse:
    """Create a key. The plaintext is in this answer only."""
    copy_key = body.kind == service.COPY_KIND
    if copy_key and not cloud_copies.offered(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Keys for your own copy are not offered yet.")
    scopes = [SCOPE_PUBLISH] if copy_key else body.scopes
    try:
        row, secret = service.create_key(db, current_user, name=body.name, scopes=scopes, kind=body.kind)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return ApiKeySecretResponse(key=ApiKeyResponse(**row), secret=secret)


@router.post("/{key_id}/rotate", response_model=ApiKeySecretResponse)
@limiter.limit("20/hour")
def rotate_api_key(
    request: Request, key_id: UUID, current_user: CurrentUser, db: DbSession,
) -> ApiKeySecretResponse:
    """A new secret for the same key; the old one works 24 more hours."""
    row, secret = service.rotate_key(db, current_user, key_id)
    return ApiKeySecretResponse(key=ApiKeyResponse(**row), secret=secret)


@router.patch("/{key_id}", response_model=ApiKeyResponse)
@limiter.limit("60/hour")
def update_api_key(
    request: Request, key_id: UUID, body: UpdateApiKeyRequest, current_user: CurrentUser, db: DbSession,
) -> ApiKeyResponse:
    """Change what a key may do; the key itself stays. Effective on its next call."""
    try:
        row = service.update_key_scopes(db, current_user, key_id, body.scopes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return ApiKeyResponse(**row)


@router.delete("/{key_id}", response_model=ApiKeyResponse)
def revoke_api_key(key_id: UUID, current_user: CurrentUser, db: DbSession) -> ApiKeyResponse:
    """Revoke a key: refused from its next call; its queued posts are cancelled."""
    return ApiKeyResponse(**service.revoke_key(db, current_user, key_id))

