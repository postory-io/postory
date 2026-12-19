"""Sign in / sign up with X.

A single X consent both authenticates the person and yields a fully-scoped X
token, so this flow creates the Postory account *and* the ``SocialConnection`` in
one pass — the connection is built by ``x_connector.upsert_x_connection``, so a
signup account is indistinguishable from one connected manually afterwards.

Identity is anchored on X's numeric user id (``users.x_user_id``), never the
handle, which X lets anyone rename.

Three shapes of outcome:

* **sign in** — ``x_user_id`` already known;
* **link** — X handed over a ``confirmed_email`` that matches an existing user;
* **sign up** — a new user, either straight away (X gave a confirmed address) or
  after the caller supplies one (X gives no address for accounts without a
  confirmed email, and there is no second endpoint to ask).

One refusal: an X id held only as another user's connection signs nobody in
(``x_login_guards.refuse_if_connected_elsewhere``) — nor a legacy duplicate
that knows the X id but holds no connection of its own.

The no-email case parks the whole exchange in a short-lived Redis *ticket*
instead of writing a placeholder user. A half-real row with a synthetic address
would be reachable by every lifecycle email, every uniqueness check and every
listing of users, for a signup that may simply be abandoned at the email prompt.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.utils.security import emailed_token_digest
from app.services.oauth_state import consume_state, issue_state
from app.services.x_login_guards import guard_new_user, refuse_if_connected_elsewhere
from app.services.x_login_ticket import (
    consume_signup_ticket,
    issue_signup_ticket,
    peek_signup_ticket,
)
from app.services import first_touch, signup_refusals
from app.services.signup_refusals import x_signup_refusal
from app.services.signup_welcome import arm_signup_welcome
from app.services.x_login_connection import (
    attach_x_connection,
    link_confirmed_x_identity,
    mark_x_welcome_done,
)
from app.services.x_connector_auth import (
    X_OAUTH2_AUTHORIZE_URL,
    login_scopes_for,
    X_OAUTH2_TOKEN_URL,
    _pkce_pair,
    _upgrade_avatar_url,
    refresh_user_avatar_from_x,
    _x_basic_auth_header,
    fetch_x_login_profile,
)

logger = logging.getLogger(__name__)

__all__ = [
    "attach_x_connection",
    "exchange_x_login_code",
    "get_x_login_auth_url",
    "mark_x_welcome_done",
    "resolve_x_login",
    "complete_x_signup",
]

_X_LOGIN_PKCE_PREFIX = "x:login:pkce:"

#: ``oauth_state`` normally binds state to a logged-in Postory user. Sign-in has
#: no user yet, so Redis uses this sentinel while ``routes/auth_x.py`` supplies
#: the missing browser binding with an HttpOnly, per-state cookie. Both checks
#: are required: Redis makes state single-use; the cookie prevents forwarding an
#: attacker's unused callback URL into a victim's browser (login CSRF).
_ANON_OWNER = "x-login-anonymous"

# ─── Authorize ─────────────────────────────────────────────────────


def get_x_login_auth_url(
    *,
    next_path: Optional[str] = None,
    visitor_id: Optional[str] = None,
    source: Optional[str] = None,
    promo_code: Optional[str] = None,
    attempt: Optional[dict] = None,  # oauth_attempts.new_attempt (T-2)
) -> dict:
    """Build the OAuth 2.0 (PKCE) authorization URL for "Continue with X".

    ``next_path`` / ``visitor_id`` / ``source`` / ``promo_code`` ride in the state
    payload rather than the redirect URI: X only calls back the one registered
    URI, and losing ``visitor_id`` across the round trip would silently strip A/B
    attribution from every X signup — while losing ``promo_code`` would mean a
    ``/register?promote=CODE`` visitor who clicks "Continue with X" lands on Free
    instead of the plan the code comps.
    """
    if not settings.x_client_id:
        logger.error("X login not configured: x_client_id missing")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Signing in with X is not available right now.",
        )
    from app.schemas.auth import normalize_auth_next_path

    verifier, challenge = _pkce_pair()
    state = issue_state(
        _X_LOGIN_PKCE_PREFIX,
        _ANON_OWNER,
        {
            "verifier": verifier,
            "next": normalize_auth_next_path(next_path),
            "visitor_id": visitor_id,
            "source": source,
            "promo_code": promo_code,
            **(attempt or {}),
        },
    )
    params = {
        "response_type": "code",
        "client_id": settings.x_client_id,
        "redirect_uri": settings.x_auth_redirect_uri,
        "scope": login_scopes_for((attempt or {}).get("scope_variant")),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return {"auth_url": f"{X_OAUTH2_AUTHORIZE_URL}?{urlencode(params)}", "state": state}


# ─── Token exchange ────────────────────────────────────────────────


async def exchange_x_login_code(code: str, state: str) -> dict:
    """Exchange the authorization code for tokens and the X profile.

    Consumes the state single-use (a replayed callback gets a 400), then reads
    the profile with ``include_email=True`` so ``confirmed_email`` comes back
    when the account has one.
    """
    payload = consume_state(_X_LOGIN_PKCE_PREFIX, _ANON_OWNER, state)
    verifier = payload.get("verifier")
    if not verifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired authorization. Please try again.",
        )

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            X_OAUTH2_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.x_auth_redirect_uri,
                "code_verifier": verifier,
            },
            headers={
                "Authorization": _x_basic_auth_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
    if resp.status_code != 200:
        logger.error(
            "X login token exchange failed (status=%d): %s",
            resp.status_code,
            resp.text[:300],
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not complete sign-in with X. Please try again.",
        )
    token = resp.json()
    profile = await fetch_x_login_profile(token["access_token"])

    return {
        "access_token": token["access_token"],
        "refresh_token": token.get("refresh_token"),
        "expires_in": int(token.get("expires_in") or 7200),
        "scope": token.get("scope"),
        "profile": profile,
        "next": payload.get("next"),
        "visitor_id": payload.get("visitor_id"),
        "source": payload.get("source"),
        "promo_code": payload.get("promo_code"),
    }


# ─── User creation / resolution ────────────────────────────────────


def _profile_name(profile: dict) -> Optional[str]:
    return profile.get("name") or profile.get("username")


async def _create_x_user(
    db: Session,
    *,
    email: str,
    profile: dict,
    email_verified: bool,
    visitor_id: Optional[str],
    source: Optional[str],
    next_path: Optional[str],
    promo_code: Optional[str] = None,
) -> User:
    """Create a user from an X identity.

    ``email_verified`` is True only when the address came from X's
    ``confirmed_email`` — X vouches for it, exactly as Google does. A
    hand-typed address goes in unverified and gets the normal verification mail.

    Mirrors the tail of ``authenticate_google``: preferences row, registration
    tracking, A/B stitch, welcome mail. The generic signup-welcome marker routes
    the user into the post-signup wizard, and is set here only — signing in or
    linking an existing account must never create it.
    """
    from app.services.auth import (
        EMAIL_VERIFICATION_TTL,
        _track_registration,
    )
    from app.services.ab import conversions as ab_conversions

    # A typed address where no letter can be sent: the X sign-in alone opens the account.
    admitted = not email_verified and not settings.sends_letters
    proven = email_verified or admitted
    verification_token = None if proven else secrets.token_urlsafe(32)

    user = User(
        email=email.strip(),
        name=_profile_name(profile),
        avatar_url=_upgrade_avatar_url(profile.get("profile_image_url")),
        x_user_id=profile.get("id"),
        x_username=profile.get("username"),
        is_email_verified=email_verified,
        admitted_unconfirmed=admitted,
        email_verification_token=(
            None if verification_token is None else emailed_token_digest(verification_token)
        ),
        email_verification_expires=(
            None if proven else datetime.now(timezone.utc) + EMAIL_VERIFICATION_TTL
        ),
        signup_source=source,
        # An unverified address is not a proven signup yet: verify_email fires
        # user_registered for it, the same as an email registration.
        registration_event_pending=not email_verified,
        last_login_at=datetime.now(timezone.utc),
        attribution=first_touch.current(),
    )
    arm_signup_welcome(
        user,
        state="pending" if proven else "awaiting_verification",
        next_path=next_path,
        requires_connect=False,
        promo_code=promo_code,
    )
    if email_verified:
        user.mark_email_verified()  # stamps email_verified_at in the insert
    db.add(user)
    db.commit()
    db.refresh(user)

    db.add(EmailNotificationPreferences(user_id=user.id))
    db.commit()

    ab_conversions.register_signup(db, visitor_id=visitor_id, user_id=user.id)
    db.commit()

    if email_verified:
        # X handed us a verified address, so the account is entitled immediately.
        # When it didn't, the verification click grants instead (verify_email).
        from app.services.signup_entitlements import apply_signup_entitlements

        apply_signup_entitlements(db, user)

        _track_registration(user, method="x", source=source)
        from app.services.lifecycle_emails.welcome import queue_welcome_letter

        queue_welcome_letter(user)
    elif admitted:
        from app.services.signup_entitlements import apply_signup_entitlements

        apply_signup_entitlements(db, user)
    else:
        await _send_x_verification_email(db, user, verification_token)

    return user


async def _send_x_verification_email(
    db: Session, user: User, verification_token: str
) -> None:
    """Send the standard verification mail, honouring suppression + cooldown.

    Best-effort by design, exactly as in ``register_user``: the account exists
    either way and /auth/resend-verification is the recovery path.
    """
    from app.models.email_suppression import is_suppressed
    from app.services.email import send_verification_email
    from app.services.email_cooldown import FLOW_VERIFICATION, try_reserve_email_send

    if is_suppressed(db, user.email, transactional=True):
        signup_refusals.verification_email_skipped(user.id, "suppressed", path="x_signup")
        return
    if not try_reserve_email_send(FLOW_VERIFICATION, user.email):
        signup_refusals.verification_email_skipped(user.id, "cooldown", path="x_signup")
        return
    # Verification activates the X welcome marker, so land there immediately.
    # The marker also protects this across devices if a legacy mail drops `next`.
    await send_verification_email(
        user.email, verification_token, "/welcome", user_id=user.id
    )


def _has_own_connection(db: Session, user: User) -> bool:
    return (
        db.query(SocialConnection.id)
        .filter(SocialConnection.user_id == user.id)
        .first()
        is not None
    )


async def resolve_x_login(db: Session, data: dict) -> dict:
    """Turn an exchanged X profile into a signed-in user, or ask for an email.

    Returns either ``{"status": "authenticated", "user", "is_new_user", "next"}``
    or ``{"status": "email_required", "ticket", "profile"}``.
    """
    profile = data["profile"]
    x_user_id = profile.get("id")
    if not x_user_id:
        # No stable subject means no identity — without this guard the lookup
        # below becomes ``x_user_id IS NULL`` and matches an arbitrary account.
        logger.error("X login: /users/me returned no user id")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X did not identify an account. Please try again.",
        )

    user = db.query(User).filter(User.x_user_id == x_user_id).first()
    if user:
        if not _has_own_connection(db, user):
            # A duplicate made before still holds this x_user_id
            # while another user owns the X connection.
            refuse_if_connected_elsewhere(db, profile, current_user=user)
        user.x_username = profile.get("username")
        if not user.name:
            user.name = _profile_name(profile)
        refresh_user_avatar_from_x(user, x_user_id, profile.get("profile_image_url"))
        user.last_login_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "status": "authenticated",
            "user": user,
            "is_new_user": False,
            "next": data.get("next"),
        }

    refuse_if_connected_elsewhere(db, profile)  # Before any create/link/ticket
    email = (profile.get("confirmed_email") or "").strip()
    if not email:
        # X has no address to give (the account has none confirmed, or the user
        # declined the email permission). Hold everything and ask.
        return {
            "status": "email_required",
            "ticket": issue_signup_ticket(data),
            "profile": profile,
        }

    from app.services.auth import get_user_by_email

    existing = await get_user_by_email(db, email)
    if existing:
        await link_confirmed_x_identity(db, existing, profile)
        return {
            "status": "authenticated",
            "user": existing,
            "is_new_user": False,
            "next": data.get("next"),
        }

    guard_new_user(db, email)
    try:
        user = await _create_x_user(
            db,
            email=email,
            profile=profile,
            email_verified=True,
            visitor_id=data.get("visitor_id"),
            source=data.get("source"),
            next_path=data.get("next"),
            promo_code=data.get("promo_code"),
        )
    except IntegrityError:
        # Two tabs can finish independent states for the same X identity at the
        # same time. The unique indexes choose one winner; resolve that row into
        # the normal returning-user path instead of leaking a public 500.
        db.rollback()
        user = db.query(User).filter(User.x_user_id == x_user_id).first()
        if user is None:
            user = await get_user_by_email(db, email)
            if user is not None:
                await link_confirmed_x_identity(db, user, profile)
        if user is None:
            logger.error("X login identity race had no resolvable winner")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That account was updated elsewhere. Please sign in again.",
            )
        return {
            "status": "authenticated",
            "user": user,
            "is_new_user": False,
            "next": data.get("next"),
        }
    return {
        "status": "authenticated",
        "user": user,
        "is_new_user": True,
        "next": data.get("next"),
    }


async def complete_x_signup(db: Session, ticket: str, email: str) -> dict:
    """Finish a held signup once the user supplies an address.

    An address already on file is **refused**, not linked. Unlike X's
    ``confirmed_email``, nobody has vouched for this one — it is typed by
    whoever holds the X account, so linking would hand them the existing
    Postory account.
    """
    # Validate off a peek so a refusal (address already registered, blocked
    # domain, registration closed) leaves the ticket alive — the user corrects
    # the address in the same form instead of restarting the whole X consent.
    # The ticket is consumed only once creation is actually going to happen.
    with x_signup_refusal("ticket_expired", None):
        payload = peek_signup_ticket(ticket)
    profile = payload.get("profile") or {}
    email = email.strip()
    with x_signup_refusal("connected_elsewhere", payload):
        refuse_if_connected_elsewhere(db, profile)  # a ticket issued before

    with x_signup_refusal(
        lambda exc: "registration_closed" if exc.status_code == 403 else "email_domain_blocked",
        payload,
    ):
        guard_new_user(db, email)

    from app.services.auth import get_user_by_email

    if await get_user_by_email(db, email):
        signup_refusals.x_signup_refused("email_taken", payload)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "That email is already registered. Sign in with it, then connect "
                "your X account in Channels."
            ),
        )

    # Guard the X identity too: two people racing the same held signup, or a
    # replayed ticket, must not create a second account for one X profile.
    if profile.get("id") and (
        db.query(User).filter(User.x_user_id == profile.get("id")).first()
    ):
        signup_refusals.x_signup_refused("x_account_taken", payload)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This X account is already linked to a Postory account. Sign in instead.",
        )

    # Single-use from here: a parallel submit that lost this GETDEL gets the
    # standard expired-ticket 400 instead of racing user creation.
    with x_signup_refusal("ticket_expired", payload):
        payload = consume_signup_ticket(ticket)
    profile = payload.get("profile") or {}

    try:
        user = await _create_x_user(
            db,
            email=email,
            profile=profile,
            email_verified=False,
            visitor_id=payload.get("visitor_id"),
            source=payload.get("source"),
            next_path=payload.get("next"),
            promo_code=payload.get("promo_code"),
        )
    except IntegrityError:
        db.rollback()
        winner = None
        if profile.get("id"):
            winner = db.query(User).filter(User.x_user_id == profile.get("id")).first()
        if winner is not None:
            return {
                "status": "authenticated",
                "user": winner,
                "is_new_user": False,
                "next": payload.get("next"),
                "tokens": payload,
            }
        signup_refusals.x_signup_refused("email_taken", payload)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That email was registered in another request. Sign in instead.",
        )
    return {
        "status": "authenticated",
        "user": user,
        "is_new_user": True,
        "requires_email_verification": not user.is_admitted,
        "next": payload.get("next"),
        "tokens": payload,
    }
