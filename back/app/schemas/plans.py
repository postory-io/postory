"""The price shapes the public API shares with the plan catalogue."""

from pydantic import BaseModel, Field

from app.edition_doc import ALWAYS_ZERO


class YoutubeBand(BaseModel):
    max_minutes: int
    credits: float = Field(description=ALWAYS_ZERO)
