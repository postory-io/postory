"""Settings → MCP: the connected-AI-app surface (``/api/mcp/grants``).

Ordinary authenticated Postory API — a normal login session, `get_db`, thin
handlers over ``services/mcp_grants.py``. Deliberately NOT reachable with an MCP
token: `get_current_active_user` rejects a `use:"mcp"` JWT, so a connector can
never widen its own permissions or disconnect a rival. That is the whole reason
these routes live here and not as MCP tools.

An ordinary APIRoute: the MCP server itself is mounted at ``/mcp`` (moved off
``/api/mcp``), so no mount overlaps this prefix.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.config import settings
from app.database import get_db
from app.mcp.bulk_drafts_ops import MAX_ITEMS
from app.mcp.oauth_policy import mcp_issuer
from app.mcp.oauth_provider import MCP_SCOPES
from app.models.user import User
from app.services import mcp_grants as service
from app.services.mcp_activity import list_activity
from app.schemas.mcp_activity import McpActivityResponse, McpActivityStatus

router = APIRouter(prefix="/mcp/grants", tags=["mcp-grants"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


class McpGrantResponse(BaseModel):
    id: str
    client_id: str
    client_name: Optional[str] = None
    #: The app family the list groups rows by (``mcp/client_family``): claude,
    #: claude_code, chatgpt, codex, gemini, gemini_cli, grok, cursor, vscode,
    #: windsurf, make, n8n, zapier or other. Read from the DCR registration's
    #: name and redirect; "other" when the client row is gone.
    app_family: Optional[str] = None
    #: Superseded by a newer connection of the same app and idle for 30 days
    #: (``services/mcp_grant_groups``). Set on the list only; null elsewhere.
    older: Optional[bool] = None
    scopes: list[str]
    #: What a PATCH on this grant may contain: the client's registered scopes,
    #: which is a smaller set than ``available_scopes`` for an app that only
    #: asked to read. The UI offers a checkbox only for these.
    grantable_scopes: list[str]
    #: ``active`` | ``revoked`` — see ``services/mcp_grants`` for why a live row
    #: can still read as revoked.
    status: str
    credentials_status: str = "active"
    #: Set while the owner has paused THIS app alone — its tool calls are refused
    #: and its queued deliveries are skipped, but it keeps its scopes and its
    #: tokens, so resuming needs no reconnect. Null = running. Defaulted, so an
    #: older client and the demo fixture stay valid.
    paused_at: Optional[datetime] = None
    created_at: datetime
    last_used_at: Optional[datetime] = None
    last_used_tool: Optional[str] = None
    #: Queued AI-app deliveries this call cancelled. 0 on the list endpoint and
    #: on a PATCH that did not take publish away; on a disconnect, or on a
    #: PATCH that drops publish, it is what was unqueued — the settings card
    #: tells the user instead of leaving them to find an emptier calendar.
    cancelled_schedules: int = 0
    #: Queued AI-app deliveries a publish-scope drop or a disconnect would
    #: cancel now, counted with the cancel's own filters
    #: (``publish/mcp_cancel.queued_counts``): the card confirms with this
    #: number before unticking Publish, and the Disconnect dialog names it.
    #: 0 on a disconnect's answer (nothing is left queued). Defaulted, so an
    #: older client and the demo fixture stay valid.
    queued_schedules: int = 0
    #: The labels of the user's accounts ("@handle · X", "My Server · Discord"),
    #: connect order — what this app can reach. A grant covers every account the
    #: user has now and connects later
    #: (``services/mcp_grants.x_handles``); display only.
    x_handles: list[str] = Field(default_factory=list)


class McpLimits(BaseModel):
    """The pacing the MCP server actually enforces, so the page can say it.

    Read from the live settings and the bulk tools' own constant at response
    time (``default_factory``, not a class-level literal) — a deployment that
    tunes ``MCP_ACCOUNT_*`` must not leave this page quoting the old number.
    Posts and replies are two lanes with two budgets, so there are two pairs.
    Every field has a default, so an older client and the demo fixture stay
    valid without sending it.
    """

    #: ``settings.mcp_account_min_gap_minutes`` — minimum spacing between two
    #: AI-app deliveries to the same X account (``services/publish/pacing.py``).
    gap_minutes: int = Field(default_factory=lambda: settings.mcp_account_min_gap_minutes)
    #: ``settings.mcp_account_daily_cap`` — AI-app deliveries per X account per day.
    daily_cap: int = Field(default_factory=lambda: settings.mcp_account_daily_cap)
    #: ``settings.mcp_account_reply_min_gap_seconds`` in MINUTES — replies run on
    #: their own lane (``services/publish/reply_pacing.py``), counted separately
    #: from the two fields above. Rounded UP and floored at 1: the page says "at
    #: least N minutes apart", so a 90-second setting reported as 1 would send a
    #: user into a refusal the card had promised would not happen.
    reply_gap_minutes: int = Field(
        default_factory=lambda: max(
            1, -(-settings.mcp_account_reply_min_gap_seconds // 60)
        )
    )
    #: ``settings.mcp_account_reply_daily_cap`` — replies per X account per day.
    reply_daily_cap: int = Field(
        default_factory=lambda: settings.mcp_account_reply_daily_cap
    )
    #: ``mcp/bulk_drafts_ops.MAX_ITEMS`` — items one bulk call may carry.
    bulk_max: int = Field(default_factory=lambda: MAX_ITEMS)


class McpGrantsResponse(BaseModel):
    grants: list[McpGrantResponse]
    #: The user's "pause AI access" state, so the page needs one request, not two.
    access_paused: bool
    #: "Manually approve publishing & scheduling in Postory". False (default):
    #: an AI app asks in its chat before publishing.
    require_browser_approval: bool
    #: What the user pastes into Claude/ChatGPT. Comes from the backend because
    #: it is the issuer origin the OAuth documents advertise, which is not
    #: always the origin the frontend is served from.
    server_url: str
    #: The whole vocabulary, so the UI renders its checkbox list from the
    #: server's names rather than its own copy of them. What a given grant may
    #: actually be set to is its own ``grantable_scopes``.
    available_scopes: list[str]
    #: The pacing limits an AI app runs into, so the page can tell the user
    #: before a refusal does. Defaulted, so nothing has to send it.
    limits: McpLimits = Field(default_factory=McpLimits)


class UpdateGrantScopesRequest(BaseModel):
    scopes: list[str] = Field(min_length=1, max_length=10)

    @field_validator("scopes")
    @classmethod
    def _known_and_base(cls, value: list[str]) -> list[str]:
        # Raised as a Pydantic error on purpose: a 422 with the field path is
        # what the generated client and the form both understand, and it keeps
        # this refusal out of the server-string contract fixture.
        return service.normalize_scopes(value)


class PruneOlderRequest(BaseModel):
    #: The group the UI shows: an ``app_family``, or ``other:<client_name>``.
    group: str = Field(min_length=1, max_length=240)


class PruneOlderResponse(McpGrantsResponse):
    #: Connections disconnected by this call, and queued posts they cancelled.
    revoked: int
    cancelled_schedules: int


class PauseAccessRequest(BaseModel):
    paused: bool


class PauseAccessResponse(BaseModel):
    access_paused: bool


class PauseGrantRequest(BaseModel):
    paused: bool


class BrowserApprovalRequest(BaseModel):
    require_browser_approval: bool


class BrowserApprovalResponse(BaseModel):
    require_browser_approval: bool


def _payload(db: Session, current_user: User) -> McpGrantsResponse:
    return McpGrantsResponse(
        grants=[McpGrantResponse(**row) for row in service.list_grants(db, current_user)],
        access_paused=current_user.mcp_access_paused_at is not None,
        require_browser_approval=bool(current_user.mcp_require_browser_approval),
        server_url=mcp_issuer(),
        available_scopes=list(MCP_SCOPES),
    )


@router.get("", response_model=McpGrantsResponse)
def list_mcp_grants(
    current_user: CurrentUser,
    db: DbSession,
) -> McpGrantsResponse:
    """The connected AI apps, plus the page's two global facts."""
    return _payload(db, current_user)


@router.get("/activity", response_model=McpActivityResponse)
def get_mcp_activity(
    current_user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    before: Annotated[int | None, Query(ge=1, le=9223372036854775807)] = None,
    client_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    status: McpActivityStatus | None = None,
    tool: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> McpActivityResponse:
    """Recorded tool calls and access changes belonging to this login only."""
    return McpActivityResponse(**list_activity(
        db, current_user, limit=limit, before=before,
        client_id=client_id, status=status, tool=tool,
    ))


@router.post("/prune", response_model=PruneOlderResponse)
def prune_older_mcp_grants(
    body: PruneOlderRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PruneOlderResponse:
    """Disconnect one app's older connections: superseded and idle 30 days.
    The rule is re-read under row locks, so a connection used since the page
    loaded stays. Answers with the fresh list."""
    from app.services.mcp_grant_groups import prune_older

    revoked, cancelled = prune_older(db, current_user, body.group)
    return PruneOlderResponse(
        **_payload(db, current_user).model_dump(),
        revoked=revoked,
        cancelled_schedules=cancelled,
    )


# Declared BEFORE /{grant_id}: FastAPI matches in declaration order, and a
# literal path that sits under a UUID parameter is a 422 waiting to happen.
@router.patch("/access", response_model=PauseAccessResponse)
def set_mcp_access_paused(
    body: PauseAccessRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PauseAccessResponse:
    """Pause (or resume) every connector's access, reads included. Nothing is
    disconnected."""
    return PauseAccessResponse(
        access_paused=service.set_access_paused(db, current_user, body.paused)
    )


@router.patch("/approval", response_model=BrowserApprovalResponse)
def set_mcp_browser_approval(
    body: BrowserApprovalRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> BrowserApprovalResponse:
    """Require approval in Postory for every AI-app publish, or ask in chat."""
    return BrowserApprovalResponse(
        require_browser_approval=service.set_require_browser_approval(
            db, current_user, body.require_browser_approval
        )
    )


@router.patch("/{grant_id}", response_model=McpGrantResponse)
def update_mcp_grant_scopes(
    grant_id: UUID,
    body: UpdateGrantScopesRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> McpGrantResponse:
    """Change what one connected app may do. Effective on its next call."""
    try:
        row = service.update_grant_scopes(db, current_user, grant_id, body.scopes)
    except ValueError as exc:  # normalize_scopes, if a caller bypasses the model
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return McpGrantResponse(**row)


@router.patch("/{grant_id}/pause", response_model=McpGrantResponse)
def set_mcp_grant_paused(
    grant_id: UUID,
    body: PauseGrantRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> McpGrantResponse:
    """Pause (or resume) ONE connected app. Nothing is disconnected, so it comes
    back with the same permissions and no reconnect. Effective on its next call.

    A revoked grant answers 404, the same as someone else's — there is nothing
    left to pause, and the two must stay indistinguishable.
    """
    from app.services import mcp_grant_pause

    return McpGrantResponse(
        **mcp_grant_pause.set_grant_paused(db, current_user, grant_id, body.paused)
    )


@router.delete("/{grant_id}", response_model=McpGrantResponse)
def revoke_mcp_grant(
    grant_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> McpGrantResponse:
    """Disconnect one AI app. Its tokens stop working on the next call."""
    return McpGrantResponse(**service.revoke_grant(db, current_user, grant_id))
