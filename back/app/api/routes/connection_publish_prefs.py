"""An account's publish prefs — its finisher, the closing part sent after every
thread of at least ``finisher_min_parts`` parts (``services/post_plan.py``).

``GET`` answers the saved prefs, or the defaults (no finisher) when none are
saved; ``PUT`` changes the supplied fields. The prefs row is shared with the
account's posting slots (``connection_slots.py``); neither route touches the
other's columns.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.plan_limits import paused_connection_ids
from app.schemas.connection_publish_prefs import PublishPrefsResponse, PublishPrefsUpdate

router = APIRouter(prefix="/accounts", tags=["Connectors"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _connection(db: Session, user: User, connection_id: UUID) -> SocialConnection:
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user.id)
        .first()
    )
    # A channel paused past the plan's channels does not exist outside Settings → Channels:
    # 404, like a foreign id.
    if not connection or connection.id in paused_connection_ids(db, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connection not found")
    return connection


def _answer(db: Session, connection: SocialConnection, prefs) -> PublishPrefsResponse:
    from app.services.publish.account_prefs import finisher_view
    from app.services.publish.remembered import last_choices

    return PublishPrefsResponse(
        connection_id=connection.id, last_settings=last_choices(db, connection), **finisher_view(connection, prefs),
    )


@router.get("/{connection_id}/publish-prefs")
def get_publish_prefs(
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> PublishPrefsResponse:
    """The account's finisher (saved, or none) and its last remembered settings."""
    from app.services.post_plan import load_prefs

    connection = _connection(db, current_user, connection_id)
    return _answer(db, connection, load_prefs(db, connection.id))


@router.put("/{connection_id}/publish-prefs")
@limiter.limit("30/minute")
def update_publish_prefs(
    request: Request,
    connection_id: UUID,
    body: PublishPrefsUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> PublishPrefsResponse:
    """Change the account's finisher; only supplied fields change
    (``services/publish/account_prefs``, MCP's ``update_publish_settings`` too)."""
    from app.services.publish import account_prefs

    connection = _connection(db, current_user, connection_id)
    sent = body.model_dump(include=body.model_fields_set)
    # An empty body still names the network's finisher: refused where there is none.
    prefs = account_prefs.apply(
        db, current_user, connection, account_prefs.PrefsChange(finisher=sent or {"finisher_enabled": None}),
    )
    return _answer(db, connection, prefs)
