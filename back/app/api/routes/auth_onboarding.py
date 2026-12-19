"""Signup welcome + onboarding journey routes (`/api/auth/welcome-*`, `/api/auth/onboarding*`).

Split out of ``auth.py`` (which had grown past the 500-line cap) on the seam
"session and credentials" vs "what a signed-in user does next". The router has
no prefix and no tags of its own: ``auth.py`` includes it into its ``/auth``
router, so paths, the "Authentication" tag and operation ids are unchanged.

Registration order is load-bearing: the literal ``/onboarding/flag/…`` route
is declared before the ``/onboarding/{step}`` catch-all.
"""

import logging
import re
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.auth import MessageResponse, UserResponse, WelcomeSkipRequest
from app.services.analytics import capture as analytics_capture
from app.services.signup_welcome import (
    mark_signup_welcome_done,
    skip_signup_welcome,
)

logger = logging.getLogger(__name__)

router = APIRouter()

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
ActiveUser = Annotated[User, Depends(get_current_active_user)]

# `start_setup_done`: every step of the start page's "Get Postory ready" was
# done once, so it never comes back and the page knows that before any read.
ALLOWED_ONBOARDING_FLAGS = {"popover_shown", "connect_modal_shown", "start_setup_done"}
# `start_hidden_<key>`: the user hid the start page's block (or card) with that
# dismiss key; `start_seen_<key>`: the band first showed it, for a block that
# lapses some days later (front/src/components/start/band/blocks.ts);
# `start_tried_<step>`: the user sent a "Try Postory" step's ask
# (front/src/components/start/band/trySteps.ts). Their value is when, as ISO 8601.
START_BAND_FLAG = re.compile(r"start_(hidden|seen|tried)_[a-z0-9_]{1,40}")


def _user_response(db: Session, user: User) -> UserResponse:
    from app.models.social_connection import SocialConnection

    has_connectors = (
        db.query(SocialConnection.id)
        .filter(SocialConnection.user_id == user.id)
        .first()
        is not None
    )
    response = UserResponse.model_validate(user)
    response.has_connectors = has_connectors
    return response


def _capture_welcome_finished(user: User, exit_kind: str, **extra: str) -> None:
    """``welcome_finished`` — the server twin of the browser's (TG-5a).

    Emitted on every successful call, after the service committed: the browser
    event can be lost to the full-page navigation that follows, this one cannot.
    The server sees only the endpoint, so its ``exit`` is ``finish`` or ``skip`` —
    the wizard's "later" arrives here as ``skip``. Best-effort: a capture that
    raises never changes the response.
    """
    try:
        analytics_capture(
            distinct_id=user.id,
            event="welcome_finished",
            properties={"exit": exit_kind, "source": "server", **extra},
        )
    except Exception:
        logger.warning("welcome_finished capture failed", exc_info=True)


def _require_step(step: str, *, skippable: bool = False) -> None:
    """``step`` is a journey item's key; with ``skippable``, one of Home's optional steps."""
    from app.services.onboarding import ALL_ITEM_KEYS, SKIPPABLE_KEYS

    if step not in (SKIPPABLE_KEYS if skippable else ALL_ITEM_KEYS):
        raise HTTPException(status_code=400, detail=f"Unknown onboarding step: {step}")


@router.post(
    "/welcome-done",
    response_model=MessageResponse,
    summary="Complete mandatory post-signup setup",
)
def welcome_done(
    current_user: ActiveUser,
    db: DbSession,
) -> MessageResponse:
    """Retire the welcome gate after a social account has been connected."""
    mark_signup_welcome_done(db, current_user)
    _capture_welcome_finished(current_user, "finish")
    return MessageResponse(message="OK")


@router.post(
    "/welcome-skip",
    response_model=MessageResponse,
    summary="Leave signup onboarding without finishing it",
)
def welcome_skip(
    data: WelcomeSkipRequest,
    current_user: ActiveUser,
    db: DbSession,
) -> MessageResponse:
    """Leave the welcome with its later steps undone; a new account starts its trial first."""
    skip_signup_welcome(db, current_user, stage=data.stage)
    _capture_welcome_finished(current_user, "skip", stage=data.stage)
    return MessageResponse(message="OK")


@router.get(
    "/onboarding-status",
    summary="Get onboarding checklist status",
)
def get_onboarding_status(
    current_user: CurrentUser,
    db: DbSession,
):
    """Get the current user's onboarding checklist status."""
    from app.services.onboarding import get_onboarding_status as _get_status

    return _get_status(db, current_user)


@router.post(
    "/onboarding/skip-all",
    response_model=UserResponse,
    summary="Skip entire onboarding",
)
def skip_all_onboarding(
    current_user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Skip the entire onboarding checklist."""
    from app.services.onboarding import skip_all_onboarding as _skip_all

    _skip_all(db, current_user)
    return _user_response(db, current_user)


@router.post(
    "/onboarding/show",
    response_model=UserResponse,
    summary="Show the onboarding journey again",
)
def show_onboarding(
    current_user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Undo skip-all (the journey card's Hide): the journey reads as never hidden."""
    from app.services.onboarding import show_onboarding as _show

    _show(db, current_user)
    return _user_response(db, current_user)


@router.patch(
    "/onboarding/flag/{flag}",
    response_model=MessageResponse,
    summary="Set onboarding flag",
)
def set_onboarding_flag(
    flag: str,
    current_user: CurrentUser,
    db: DbSession,
) -> MessageResponse:
    """Set a metadata flag in the onboarding checklist."""
    band = START_BAND_FLAG.fullmatch(flag) is not None
    if flag not in ALLOWED_ONBOARDING_FLAGS and not band:
        raise HTTPException(status_code=400, detail=f"Unknown flag: {flag}")

    from app.services.onboarding import set_onboarding_flag as _set_flag

    _set_flag(db, current_user, flag, datetime.now(timezone.utc).isoformat() if band else True)
    return MessageResponse(message="OK")


@router.patch(
    "/onboarding/{step}",
    response_model=UserResponse,
    summary="Complete onboarding step",
)
def complete_onboarding_step(
    step: str,
    current_user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Mark an onboarding checklist step as done."""
    from app.services.onboarding import complete_onboarding_step as _complete

    _require_step(step)
    _complete(db, current_user, step)
    return _user_response(db, current_user)


@router.patch(
    "/onboarding/{step}/skip",
    response_model=UserResponse,
    summary="Skip onboarding step",
)
def skip_onboarding_step(
    step: str,
    current_user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Mark an onboarding checklist step as skipped."""
    from app.services.onboarding import skip_onboarding_step as _skip

    _require_step(step, skippable=True)
    _skip(db, current_user, step)
    return _user_response(db, current_user)


@router.patch(
    "/onboarding/{step}/unskip",
    response_model=UserResponse,
    summary="Unskip onboarding step",
)
def unskip_onboarding_step(
    step: str,
    current_user: CurrentUser,
    db: DbSession,
) -> UserResponse:
    """Undo a skip on an onboarding checklist step."""
    from app.services.onboarding import unskip_onboarding_step as _unskip

    _require_step(step, skippable=True)
    _unskip(db, current_user, step)
    return _user_response(db, current_user)
