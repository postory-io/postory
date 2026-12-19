"""User factories.

Contract: session first, everything
else keyword-only, every field defaulted, uniqueness from ``uuid4().hex[:8]`` (never a
module-level counter — that breaks under xdist), ``db.flush()`` and never ``db.commit()``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.user import User
from app.utils.security import create_access_token, hash_password
from tests.factories.clock import created_stamp

__all__ = ["make_user", "make_paid_user", "auth_headers"]


#: Accounts made with no word on access (``make_user``): they may act at any balance.
ACTIVE_WHATEVER_THE_BALANCE: set[uuid.UUID] = set()


def make_user(
    db: Session,
    *,
    email: str | None = None,
    name: str = "Test User",
    password: str | None = None,
    is_admin: bool = False,
    is_test_user: bool = True,
    is_email_verified: bool = True,
    status: str = "active",
    plan: str = "free",
    plan_source: str = "system",
    plan_started_at: datetime | None = None,
    plan_expires_at: datetime | None = None,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
    subscription_status: str | None = None,
    current_period_end: datetime | None = None,
    cancel_at_period_end: bool = False,
    profile_audit_monthly_limit: int | None = None,
    created_at: datetime | None = None,
    email_prefs: bool = True,
    payg_access: bool | None = None,
    **extra: Any,
) -> User:
    """Build a persisted ``User`` (+ its EmailNotificationPreferences mirror).

    ``app.services.auth.register_user`` creates an ``EmailNotificationPreferences`` row
    right after the user, so every real user in the product has one. The factory mirrors
    that in the same flush, otherwise email/notification code paths ``NoneType``-crash on
    factory-made users.

    ``password=None`` (the default) writes the literal ``"unusable"`` hash — bcrypt at
    rounds=12 costs ~250 ms per call, so only pass ``password=`` when the test actually
    exercises a login/verify path.

    ``payg_access=None`` (the default) is an account that may act even at 0 credits, so a
    test of anything but access never has to give it a plan or a balance (the rule is
    held open by ``tests/fixtures/guards.py``). Pass True or False for the real rule:
    an account from before the plans, or one since; at 0 credits both are in view mode.

    Extra keyword arguments are passed straight through to the ``User`` constructor
    (``google_id``, ``avatar_url``, ``subscription_paused``, ``scheduled_plan``, …).
    """
    now = created_stamp()
    # Historical column: ``grace_deadline`` gated the subscription-only era's
    # read-only mode. Post-sunset (2026-08 pay-as-you-go) ``access_state`` is
    # unconditionally ACTIVE and nothing reads it, but the column survives on
    # real rows, so the factory keeps writing a plausible value; ``setdefault``
    # lets a test that cares pass its own (including None).
    if plan == "free" and plan_source == "system":
        extra.setdefault("grace_deadline", now + timedelta(days=14))
    user = User(
        id=uuid.uuid4(),
        email=email or f"user-{uuid.uuid4().hex[:8]}@test.postory",
        name=name,
        password_hash=hash_password(password) if password else "unusable",
        is_admin=is_admin,
        is_test_user=is_test_user,
        is_email_verified=is_email_verified,
        status=status,
        plan=plan,
        plan_source=plan_source,
        plan_started_at=plan_started_at or now - timedelta(days=3),
        plan_expires_at=plan_expires_at,
        stripe_customer_id=stripe_customer_id,
        stripe_subscription_id=stripe_subscription_id,
        subscription_status=subscription_status,
        current_period_end=current_period_end,
        cancel_at_period_end=cancel_at_period_end,
        profile_audit_monthly_limit=profile_audit_monthly_limit,
        payg_access=payg_access is not False,
        created_at=created_at or now,
        updated_at=now,
        **extra,
    )
    if payg_access is None:
        ACTIVE_WHATEVER_THE_BALANCE.add(user.id)
    db.add(user)
    # Two flushes, not one: `EmailNotificationPreferences.user_id` is a plain column with
    # no ORM relationship to User, so the unit of work has no dependency edge to order the
    # INSERTs by and emits the child first — ForeignKeyViolation on every make_user().
    db.flush()
    if email_prefs:
        db.add(EmailNotificationPreferences(user_id=user.id))
        db.flush()
    return user


def make_paid_user(
    db: Session,
    *,
    plan: str = "pro",
    subscription_status: str = "active",
    **kw: Any,
) -> User:
    """A user whose payment-provider mirror columns look like a PRE-SUNSET live subscription.

    Post-sunset this shape only occurs as a straggler row awaiting the webhook
    tombstone — which is exactly what the guard/tombstone tests need to build.
    ``stripe_customer_id`` / ``stripe_subscription_id`` get unique test ids so the
    partial unique index on ``users.stripe_customer_id`` never collides across
    tests. Any field can be overridden through ``**kw``.
    """
    now = created_stamp()
    kw.setdefault("stripe_customer_id", f"cus_test{uuid.uuid4().hex[:8]}")
    kw.setdefault("stripe_subscription_id", f"sub_test{uuid.uuid4().hex[:8]}")
    kw.setdefault("current_period_end", now + timedelta(days=20))
    kw.setdefault("plan_source", "stripe")
    return make_user(db, plan=plan, subscription_status=subscription_status, **kw)


def auth_headers(user: User) -> dict[str, str]:
    """Authorization header for ``user``.

    A real signed token, so the request goes through the real decode path in
    ``get_current_user`` (including the admin and status claims).

    ``token_version`` is passed through, so a test that revokes a user's sessions
    and then re-derives headers gets a *working* token — the point being that the
    old header object it captured earlier does not.
    """
    token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}
