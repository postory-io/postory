"""Mention search for the composer: who a post on one of the
user's accounts may ``@``-mention. Owner only (another user's account is a
404); the body is ``services/mentions.py``'s."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.mentions import MentionSearchResponse
from app.services import mentions
from app.services.loop_safe_locks import run_off_loop
from app.services.plan_limits import paused_connection_ids

router = APIRouter(prefix="/accounts", tags=["Connectors"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/{connection_id}/mentions")
@limiter.limit("60/minute")
async def search_mentions(
    request: Request,
    connection_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    q: Annotated[str, Query(min_length=1, max_length=mentions.MAX_QUERY_CHARS)],
    limit: Annotated[int, Query(ge=1, le=mentions.MAX_RESULTS)] = mentions.MAX_RESULTS,
    exact: bool = False,
) -> MentionSearchResponse:
    """Accounts matching ``q`` (the text after ``@``), at most ``limit``.
    ``exact`` also checks ``q`` as one whole X handle (a paid lookup, cached
    and capped per day): the composer sends it once the user paused on it."""
    connection = await run_off_loop(mentions.owned_connection, db, current_user.id, connection_id)
    # A channel paused past the plan's channels does not exist outside Settings → Channels:
    # 404, like a foreign id.
    if connection is None or connection.id in await run_off_loop(
        paused_connection_ids, db, current_user.id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connection not found")
    found = await mentions.search(db, connection, q, limit, exact_lookup=exact)
    return MentionSearchResponse.model_validate(found.as_dict())
