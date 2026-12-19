"""Onboarding checklist schemas."""

from typing import Literal, Optional

from pydantic import BaseModel


class OnboardingItemResponse(BaseModel):
    """Single onboarding checklist item."""

    key: str
    done: bool
    skipped: bool
    label: str
    description: str
    action_type: str  # "modal" or "navigate"
    action_target: str  # modal name or URL path
    # One-word-ish button word ("Connect", "Run", "Audit", "Post").
    cta: str = ""
    # Credit price of the action, when it costs credits. NULL for the free
    # steps. The FE renders the chip from this — the price is never written
    # into `label`/`description`, so a repricing in `app.plans` moves the copy.
    cost: Optional[float] = None
    # True when `cost` is a floor ("from N credits"); False = the exact price.
    # No step is priced from a floor since the recovery scan left.
    cost_from: bool = False
    # Journey role of the step: "setup" (connect) or "value" (a first real
    # result — the first one done fires `first_value_reached`).
    stage: Optional[Literal["setup", "value"]] = None


class OnboardingStatusResponse(BaseModel):
    """Full onboarding status."""

    completed: bool
    items: list[OnboardingItemResponse]
    completed_count: int
    skipped_count: int
    total: int
    # The one step to surface next: first item neither done nor skipped.
    next_key: Optional[str] = None
    # How `connect_ai` was done: "app" (an AI app over OAuth) or "key" (an API
    # key that made a successful call); None while not done, and on a
    # finished checklist (not evaluated).
    ai_connected_via: Optional[Literal["app", "key"]] = None
    # With "key": whether a key that made that call may publish and schedule
    # (`postory:publish`); None otherwise.
    ai_key_can_publish: Optional[bool] = None
