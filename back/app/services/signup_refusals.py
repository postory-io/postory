"""Sign-up and onboarding refusals, as server product analytics events.

Every way a person can be turned away between the sign-up form and a working
account is captured here, server side: browser events are lost for everyone who
declines cookies. A refusal the person met through their own input (a wrong
password, an old link, a taken address) is an event, never an ERROR line —
ERROR is for our faults and provider outages, which the callers log themselves.

No email address, token or password ever goes into a property. ``distinct_id``
is the user's UUID when the refusal belongs to an account; when none is known
the event is personless (a random id, ``$process_person_profile: False``), so it
is counted without minting a product analytics person. A failed password login with no
account behind it is not captured at all: that is a typo or a guesser, and
counting it would only measure brute force.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional, Union
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.services.analytics import capture as analytics_capture
from app.services.oauth_attempts import attempt_fields

logger = logging.getLogger(__name__)


def _who(user_id: Optional[Union[str, UUID]], anonymous_id: Optional[str] = None) -> tuple[str, dict]:
    """``(distinct_id, extra props)``: the user, else a personless id."""
    if user_id:
        return str(user_id), {}
    return anonymous_id or uuid4().hex, {"$process_person_profile": False}


def login_refused(user_id: Optional[UUID], reason: str) -> None:
    """``login_refused``: ``bad_credentials`` | ``no_password`` | ``email_not_verified``."""
    if not user_id:
        return
    analytics_capture(distinct_id=user_id, event="login_refused", properties={"reason": reason})


def signup_refused(user_id: UUID, *, code: str, existing_unverified: bool) -> None:
    """``signup_refused`` — keyed to the account already holding the address."""
    analytics_capture(
        distinct_id=user_id,
        event="signup_refused",
        properties={"code": code, "existing_unverified": existing_unverified},
    )


def email_verify_failed(reason: str, user_id: Optional[UUID] = None) -> None:
    """``email_verify_failed``: ``unknown`` (never issued, or already used — a used
    link's token is cleared, so the two cannot be told apart) | ``expired``."""
    distinct_id, extra = _who(user_id)
    analytics_capture(
        distinct_id=distinct_id,
        event="email_verify_failed",
        properties={"reason": reason, **extra},
    )


def signup_password_dropped(user_id: UUID) -> None:
    """``signup_password_dropped``: the verification link was opened outside the registering browser, so the
    password chosen there is gone and the page asks for a new one (``password_set`` when they give it)."""
    analytics_capture(distinct_id=user_id, event="signup_password_dropped", properties={})


def password_set(user_id: UUID) -> None:
    """``password_set``: an account with no password got one, after the verification link or in Settings."""
    analytics_capture(distinct_id=user_id, event="password_set", properties={})


def password_reset_completed(user_id: UUID) -> None:
    """``password_reset_completed``: the reset link set a new password."""
    analytics_capture(distinct_id=user_id, event="password_reset_completed", properties={})


def password_reset_failed(reason: str, user_id: Optional[UUID] = None) -> None:
    """``password_reset_failed``: ``unknown`` | ``expired`` | ``rotated`` (the
    account moved address, or a newer link replaced it, while this one was open)."""
    distinct_id, extra = _who(user_id)
    analytics_capture(
        distinct_id=distinct_id,
        event="password_reset_failed",
        properties={"reason": reason, **extra},
    )


def verification_email_skipped(user_id: UUID, reason: str, *, path: str) -> None:
    """``verification_email_skipped``: the person is told a letter is on its way
    and none was sent — ``suppressed`` (the address bounced before) or
    ``cooldown`` (one was sent to it moments ago)."""
    logger.info(
        "Verification letter not sent (%s) for user %s via %s",
        reason,
        user_id,
        path,
        extra={"user_id": str(user_id), "skip_reason": reason},
    )
    analytics_capture(
        distinct_id=user_id,
        event="verification_email_skipped",
        properties={"reason": reason, "user_id": str(user_id), "path": path},
    )


def google_login_refused(reason: str, user_id: Optional[UUID] = None) -> None:
    """``google_login_refused`` — a refusal of the person's Google credential or
    address, never a Google outage (that is an ERROR in ``authenticate_google``)."""
    distinct_id, extra = _who(user_id)
    analytics_capture(
        distinct_id=distinct_id,
        event="google_login_refused",
        properties={"reason": reason, **extra},
    )


def _attempt_props(payload: Any) -> tuple[str, dict]:
    """The X attempt the ticket carried, so these events join the attempt's
    ``oauth_attempt_*`` events on the same personless id."""
    attempt = attempt_fields(payload)
    distinct_id, extra = _who(None, attempt.get("attempt_id"))
    return distinct_id, {**attempt, **extra}


def x_signup_email_required(exchanged: dict) -> None:
    """``x_signup_email_required``: X gave no address, so the person is asked to type one."""
    distinct_id, props = _attempt_props(exchanged)
    analytics_capture(distinct_id=distinct_id, event="x_signup_email_required", properties=props)


def x_signup_refused(reason: str, ticket_payload: Any) -> None:
    """``x_signup_refused`` at complete-signup: ``ticket_expired`` |
    ``connected_elsewhere`` | ``email_domain_blocked`` | ``registration_closed``
    | ``email_taken`` | ``x_account_taken``."""
    distinct_id, props = _attempt_props(ticket_payload)
    analytics_capture(
        distinct_id=distinct_id,
        event="x_signup_refused",
        properties={"reason": reason, **props},
    )


@contextmanager
def x_signup_refusal(
    reason: Union[str, Callable[[HTTPException], str]], ticket_payload: Any
) -> Iterator[None]:
    """Report the refusal a guard raises inside the block, then re-raise it."""
    try:
        yield
    except HTTPException as exc:
        x_signup_refused(reason(exc) if callable(reason) else reason, ticket_payload)
        raise
