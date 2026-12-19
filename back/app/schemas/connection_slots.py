"""Posting slots of one account: ``GET/PUT /api/accounts/{connection_id}/slots``
and ``PUT …/slots/enabled``."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.services.publish.queue import MAX_SLOTS


class PostingSlot(BaseModel):
    """One weekly posting time, in the user's calendar timezone."""

    #: 0 = Monday … 6 = Sunday.
    weekday: int = Field(ge=0, le=6)
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="HH:MM, 24-hour")


class PostingSlotsUpdate(BaseModel):
    """The account's whole slot list; ``[]`` returns it to the default slots."""

    slots: list[PostingSlot] = Field(max_length=MAX_SLOTS)


class PostingSlotsEnabledUpdate(BaseModel):
    """Turn the account's posting slots on or off; the saved slots stay either way."""

    enabled: bool


class PostingSlotsResponse(BaseModel):
    connection_id: uuid.UUID
    #: False: the user turned slots off — no queue, ``upcoming`` and ``free``
    #: empty; ``slots`` is still the saved (or default) list, restored when on.
    enabled: bool
    #: Sorted by weekday, then time.
    slots: list[PostingSlot]
    #: ``user`` (saved), ``best_hours`` (the account's best hours, every day)
    #: or ``default`` (09:00 and 17:00 every day: too little history).
    source: Literal["user", "best_hours", "default"]
    #: The calendar timezone the times are in.
    tz: str
    #: The next free slots, soonest first: where "next slot" puts the next posts.
    upcoming: list[datetime]
    #: With ``free_from``/``free_to``: every slot in that window a post could
    #: take now (the pace's gap and daily cap counted), none taken — the
    #: calendar's Day draws them.
    free: list[datetime] = Field(default_factory=list)
