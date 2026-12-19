"""Connection side effects and welcome marker for X authentication."""

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.x_connector_auth import _upgrade_avatar_url, refresh_user_avatar_from_x
from app.services.signup_welcome import (
    mark_signup_welcome_done,
    promote_signup_welcome_after_verification,
)

logger = logging.getLogger(__name__)


def _profile_name(profile: dict) -> Optional[str]:
    return profile.get("name") or profile.get("username")


async def link_confirmed_x_identity(db: Session, user: User, profile: dict) -> None:
    """Link an X-confirmed email and finish any pending email registration."""
    from app.services.auth import refuse_unconfirmed_address

    refuse_unconfirmed_address(db, user)
    incoming_x_user_id = profile.get("id")
    was_unverified = not user.is_email_verified
    dropped_x = None
    if was_unverified:
        # X has just proved the mailbox. An X sign-in already on the row came
        # from someone who typed this address: it, its channel
        # and every session opened on the row so far are not this person's.
        from app.services.auth import drop_unproven_sign_ins

        dropped_x = drop_unproven_sign_ins(db, user, reason="x_link_unverified")
    if not user.x_user_id:
        user.x_user_id = incoming_x_user_id
        user.x_username = profile.get("username")
    elif user.x_user_id != incoming_x_user_id:
        # One Postory user can connect several X accounts, but the User row has
        # one stable sign-in anchor. Do not let it oscillate between accounts.
        logger.info("X login: preserving primary X identity for user %s", user.id)

    report_registration = bool(user.registration_event_pending)
    if was_unverified:
        # Everything on an unverified row can have been planted by somebody who
        # registered another person's address. X has now proved the mailbox, so
        # discard the attacker-controlled password/profile just as Google does.
        user.password_hash = None
        user.name = _profile_name(profile)
        user.avatar_url = _upgrade_avatar_url(profile.get("profile_image_url"))
    else:
        if not user.name:
            user.name = _profile_name(profile)
        refresh_user_avatar_from_x(
            user, incoming_x_user_id, profile.get("profile_image_url")
        )

    if was_unverified:  # stamp the transition only, never a legacy verified row
        user.mark_email_verified()
    user.email_verification_token = None
    user.email_verification_expires = None
    user.registration_event_pending = False
    promote_signup_welcome_after_verification(user)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    if dropped_x and dropped_x != incoming_x_user_id:
        from app.services.auth import disconnect_unproven_x_connection

        await disconnect_unproven_x_connection(db, user, dropped_x)

    if was_unverified:
        from app.services.ab import conversions as ab_conversions
        from app.services.signup_entitlements import apply_signup_entitlements

        ab_conversions.safe_record(db, user_id=user.id, goal="email_verified")
        db.commit()
        # X has just proved the mailbox, exactly as a verification click or a
        # Google sign-in would, so the row becomes entitled at the same moment.
        # Without this an email registration that was finished through "Continue
        # with X" got its account verified but neither the welcome credits nor
        # the promo code stashed at signup — the one entry path of the three
        # that silently dropped both.
        apply_signup_entitlements(db, user)
    if report_registration:
        from app.services.auth import _track_registration
        from app.services.lifecycle_emails.welcome import queue_welcome_letter

        _track_registration(user, method="x", source=user.signup_source)
        queue_welcome_letter(user)


def attach_x_connection(
    db: Session, user: User, data: dict, background_tasks: BackgroundTasks
) -> Optional[Any]:
    """Attach/refresh X without allowing a connection failure to block login."""
    from app.services.access import SubscriptionRequired
    from app.services import oauth_attempts
    from app.services.x_connector_auth import SCOPE_VARIANT_READ, normalize_scope_variant

    if normalize_scope_variant(data.get("scope_variant")) == SCOPE_VARIANT_READ:
        # A read-only sign-in token cannot post, so it must never become
        # a connection (nor overwrite a write-capable one of a returning user).
        # The account exists; Connect X later asks the write scopes.
        # But its grant has just revoked that write-capable row's grant: X keeps
        # one live grant per X account per client app. The row read
        # ``valid`` until a publish hit 401 (INFRA browser-7c0cf29a, 12-11: a
        # sign-in from the AI-apps connect page, then the post 5 min later; three
        # earlier users the same way). Probe it now, so X's answer decides — dead
        # → ``expired`` and the reconnect prompt while the user is here.
        x_user_id = (data.get("profile") or {}).get("id")
        if x_user_id and background_tasks is not None:
            from app.services.token_refresh_x_siblings import probe_x_sibling_grants

            background_tasks.add_task(probe_x_sibling_grants, None, x_user_id)
        return None
    from app.services.connector_events import capture_social_connected
    from app.services.plan_limits import LimitExceeded
    from app.services.x_connector import upsert_x_connection

    try:
        # No `analyze_healthy_existing` any more: a healthy reconnect is
        # tokens + profile for EVERY entry point, sign-in and manual
        # reconnect alike, so the decision lives in upsert_x_connection.
        connection = upsert_x_connection(db, user.id, data, background_tasks)
        if getattr(connection, "connection_event_needed", False):
            capture_social_connected(
                db,
                user,
                connection,
                entry_point="x_login",
                attempt=oauth_attempts.attempt_fields(data),
            )
        return connection
    except SubscriptionRequired:
        # Every X sign-up: a new account is in view mode until its trial, and
        # connects its X in the welcome after it.
        logger.info("X login: no channel for user %s before a plan", user.id)
    except (HTTPException, LimitExceeded) as exc:
        logger.warning(
            "X login: could not attach connection for user %s (%s)", user.id, exc
        )
    except Exception:
        logger.error(
            "X login: unexpected failure attaching connection for user %s",
            user.id,
            exc_info=True,
        )
    db.rollback()
    return None


def mark_x_welcome_done(db: Session, user: User) -> None:
    """Backward-compatible alias for the generic welcome completion."""
    mark_signup_welcome_done(db, user)
