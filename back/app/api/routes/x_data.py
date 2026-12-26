"""Channel data: the Data page's API, for X, Threads and Bluesky.

Mounted at ``/api/accounts`` beside ``connectors.py``. Every path here is
``/{connection_id}/data/...``, so the literal-before-parameter ordering hazard
that governs ``connectors.py`` (``/x/callback`` vs ``/{connection_id}``) does not
apply — nothing here can shadow anything there.

Ownership is enforced server-side on every route: a connection is its owner's,
unless the caller may reach other users' data (``foreign_access``).

The one write is ``POST /{id}/data/refresh`` (``x_data.refresh.start_refresh``:
a press always reads the network again: the live run joined, or 1 credit). The import product's writes — runs,
cancel, settings, reset — went with it.

Thin, like every route module: the gate, the hold, the walk and the settlement
all live in ``services/x_data``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.models.x_import import XImportRun
from app.schemas.x_data import (
    RefreshDataRequest,
    RefreshDataResponse,
    XDataContentPage,
    XDataRun,
    XDataRunList,
    XDataSummary,
)
from app.services.foreign_access import reaches_others
from app.services.guest_guard_core import AtCapacity
from app.services.networks.registry import require_network_available
from app.services.plan_limits import paused_connection_ids
from app.services.x_data import (
    classify, pending_answers, platform_metrics, provenance, read, refresh, runs,
)
from app.services.x_data.platform_run import platform_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/accounts", tags=["X account data"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]

RUN_PAGE_LIMIT = 50


def _visible(db: Session, user: User, connection_id: UUID) -> SocialConnection:
    """The connection, if this caller may see it. 404 otherwise — never 403.

    A foreign id must not be distinguishable from a missing one (``foreign_access`` says who sees past it).
    """
    connection = (
        db.query(SocialConnection).filter(SocialConnection.id == connection_id).one_or_none()
    )
    if connection is None or (connection.user_id != user.id and not reaches_others(user)):
        raise HTTPException(status_code=404, detail="Connection not found")
    # The owner's channel paused past the plan's channels does not exist outside Settings →
    # Channels: 404, like a foreign id. Another user's channel, for a
    # caller who may reach it, stays open.
    if connection.user_id == user.id and connection.id in paused_connection_ids(db, user.id):
        raise HTTPException(status_code=404, detail="Connection not found")
    # A network in preview stays closed to an owner who lost preview access:
    # 403 ``network_not_available``, as MCP and connect refuse.
    require_network_available(user, connection.platform)
    return connection


def _connection(db: Session, user: User, connection_id: UUID) -> SocialConnection:
    """:func:`_visible`, on a network whose data Postory reads."""
    connection = _visible(db, user, connection_id)
    # The engine's own platform set: the registry's archive networks.
    if connection.platform not in classify.ARCHIVE_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Account data is available for {classify.archive_network_names(user)} accounts only",
        )
    return connection


def _run_or_404(db: Session, connection: SocialConnection, run_id: UUID) -> XImportRun:
    run = (
        db.query(XImportRun)
        .filter(XImportRun.id == run_id, XImportRun.social_connection_id == connection.id)
        .one_or_none()
    )
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


# --------------------------------------------------------------------------- #
# Read
# --------------------------------------------------------------------------- #
@router.get("/{connection_id}/data", response_model=XDataSummary)
def get_data_summary(
    connection_id: UUID, current_user: CurrentUser, db: DbSession
) -> XDataSummary:
    connection = _connection(db, current_user, connection_id)
    # Read-repair: a run whose worker died leaves a hold nothing else settles.
    runs.fail_stale_runs(db, connection_id=connection.id)
    return XDataSummary.model_validate(read.summary(db, connection, actor=current_user))


@router.get("/{connection_id}/data/content", response_model=XDataContentPage)
def get_data_content(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    stream: str = Query(
        "posts",
        pattern="^(posts|replies|received_replies)$",
        description=(
            "`received_replies` lists replies OTHER people left on the user's "
            "posts; its items have their own shape (author, in_reply_to, answered, "
            "my_answer, low_quality)."
        ),
    ),
    limit: int = Query(50, ge=1, le=100),
    before_posted_at: Optional[datetime] = None,
    before_id: Optional[str] = None,
    q: Optional[str] = Query(
        None,
        max_length=200,
        description=(
            "Free-text filter on the item's body — case-insensitive, matches "
            "anywhere. Composes with the keyset cursor, and narrows the "
            "`coverage` returned beside the page to the matches."
        ),
    ),
    answered: Optional[bool] = Query(
        None,
        description=(
            "`received_replies` only: true keeps replies the user answered, false "
            "the unanswered ones; omitted lists both. Narrows `coverage` too. "
            "Ignored for the other streams."
        ),
    ),
    answer: Optional[str] = Query(
        None,
        pattern="^failed$",
        description=(
            "`received_replies` only: `failed` keeps replies whose answer failed "
            "to send — the list Home's failed-replies row opens. Composes with "
            "the cursor and narrows `coverage`. Ignored for the other streams."
        ),
    ),
) -> XDataContentPage:
    connection = _connection(db, current_user, connection_id)
    page = read.list_content(
        db, connection.id, stream=stream, limit=limit,
        before_posted_at=before_posted_at, before_id=before_id, q=q,
        answered=answered, answer=answer,
    )
    # Here and not in the serialisers: they take a model row and return a dict,
    # and this is the one seam that sees every stream (`content.list_content`
    # hands `received_replies` to `received_read`).
    provenance.stamp_content_page(db, connection, stream, page)
    if stream != "received_replies":
        # What the platform can count: no Bluesky views, no Threads counts
        # before its insights start — said, never sent as zeros.
        platform_metrics.shape_page(page, connection.platform)
    if stream == "received_replies":
        # The answer still waiting to go out (a draft or a queued reply) sits
        # under the reply it answers — the Drafts tabs no longer list it.
        pending_answers.stamp_pending_answers(db, connection, page)
    return XDataContentPage.model_validate(page)


@router.get("/{connection_id}/data/runs", response_model=XDataRunList)
def list_data_runs(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    limit: int = Query(20, ge=1, le=RUN_PAGE_LIMIT),
    before_created_at: Optional[datetime] = None,
    before_id: Optional[UUID] = None,
) -> XDataRunList:
    """Keyset history. Columns only — never ``result_json`` (pattern: list_scans)."""
    connection = _connection(db, current_user, connection_id)
    query = db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id)
    if before_created_at is not None:
        query = query.filter(
            (XImportRun.created_at < before_created_at)
            | (
                (XImportRun.created_at == before_created_at)
                & (XImportRun.id < (before_id or UUID(int=0)))
            )
        )
    rows = (
        query.order_by(XImportRun.created_at.desc(), XImportRun.id.desc())
        .limit(limit + 1)
        .all()
    )
    return XDataRunList(
        runs=[XDataRun.model_validate(read.serialize_run(r)) for r in rows[:limit]],
        has_more=len(rows) > limit,
    )


@router.get("/{connection_id}/data/runs/{run_id}", response_model=XDataRun)
def get_data_run(
    connection_id: UUID, run_id: UUID, current_user: CurrentUser, db: DbSession
) -> XDataRun:
    connection = _connection(db, current_user, connection_id)
    run = _run_or_404(db, connection, run_id)
    return XDataRun.model_validate(read.serialize_run(run, detail=True))


# --------------------------------------------------------------------------- #
# Write
# --------------------------------------------------------------------------- #
@router.post("/{connection_id}/data/refresh", response_model=RefreshDataResponse)
def refresh_data(
    connection_id: UUID,
    payload: RefreshDataRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RefreshDataResponse:
    """Refresh this account's data — 1 credit, at any time.

    Refusals: ``refresh_not_supported`` (LinkedIn: nothing to read, never
    charged), ``credit_limit`` (429, no credits — nothing inserted),
    ``platform_user_id_missing``/``x_user_id_missing`` (reconnect), 503 at the
    X provider wall, 409 only on an insert race.
    """
    connection = _visible(db, current_user, connection_id)
    try:
        result = refresh.start_refresh(
            db, connection, trigger=payload.trigger, user=current_user,
            idempotency_key=payload.idempotency_key, reuse_fresh=False,
        )
    except refresh.RefreshNotSupported:
        raise HTTPException(
            status_code=400,
            detail={"code": "refresh_not_supported", "message":
                    f"{platform_name(connection.platform)} does not let Postory read "
                    "this account's posts, so there is nothing to refresh."},
        )
    except runs.XUserIdMissing:
        code = "x_user_id_missing" if connection.platform == "x" else "platform_user_id_missing"
        raise HTTPException(
            status_code=400,
            detail={"code": code, "message":
                    f"Reconnect this {platform_name(connection.platform)} account "
                    "to refresh its data."},
        )
    except runs.ActiveRunConflict:
        live = runs.active_run_for(db, connection.id)
        message = (
            "This account's writing profile is being rebuilt. Try again in a minute."
            if live is not None and live.kind == "voice"
            else "A refresh is already running for this account"
        )
        raise HTTPException(status_code=409, detail={"code": "refresh_active", "message": message})
    except AtCapacity as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return RefreshDataResponse.model_validate({
        **result.payload(),
        "run": read.serialize_run(result.run, detail=True),
    })
