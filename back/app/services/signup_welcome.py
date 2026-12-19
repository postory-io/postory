"""Durable post-signup welcome state shared by every authentication method."""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models.user import User
from app.plans import is_paid_plan
from app.services.access import SubscriptionRequired, has_write_access, is_trialing

logger = logging.getLogger(__name__)

WELCOME_KEY = "signup_welcome"
WELCOME_NEXT_KEY = "signup_welcome_next"
# The longest destination kept, as the signup schemas' ``next`` (schemas/auth.py).
WELCOME_NEXT_MAX_LENGTH = 512
# Promo code captured at signup. Exists only to survive the register →
# verify-in-another-tab → welcome gap that localStorage cannot cross; popped
# alongside WELCOME_NEXT_KEY once the wizard reaches a terminal state.
WELCOME_PROMO_KEY = "signup_welcome_promo"
WELCOME_REQUIRES_CONNECT_KEY = "signup_welcome_requires_connect"
LEGACY_X_KEY = "x_welcome"
LEGACY_X_NEXT_KEY = "x_welcome_next"
#: Left the welcome with no trial, into view mode: it opens again, on connecting the
#: channels, once the account has a plan. Only an account from before the plans still can
#: (:func:`awaits_first_plan`). Not ``skipped``, which accounts of 2026-07 may still hold.
NO_PLAN = "no_plan"

_UNFINISHED = frozenset({"pending", "awaiting_verification", NO_PLAN})
_OPENS_WITH_PLAN = "Start your free trial to open Postory."


def welcome_state(user: User) -> Optional[str]:
    """Return the canonical state, falling back to pre-generalization X rows."""
    checklist = user.onboarding_checklist or {}
    value = checklist.get(WELCOME_KEY)
    if isinstance(value, str):
        return value
    legacy = checklist.get(LEGACY_X_KEY)
    return legacy if isinstance(legacy, str) else None


def awaits_first_plan(user: User) -> bool:
    """A new account that never started a trial or a plan: the app opens with its first one

    Not one from before the plans (``payg_access``), nor one whose trial or plan ended: they
    have data here, and view mode (``services/access``) keeps it in their reach. Credits
    alone (a promo code's, support's) open nothing: they are spent once the trial starts.
    """
    from app.services.plan_limits import enforcement_active

    if not settings.subscription_sales_enabled or user.payg_access or not enforcement_active(user):
        return False
    if user.trial_used_at is not None or user.credit_period_end is not None:
        return False  # it had one
    if is_paid_plan(user.plan) or is_trialing(user):
        return False
    return welcome_state(user) in _UNFINISHED


def require_first_plan(user: User) -> None:
    """Refuse an account that still :func:`awaits_first_plan`."""
    if awaits_first_plan(user):
        raise SubscriptionRequired(_OPENS_WITH_PLAN)


def requires_signup_welcome(user: User) -> bool:
    """The welcome is owed: never left, or left in view mode by an account that can connect
    now or that should never have been let past it."""
    if not settings.HAS_WELCOME:
        return False
    state = welcome_state(user)
    return state == "pending" or (state == NO_PLAN and (has_write_access(user) or awaits_first_plan(user)))


def arm_signup_welcome(
    user: User,
    *,
    state: str,
    next_path: Optional[str] = None,
    requires_connect: bool = False,
    promo_code: Optional[str] = None,
) -> None:
    """Set welcome state on a newly-created account without committing."""
    checklist = dict(user.onboarding_checklist or {})
    checklist[WELCOME_KEY] = state
    checklist[WELCOME_REQUIRES_CONNECT_KEY] = requires_connect
    if next_path:
        checklist[WELCOME_NEXT_KEY] = next_path
    if promo_code:
        checklist[WELCOME_PROMO_KEY] = promo_code
    user.onboarding_checklist = checklist


def carry_sign_in_next(db: Session, user: User, next_path: Optional[str]) -> None:
    """Make a sign-in's own ``next`` the welcome's exit while it is pending.

    The exit is stored once at signup, so an existing account signing in from
    a funnel (an AI app's consent link, ``/ai-apps/connect?txn=…``) would go to
    /welcome and leave it for the old exit, losing the connect. The newest
    destination wins; it survives the wizard's OAuth and payment round trips
    because it lives on the user.
    """
    from app.schemas.auth import normalize_auth_next_path

    if next_path is not None and len(next_path) > WELCOME_NEXT_MAX_LENGTH:
        # An over-long ?next is ignored, never a failed sign-in.
        return
    next_path = normalize_auth_next_path(next_path)
    if not next_path or not requires_signup_welcome(user):
        return
    checklist = dict(user.onboarding_checklist or {})
    if checklist.get(WELCOME_NEXT_KEY) == next_path:
        return
    checklist[WELCOME_NEXT_KEY] = next_path
    user.onboarding_checklist = checklist
    db.commit()


def promote_signup_welcome_after_verification(user: User) -> bool:
    """Arm the wizard after mailbox ownership is proven.

    Returns True when a pending marker was promoted. Legacy X signups are
    upgraded in place so links sent before this generalization still work.
    """
    checklist = dict(user.onboarding_checklist or {})
    if checklist.get(WELCOME_KEY) == "awaiting_verification":
        checklist[WELCOME_KEY] = "pending"
        user.onboarding_checklist = checklist
        return True
    if checklist.get(LEGACY_X_KEY) == "awaiting_verification":
        checklist[LEGACY_X_KEY] = "pending"
        user.onboarding_checklist = checklist
        return True
    return False


def mark_signup_welcome_done(db: Session, user: User) -> None:
    """Finish onboarding: refused to a new account before its trial, whichever route asks.

    A connection is not required: a user can skip the connect step and add an
    account later from /accounts.
    """
    # Serialize terminal welcome transitions on the user row. Without this,
    # two callbacks can both observe ``pending`` and emit completion analytics.
    db.refresh(user, with_for_update=True)
    _refuse_before_first_plan(db, user)

    checklist = dict(user.onboarding_checklist or {})
    already_done = checklist.get(WELCOME_KEY) == "done"
    checklist[WELCOME_KEY] = "done"
    checklist.pop(WELCOME_NEXT_KEY, None)
    checklist.pop(WELCOME_PROMO_KEY, None)
    if LEGACY_X_KEY in checklist:
        checklist[LEGACY_X_KEY] = "done"
        checklist.pop(LEGACY_X_NEXT_KEY, None)
    user.onboarding_checklist = checklist
    db.commit()
    logger.info("Welcome finished user_id=%s plan=%s again=%s", user.id, user.plan, already_done)

    if not already_done:
        # Closes the signup funnel in product analytics: user_registered →
        # social_account_connected(entry_point=welcome) → this. Without it the
        # wizard's abandonment rate is unmeasurable.
        from app.services.analytics import capture as analytics_capture

        analytics_capture(
            distinct_id=user.id,
            event="signup_welcome_completed",
            properties={"requires_connect": bool(checklist.get(WELCOME_REQUIRES_CONNECT_KEY))},
        )


def _refuse_before_first_plan(db: Session, user: User) -> None:
    """:func:`require_first_plan` for a caller that holds the user row's lock."""
    if awaits_first_plan(user):
        db.commit()  # release the row lock before the refusal (see db_locks.py)
        # No button of ours asks for this: a page that does lost its way.
        logger.info("Welcome exit refused before the first plan user_id=%s", user.id)
        from app.services.analytics import capture as analytics_capture

        analytics_capture(
            distinct_id=user.id, event="welcome_exit_refused", properties={"state": welcome_state(user)},
        )
        raise SubscriptionRequired(_OPENS_WITH_PLAN)


def skip_signup_welcome(db: Session, user: User, *, stage: str) -> None:
    """Leave the welcome without finishing it.

    An account that can connect is done with it. One in view mode keeps
    :data:`NO_PLAN`: its channels and AI apps are still to come, after the trial.
    """
    # Refresh under a row lock before checking the terminal state. The second
    # of two simultaneous skip requests waits here, then sees ``no_plan`` and
    # returns without emitting duplicate analytics.
    db.refresh(user, with_for_update=True)
    _refuse_before_first_plan(db, user)
    if not requires_signup_welcome(user):
        db.commit()  # release the row lock before returning (see db_locks.py)
        return

    if has_write_access(user):
        mark_signup_welcome_done(db, user)
        return

    checklist = dict(user.onboarding_checklist or {})
    checklist[WELCOME_KEY] = NO_PLAN
    checklist.pop(WELCOME_NEXT_KEY, None)
    checklist.pop(WELCOME_PROMO_KEY, None)
    if LEGACY_X_KEY in checklist:
        checklist[LEGACY_X_KEY] = NO_PLAN
        checklist.pop(LEGACY_X_NEXT_KEY, None)
    user.onboarding_checklist = checklist
    db.commit()
    logger.info("Welcome left with no plan user_id=%s stage=%s", user.id, stage)

    from app.services.analytics import capture as analytics_capture

    analytics_capture(
        distinct_id=user.id,
        event="signup_welcome_skipped",
        properties={
            "stage": stage,
            "requires_connect": bool(checklist.get(WELCOME_REQUIRES_CONNECT_KEY)),
        },
    )
