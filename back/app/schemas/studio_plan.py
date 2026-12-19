"""The Studio work panel's Plan tab: ``GET /api/sessions/{id}/plan``."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

from app.schemas.post_delivery import NextPartResponse


class PlanAccount(BaseModel):
    """One of the chat's publishing accounts the week covers."""

    id: str
    platform: str
    platform_username: Optional[str] = None
    platform_display_name: Optional[str] = None
    platform_avatar_url: Optional[str] = None


class PlanMedia(BaseModel):
    """One of a post's files, as the row's thumbnail draws it."""

    url: str
    media_type: str
    mime_type: Optional[str] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


class PlanItem(BaseModel):
    """A free posting slot, a delivery or a dated draft (``services/studio_plan.week_plan``).

    ``id`` is the delivery's id, ``draft:<post id>`` or ``slot:<account>:<iso time>``.
    """

    id: str
    kind: Literal["slot", "scheduled", "draft"]
    connection_id: str
    at: datetime
    post_id: Optional[str] = None
    scheduled_post_id: Optional[str] = None
    # A delivery's status: pending, reminded, publishing, published, failed.
    status: Optional[str] = None
    text: Optional[str] = None
    # A post this chat saved or scheduled: highlighted in the week.
    from_this_chat: bool = False
    # A delivery's exact status, as ``ScheduledPostResponse`` names it (``studio_plan_group``).
    mode: Optional[str] = None
    failure_code: Optional[str] = None
    media_reason: Optional[str] = None
    published_part_count: int = 0
    delivery_stage: Optional[str] = None
    next_part: Optional[NextPartResponse] = None
    platform_deleted: bool = False
    superseded: bool = False
    tiktok_inbox: bool = False
    # Who made it, and what it carries.
    created_via: Optional[str] = None
    client_kind: Optional[str] = None
    client_label: Optional[str] = None
    media: list[PlanMedia] = []


class SessionPlanResponse(BaseModel):
    start: datetime
    end: datetime
    accounts: list[PlanAccount]
    items: list[PlanItem]
    # The shown posts' rows at the same time on accounts outside the list: with them
    # a card names every account its post goes to, and moves whole.
    group_items: list[PlanItem] = []
    group_accounts: list[PlanAccount] = []
    # The listed accounts whose posting slots are off (they have no free slots).
    slots_off: list[str] = []
    # How many of the chat's accounts are no longer connected.
    disconnected: int = 0
    # This chat's first delivery or dated draft at or after ``start``, however far
    # ahead (``studio_plan.chat_first_at``): the tab opens on its week. None: none.
    chat_first_at: Optional[datetime] = None
    # The first post of any chat on these accounts from now on: a week with nothing left
    # opens on its week (Sunday night showed the empty week ending).
    next_at: Optional[datetime] = None


class QueueAccountTime(BaseModel):
    connection_id: str
    at: datetime


class QueueTimeResponse(BaseModel):
    """``GET /api/sessions/{id}/posts/{post_id}/queue-time``: the time the board card's
    Queue would take now (``schedule_queue.card_queue_time``). ``at``: the one time every
    account takes, null when they differ or none has a slot; ``times``: each account's."""

    at: Optional[datetime] = None
    times: list[QueueAccountTime] = []
