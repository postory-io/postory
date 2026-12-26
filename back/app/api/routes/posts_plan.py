"""``GET /api/posts/{post_id}/delivery-plan`` — what the saved post sends to an
account, in order and when: the thread parts with their delays, the account's
finisher and the first comment (``services/post_plan.effective_delivery_plan``,
the resolver preflight, both publishers and the MCP preview read).

Its own module beside ``posts.py`` (same ``/posts`` prefix and ``/api`` mount)
so that one stays under the file cap.
"""

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, defer

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import DeliveryPlanResponse, DeliveryPlansResponse, PlannedPartResponse
from app.services import posts as posts_service
from app.services.plan_limits import paused_connection_ids

router = APIRouter(prefix="/posts", tags=["Posts"])
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _plan(db: Session, post, connection: SocialConnection) -> DeliveryPlanResponse:
    from app.services.post_plan import effective_delivery_plan

    parts = effective_delivery_plan(db, post, connection)
    return DeliveryPlanResponse(
        connection_id=connection.id,
        platform=connection.platform,
        handle=connection.platform_username,
        parts=[
            PlannedPartResponse(
                n=index,
                text=part.text,
                media_ids=list(part.media_ids or []),
                delay_seconds=getattr(part, "delay_seconds", None),
                kind=getattr(part, "kind", "thread"),
                reply_to=getattr(part, "reply_to", "previous"),
            )
            for index, part in enumerate(parts, start=1)
        ],
    )


@router.get("/{post_id}/delivery-plan", response_model=DeliveryPlansResponse)
def get_delivery_plan(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    connection_id: Optional[UUID] = Query(default=None),
) -> DeliveryPlansResponse:
    """What the post sends to `connection_id`, in order and when — or, without
    it, to every account the draft is for (its primary and marked accounts)."""
    from app.services.post_variants import draft_target_ids

    post, _connection = posts_service.get_post(db, current_user, post_id)
    # A channel paused past the plan's channels does not exist here.
    paused = paused_connection_ids(db, current_user.id)
    connections = {
        str(row.id): row
        for row in db.query(SocialConnection)
        # The two post/reply JSON mirrors run to ~1 MB; nothing here reads them.
        .options(defer(SocialConnection.last_posts), defer(SocialConnection.last_replies))
        .filter(SocialConnection.user_id == current_user.id)
        .all()
        if row.id not in paused
    }
    if connection_id is not None:
        connection = connections.get(str(connection_id))
        if connection is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
        targets = [connection]
    else:
        targets = [connections[key] for key in draft_target_ids(post, connections)]
    return DeliveryPlansResponse(
        post_id=post.id, plans=[_plan(db, post, connection) for connection in targets]
    )
