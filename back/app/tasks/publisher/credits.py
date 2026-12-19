"""Paying for one delivery: charge it after it lands, refuse it before it goes.

Both publish paths use both helpers. Neither ever raises — the failure modes are
deliberately asymmetric and documented per function.
"""

from .constants import get_logger

logger = get_logger()


def charge_publish_credit(db, user_id, **source) -> None:
    """Debit the delivery that just went out, if this user's plan charges for one.

    Takes a user id rather than a User because both call sites hold a row, not an
    owner. Silent on every failure by design: the post is already live, and the
    one outcome worse than losing a credit is telling the user their publish
    failed when it did not.
    """
    from app.models.user import User
    from app.services.publish_credits import charge_publish

    try:
        user = db.query(User).filter(User.id == user_id).one_or_none()
        if user is not None:
            charge_publish(db, user, **source)
    except Exception:  # noqa: BLE001 - see docstring
        logger.error(
            "Failed to charge a publish credit",
            exc_info=True,
            extra={"failure_kind": "publish_credit_charge_failed", "user_id": str(user_id)},
        )
        db.rollback()


def publish_credits_exhausted(db, user_id, *, cost=None) -> bool:
    """Whether this delivery must be held because the account cannot pay for it.

    Checked immediately before the platform call rather than at claim time: a
    post scheduled two weeks ago should be paid for with the balance the user has
    when it goes out, and they may well have topped up in between.
    """
    from app.models.user import User
    from app.services.publish_credits import (
        publish_cost,
        publish_credits_available,
    )

    try:
        user = db.query(User).filter(User.id == user_id).one_or_none()
        if user is None:
            return False
        cost = publish_cost(user) if cost is None else float(cost)
        if cost <= 0:
            return False
        from app.services.plan_limits import enforcement_active

        if not enforcement_active(user):
            return False
        return publish_credits_available(db, user) < cost
    except Exception:  # noqa: BLE001 - fail OPEN: never block a publish on a meter bug
        logger.error(
            "Failed to check publish credits; allowing the publish",
            exc_info=True,
            extra={"failure_kind": "publish_credit_check_failed", "user_id": str(user_id)},
        )
        db.rollback()
        return False


def refusal_code(db, user_id) -> str:
    """The failure code of a delivery the balance does not cover: credits where the
    account may buy them, else the plan it needs."""
    from app.models.user import User
    from app.services import publish_failure_codes as failure_codes
    from app.services.plan_limits import extra_credits

    user = db.get(User, user_id)
    _can, why_not = extra_credits.can_purchase(user) if user is not None else (True, None)
    return failure_codes.PLAN_NEEDED if why_not in ("trial", "plan_required") else failure_codes.CREDITS_EXHAUSTED


def price_scheduled(db, sp, conn, *, parts, reply_to, transfer_accepted, started_at) -> bool:
    """Freeze this delivery's price and, for an X post of a plan, reserve it
    (``publish_credits.freeze_delivery_price``). False: held for credits or a plan,
    the row failed and its owner told; nothing is sent."""
    from app.models.user import User
    from app.services.plan_limits import LimitExceeded
    from app.services.publish_credits import freeze_delivery_price, is_reserved

    owner = db.get(User, sp.user_id)
    if owner is None:
        return True
    try:
        price = freeze_delivery_price(db, owner, sp, platform=conn.platform, parts=parts, reply_to=reply_to)
    except LimitExceeded:
        hold_scheduled(db, sp, conn, started_at=started_at)
        return False
    if transfer_accepted or (sp.published_part_count or 0) > 0 or is_reserved(db, sp):
        return True
    if publish_credits_exhausted(db, sp.user_id, cost=price):
        hold_scheduled(db, sp, conn, started_at=started_at)
        return False
    return True


def hold_scheduled(db, sp, conn, *, started_at) -> None:
    """Stop before part 1, with the ordinary credit-failure notification."""
    import time
    from app.services import publish_failure_codes as failure_codes
    from . import outcomes
    from .constants import (
        CREDITS_CTA_LABEL, CREDITS_CTA_PATH, CREDITS_EXHAUSTED_ERROR, PLAN_CTA_LABEL, PLAN_CTA_PATH, PLAN_NEEDED_ERROR,
        TRIAL_CTA_LABEL, TRIAL_CTA_PATH,
    )
    from .outcomes import notify_scheduled_failure

    code = refusal_code(db, sp.user_id)
    plan = code == failure_codes.PLAN_NEEDED
    trial = plan and _on_trial(db, sp.user_id)
    sp.status = "failed"
    sp.failure_code = code
    sp.last_error = PLAN_NEEDED_ERROR if plan else CREDITS_EXHAUSTED_ERROR
    outcomes.commit_scheduled_outcome(db, sp, success=False)
    logger.info("Held scheduled post %s: %s", sp.id, code)
    notify_scheduled_failure(
        db,
        sp,
        conn,
        error=sp.last_error,
        duration_ms=int((time.monotonic() - started_at) * 1000),
        # The post is fine and the account is fine — the only thing that
        # unblocks this is paying, so send them there.
        cta_override=TRIAL_CTA_PATH if trial else PLAN_CTA_PATH if plan else CREDITS_CTA_PATH,
        cta_label=TRIAL_CTA_LABEL if trial else PLAN_CTA_LABEL if plan else CREDITS_CTA_LABEL,
    )


def _on_trial(db, user_id) -> bool:
    """Whether the account is in its free trial, which only starting its plan lifts a wall of."""
    from app.models.user import User
    from app.plans import PlanTier

    user = db.get(User, user_id)
    return user is not None and user.plan == PlanTier.TRIAL.value
