"""The ``/analytics`` page's API: one account's overview over today, yesterday or 7 to 365 days.

Thin: the numbers are ``services/analytics_overview.overview`` (over
``x_data/performance`` and the daily metric history). The caller's own X,
Threads or Bluesky account only; a foreign id answers 404 like a missing one.
"""

from __future__ import annotations

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.analytics import AnalyticsDay, AnalyticsDays, AnalyticsOverview
from app.services import analytics_overview
from app.services.networks.registry import require_network_available
from app.services.plan_limits import paused_connection_ids, plan_features
from app.services.x_data.classify import ARCHIVE_PLATFORMS, archive_network_names

router = APIRouter(prefix="/analytics", tags=["analytics"])

CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/overview", response_model=AnalyticsOverview)
def get_analytics_overview(
    current_user: CurrentUser,
    db: DbSession,
    connection_id: Annotated[UUID, Query(description="The account to show.")],
    days: Annotated[AnalyticsDays, Query(description="The period: 7, 30, 90 or 365 days, as far back as the plan reads.")] = (
        AnalyticsDays.month
    ),
    day: Annotated[Optional[AnalyticsDay], Query(description="One day instead of `days`: today so far, or yesterday.")] = None,
) -> AnalyticsOverview:
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == current_user.id)
        .one_or_none()
    )
    # A channel paused past the plan's channels does not exist outside Settings → Channels:
    # 404, like a foreign id.
    if connection is None or connection.id in paused_connection_ids(db, current_user.id):
        raise HTTPException(status_code=404, detail="Connection not found")
    if connection.platform not in ARCHIVE_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Analytics is available for {archive_network_names(current_user)} accounts only",
        )
    require_network_available(current_user, connection.platform)
    if day is None:
        plan_features.require_up_to(current_user, "analytics_days", int(days))
    return AnalyticsOverview.model_validate(
        analytics_overview.overview(db, connection, current_user, int(days), day=day.value if day else None)
    )
