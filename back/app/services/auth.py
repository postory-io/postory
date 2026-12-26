"""Authentication service for user registration, login, and password management."""

import functools
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from google.auth.exceptions import TransportError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models.user import User
from app.plans import get_plan
from app.services import account_closing, analytics, first_touch, owner
from app.services.ab import conversions as ab_conversions
from app.services.coded_http_error import (
    CURRENT_PASSWORD_INCORRECT,
    EMAIL_BOUNCES,
    EMAIL_NOT_VERIFIED,
    EMAIL_TAKEN,
    MAIL_NOT_SENT,
    MAIL_NOT_SET_UP,
    NOTHING_TO_CONFIRM,
    SIGN_IN_TO_CONFIRM,
    CodedHTTPException,
)
from app.services.user_deletion import purge_adk_sessions, purge_user_data
from app.services.email import (
    send_password_reset_email,
    send_verification_email,
    should_send_email,
)
from app.services.email_cooldown import (
    FLOW_PASSWORD_RESET,
    FLOW_VERIFICATION,
    release_email_send,
    try_reserve_email_send,
)
from app.models.email_notification_preferences import EmailNotificationPreferences
from app.services.email_preferences import ensure_preferences
from app.services.foreign_access import reaches_others
from app.services.internal_test_users import is_internal_test_user
from app.services.guest_lifecycle.contacts import link_guest_contact_to_user
from app.models.email_suppression import is_suppressed
from app.services.lifecycle_emails.welcome import queue_welcome_letter
from app.services.loop_safe_locks import run_off_loop
from app.services.login_throttle import (
    record_login_failure,
    record_login_success,
    throttle_login_attempt,
)
from app.services.session_revocation import revoke_user_tokens
from app.services.security_emails import PASSWORD_CHANGED, send_security_notice
from app.services import signup_refusals
from app.services.signup_entitlements import apply_signup_entitlements
from app.services.user_avatar import own_avatar_key
from app.services.signup_welcome import (
    arm_signup_welcome,
    promote_signup_welcome_after_verification,
)
from app.utils.security import (
    create_access_token,
    emailed_token_digest,
    hash_password,
    hash_password_async,
    verify_password_async,
)

logger = logging.getLogger(__name__)

# Google OAuth client ID — used to validate that tokens received from the FE
# were minted for *our* OAuth client. Without this audience check, any Google
# access token granted `email` scope to any third-party app could be replayed
# against /auth/google for account takeover.
GOOGLE_OAUTH_CLIENT_ID = settings.google_oauth_client_id

# How long a link in a verification email stays usable. Until this
# existed the token never expired, so a message in a years-old inbox still
# verified the address, auto-logged the account in and minted a 30-day JWT.
#
# 24 h rather than the password reset's 1 h: verification is not a "someone may
# have taken my account" path, it is the first thing a new user does, and people
# genuinely sign up and open the mail the next morning. Anyone who misses the
# window has a self-service way back — "resend verification email" rotates the
# token and the deadline together.
EMAIL_VERIFICATION_TTL = timedelta(hours=24)

# A real bcrypt hash, computed once at import, of a value no request can carry.
# `authenticate_user` verifies against this whenever the account does not exist
# or has no password, so a doomed login costs the same ~250 ms as a real one and
# response latency stops revealing who has an account.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def _is_internal_user(user: User) -> bool:
    """One of the service's own accounts (the ``is_internal`` analytics property); never raises."""
    try:
        return bool(reaches_others(user) or is_internal_test_user(user))
    except Exception:
        return False


def _track_registration(user: User, method: str, source: Optional[str] = None) -> None:
    """Capture user_registered server-side. FE event is unreliable (ad blockers,
    declined consent, init race) so backend is the source of truth for counts.

    Fired when the address is *proven*, not when the form is submitted: for an
    email signup that is ``verify_email``, for Google it is account creation
    (Google has already verified the mailbox). A typo'd or someone else's
    address never becomes a registration in the funnel."""
    if not analytics.enabled():
        return
    try:
        analytics.send(
            distinct_id=str(user.id),
            event="user_registered",
            properties={
                "method": method,
                # Only present on a funnel signup — an explicit null on every
                # organic one would just be noise in the property breakdown.
                **({"source": source} if source else {}),
                # $session_id + first_touch_*: no PII, consent-safe —
                # the browser only sends a session id when capture is on.
                **first_touch.event_props(user.attribution),
                # No "$set": {"email", "name"} here, deliberately.
                # This path runs server-side at registration with NO consent
                # signal available — the cookie banner has not been answered yet
                # and is not visible to the backend at all — so seeding an
                # identified person profile with a real email address in product analytics
                # Cloud US happened even for users who then clicked "Decline".
                # distinct_id is the user's UUID, which is enough to join events.
                # The frontend attaches email/name via analytics.identify() in
                # AuthContext, and that call IS consent-gated (AnalyticsProvider),
                # so identity arrives only when the user has actually accepted.
                # is_internal (no PII) lets product analytics drop Postory's own accounts;
                # read off the user itself, as the analytics cache has no new id yet.
                **({"$set": {"is_internal": True}} if _is_internal_user(user) else {}),
            },
        )
    except Exception:
        # Never breaks the signup, but a lost registration event is a hole in
        # the funnel: say so instead of swallowing it.
        logger.warning("user_registered capture failed", exc_info=True)


def normalize_email(email: str) -> str:
    """Fold an address to its comparison form: trimmed and lowercased.

    Every real mail provider treats the mailbox case-insensitively, so ``Bob@``
    and ``bob@`` are one inbox and must be one account. Used for
    *comparison* only — the stored value keeps whatever case the user typed, so
    their address still renders back the way they wrote it.
    """
    return (email or "").strip().lower()


async def get_user_by_email(db: Session, email: str) -> Optional[User]:
    """
    Get a user by email address, case-insensitively.

    Args:
        db: Database session
        email: User's email address

    Returns:
        User object if found, None otherwise

    Note:
        Matched on ``lower(email)``, which is backed by the unique functional
        index ``ix_users_email_lower_unique`` — so this is an index seek, not a
        scan, and the index guarantees at most one row can ever match.
    """
    return (
        db.query(User)
        .filter(func.lower(User.email) == normalize_email(email))
        .first()
    )


async def get_user_by_id(db: Session, user_id: UUID) -> Optional[User]:
    """
    Get a user by ID.

    Args:
        db: Database session
        user_id: User's UUID

    Returns:
        User object if found, None otherwise
    """
    return db.query(User).filter(User.id == user_id).first()


async def register_user(
    db: Session,
    email: str,
    password: str,
    name: Optional[str] = None,
    source: Optional[str] = None,
    verification_next: Optional[str] = None,
    visitor_id: Optional[str] = None,
    promo_code: Optional[str] = None,
    for_owner: bool = False,
) -> User:
    """
    Register a new user with email and password.

    Where no letter can be sent, and for the installation's owner (``for_owner``,
    its code already checked), the account works at once with its address
    unconfirmed (``User.admitted_unconfirmed``).

    Args:
        db: Database session
        email: User's email address
        password: User's plain text password
        name: Optional user name

    Returns:
        Created User object

    Raises:
        HTTPException: 400 if email already registered
    """
    # Check if user already exists
    existing_user = await get_user_by_email(db, email)
    if existing_user:
        signup_refusals.signup_refused(
            existing_user.id,
            code="email_taken",
            existing_unverified=not existing_user.is_email_verified,
        )
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
            code=EMAIL_TAKEN,
        )

    admitted = for_owner or not settings.sends_letters
    verification_token = None if admitted else secrets.token_urlsafe(32)

    # Create user. Stored trimmed but with the user's own capitalisation intact —
    # uniqueness is enforced case-insensitively by ix_users_email_lower_unique,
    # so there is nothing to gain from flattening what they typed.
    user = User(
        email=email.strip(),
        password_hash=await hash_password_async(password),
        name=name,
        is_email_verified=False,
        admitted_unconfirmed=admitted,
        email_verification_token=(
            None if verification_token is None else emailed_token_digest(verification_token)
        ),
        email_verification_expires=None if admitted else datetime.now(timezone.utc) + EMAIL_VERIFICATION_TTL,
        # Product analytics' user_registered waits for the verification click — carry the
        # funnel source until then so the event keeps its attribution.
        signup_source=source,
        registration_event_pending=True,
        attribution=first_touch.current(),
    )
    arm_signup_welcome(
        user,
        state="pending" if admitted else "awaiting_verification",
        next_path=verification_next,
        requires_connect=True,
        promo_code=promo_code,
    )

    db.add(user)
    if for_owner:
        owner.claim(db, user)
    db.commit()
    db.refresh(user)

    prefs = EmailNotificationPreferences(user_id=user.id)
    db.add(prefs)
    db.commit()

    # From this moment the account ladder owns this address, so the guest
    # ladder has to go quiet for it. Its own transaction, after the one above
    # committed: a contact hiccup must never be able to fail a registration or
    # roll back the preferences row.
    _link_guest_contact(db, user, prefs)

    # No _track_registration here — an unverified address is not a signup yet.
    # verify_email sends it once the user clicks the link.

    # A/B: attach this browser's prior exposures to the new account and credit
    # the `registered` goal. Doing it here — rather than only in product analytics — is
    # what lets every later goal (verified, subscribed, topped up) be recorded
    # from a user_id alone, including in payment webhooks that have no cookies.
    ab_conversions.register_signup(db, visitor_id=visitor_id, user_id=user.id)
    db.commit()

    if admitted:
        apply_signup_entitlements(db, user)
        return user

    # Local dev only: the dev allowlist would drop this verification letter, so
    # the account could never verify. Take the click path at once instead —
    # welcome credits, welcome wizard and registration event as a real click.
    # Allowlisted inboxes keep the real letter, so the flow stays testable.
    if settings.environment == "development" and not should_send_email(user.email):
        logger.info(
            "Dev signup %s auto-verified: its verification letter is not allowlisted",
            user.id,
        )
        return await verify_email(db, verification_token, proof=registering_browser_proof(user))

    # Send verification email (non-blocking). Preserve funnel continuation
    # without retrying a permanently bounced mailbox, and never mail the same
    # address more often than the per-address cooldown allows — registration
    # shares the verification budget with /auth/resend-verification, so the two
    # endpoints cannot be alternated to double the volume aimed at one inbox.
    # The account is created either way: a suppressed send is recoverable via
    # resend-verification once the cooldown lapses.
    if is_suppressed(db, email, transactional=True):
        signup_refusals.verification_email_skipped(user.id, "suppressed", path="register")
    elif not try_reserve_email_send(FLOW_VERIFICATION, email):
        signup_refusals.verification_email_skipped(user.id, "cooldown", path="register")
    else:
        await send_verification_email(
            email,
            verification_token,
            verification_next,
            user_id=user.id,
        )

    return user


async def authenticate_user(
    db: Session, email: str, password: str, ip: str = ""
) -> User:
    """
    Authenticate a user with email and password.

    Args:
        db: Database session
        email: User's email address
        password: User's plain text password
        ip: Caller's IP, for the per-account brute-force throttle. Optional so
            internal callers and tests need not supply one.

    Returns:
        Authenticated User object

    Raises:
        HTTPException: 401 if credentials are invalid

    Note:
        Runs bcrypt on **every** path, including the ones that are already
        doomed. Previously the function returned the 401 immediately when the
        row was missing or the account was Google-only, and only reached
        ``verify_password`` — ~250 ms at cost 12 — for an address that really
        had a password. That is a two-orders-of-magnitude timing difference and
        a free membership oracle needing no error-message difference at all.
        The dummy hash below burns the same time so every outcome
        costs the same.
    """
    await throttle_login_attempt(email, ip)

    user = await get_user_by_email(db, email)

    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password",
    )

    # One comparison, always, against a real bcrypt hash. `verify_password`
    # rejects a malformed hash before calling into bcrypt, so a placeholder
    # string would skip the work and leave the timing signal intact — hence a
    # genuine hash of a value nothing can supply.
    stored_hash = (user.password_hash if user else None) or _DUMMY_PASSWORD_HASH
    password_ok = await verify_password_async(password, stored_hash)

    if not user or not user.password_hash or not password_ok:
        record_login_failure(email)
        # No account, no event: a typo or a guesser, never a person we lost.
        signup_refusals.login_refused(
            user.id if user else None,
            "no_password" if user and not user.password_hash else "bad_credentials",
        )
        raise invalid

    if not user.is_admitted:
        signup_refusals.login_refused(user.id, "email_not_verified")
        raise CodedHTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email not verified",
            code=EMAIL_NOT_VERIFIED,
        )

    record_login_success(email, ip)

    user.last_login_at = datetime.now(timezone.utc)
    db.commit()

    return user


def _google_email_is_unverified(claim: object) -> bool:
    """True only when Google *explicitly* says the address is not verified.

    The claim is a bool on ID tokens but a string on some userinfo/tokeninfo
    responses. A missing claim (``None``) is not treated as unverified.
    """
    if claim is None:
        return False
    if isinstance(claim, str):
        return claim.strip().lower() in {"false", "0", ""}
    return not claim


def _google_answer_refused(endpoint: str, http_status: int) -> None:
    """Google answered a token check with an error. 4xx: the token itself is
    bad (expired, revoked, forged) — the person's refusal. 5xx: Google's outage,
    logged as an ERROR."""
    if http_status >= 500:
        logger.error(
            "Google %s answered HTTP %s during sign-in",
            endpoint,
            http_status,
            extra={"failure_kind": "google_tokeninfo_failed", "http_status": http_status},
        )
    else:
        signup_refusals.google_login_refused("invalid_token")


def refuse_unconfirmed_address(db: Session, user: User) -> None:
    """Google or X proved they hold this address; the account was never shown to be its holder's.

    An account that works unconfirmed (``User.admitted_unconfirmed``) is somebody's in full, and its address may
    be a slip of the pen: signing its holder in would hand them an owner's whole installation.

    Read again under the row lock, kept to the caller's commit: the account may be let in this very moment."""
    if not user.is_email_verified:
        db.refresh(user, with_for_update=True)
    if user.admitted_unconfirmed and not user.is_email_verified:
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account here already uses this address. Sign in to it with its password.",
            code=EMAIL_TAKEN,
        )


def drop_unproven_x_identity(user: User) -> Optional[str]:
    """Detach the X sign-in from a row whose address was never proven.

    An X sign-up with no address from X takes a typed one, which can be anyone's
    (complete-signup, PUT /api/auth/x/unverified-email). When the mailbox's
    owner proves the address first by another way (Google, a password reset,
    their own X), the X identity is the typist's, not theirs: without this,
    "Continue with X" keeps signing the typist into the owner's account.
    Returns the dropped X id for
    ``disconnect_unproven_x_connection`` after the caller's commit.
    """
    dropped = user.x_user_id
    user.x_user_id = None
    user.x_username = None
    return dropped


def drop_unproven_sign_ins(db: Session, user: User, *, reason: str) -> Optional[str]:
    """``drop_unproven_x_identity`` and end every session the row had."""
    dropped = drop_unproven_x_identity(user)
    revoke_user_tokens(db, user, reason=reason)
    return dropped


async def disconnect_unproven_x_connection(
    db: Session, user: User, x_user_id: Optional[str]
) -> None:
    """After the proof's commit: the typist's X channel leaves the owner's
    account (its grant revoked, the free slot freed). With neither the X id nor
    the connection left, the typist's next "Continue with X" asks for an
    address, and complete-signup refuses this one as taken. Best effort: the
    sign-in identity is already gone, so a failure here is logged, not raised.
    """
    if not x_user_id:
        return
    from app.models.social_connection import SocialConnection
    from app.services.connectors.lifecycle import disconnect_connection

    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user.id,
            SocialConnection.platform == "x",
            SocialConnection.platform_user_id == x_user_id,
        )
        .first()
    )
    if connection is None:
        return
    try:
        await disconnect_connection(db, user.id, connection.id, None)
    except Exception:
        db.rollback()
        logger.error(
            "Could not disconnect the unproven X connection of user %s",
            user.id,
            exc_info=True,
            extra={"failure_kind": "unproven_x_disconnect"},
        )


async def authenticate_google(
    db: Session,
    google_token: str,
    visitor_id: Optional[str] = None,
    next_path: Optional[str] = None,
    promo_code: Optional[str] = None,
    source: Optional[str] = None,
) -> tuple[User, bool]:
    """
    Authenticate or create a user with Google OAuth.

    Supports both ID tokens (JWT) and access tokens (ya29.*).

    Args:
        db: Database session
        google_token: Google OAuth ID token or access token

    Returns:
        User object (existing or newly created)

    Raises:
        HTTPException: 401 if token is invalid
    """
    # Server must know which OAuth client to trust; refuse to authenticate
    # otherwise rather than fall back to a behavior an attacker could exploit.
    if not GOOGLE_OAUTH_CLIENT_ID:
        logger.error(
            "Google sign-in refused: no OAuth client id configured",
            extra={"failure_kind": "google_oauth_not_configured"},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Google OAuth is not configured on the server",
        )

    # Check if this is an access token (starts with ya29.) or ID token (JWT)
    if google_token.startswith("ya29."):
        # Access token - validate audience via tokeninfo, then fetch user info.
        # The FE (useGoogleLogin implicit flow) sends access tokens, and
        # access tokens cannot be locally verified — we MUST ask Google whether
        # this token was minted for our client_id before trusting any identity
        # claim derived from it.
        try:
            async with httpx.AsyncClient() as client:
                tokeninfo_resp = await client.get(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"access_token": google_token},
                )
                if tokeninfo_resp.status_code != 200:
                    _google_answer_refused("tokeninfo", tokeninfo_resp.status_code)
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid Google access token",
                    )
                tokeninfo = tokeninfo_resp.json()

                token_aud = tokeninfo.get("aud") or tokeninfo.get("azp")
                if token_aud != GOOGLE_OAUTH_CLIENT_ID:
                    signup_refusals.google_login_refused("audience_mismatch")
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Google token audience mismatch",
                    )

                response = await client.get(
                    "https://www.googleapis.com/oauth2/v3/userinfo",
                    headers={"Authorization": f"Bearer {google_token}"},
                )
                if response.status_code != 200:
                    _google_answer_refused("userinfo", response.status_code)
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid Google access token",
                    )
                userinfo = response.json()

            google_id = userinfo.get("sub")
            email = userinfo.get("email")
            email_verified = userinfo.get("email_verified")
            name = userinfo.get("name")
            avatar_url = userinfo.get("picture")

        except httpx.RequestError as e:
            logger.error(
                "Google sign-in could not reach Google",
                exc_info=True,
                extra={"failure_kind": "google_tokeninfo_failed"},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Failed to verify Google token: {str(e)}",
            )
    else:
        # ID token (JWT) - verify locally
        try:
            # Off the loop: it fetches Google's certificates before it reads the token.
            idinfo = await run_off_loop(
                id_token.verify_oauth2_token,
                google_token,
                functools.partial(google_requests.Request(), timeout=10),
                GOOGLE_OAUTH_CLIENT_ID,
            )

            google_id = idinfo.get("sub")
            email = idinfo.get("email")
            email_verified = idinfo.get("email_verified")
            name = idinfo.get("name")
            avatar_url = idinfo.get("picture")

        except ValueError as e:
            signup_refusals.google_login_refused("invalid_token")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid Google token: {str(e)}",
            )
        except TransportError as e:
            logger.error(
                "Google sign-in could not reach Google",
                exc_info=True,
                extra={"failure_kind": "google_tokeninfo_failed"},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Failed to verify Google token: {str(e)}",
            )

    if not email:
        signup_refusals.google_login_refused("no_email")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email not provided by Google",
        )

    # No stable subject ⇒ no identity. Without this guard `google_id` is None and
    # the lookup below becomes `google_id IS NULL`, which matches the first
    # password-only account and mints a token for a complete stranger.
    if not google_id:
        signup_refusals.google_login_refused("no_subject")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token did not identify an account",
        )

    # Check if user exists by google_id
    user = db.query(User).filter(User.google_id == google_id).first()

    if user:
        # Update user info if needed
        if name and user.name != name:
            user.name = name
        # A photo they uploaded in Settings stays.
        if avatar_url and user.avatar_url != avatar_url and own_avatar_key(user) is None:
            user.avatar_url = avatar_url
        user.last_login_at = datetime.now(timezone.utc)
        db.commit()
        return user, False

    # From here on the address itself is the only thing tying this token to an
    # account (link an existing one, or create a new pre-verified one). Google
    # says whether it actually owns that address — if it explicitly says "no",
    # anyone who adds an unverified address to their own Google account could
    # take over the account that already owns it. `None` (claim absent) stays
    # permissive: real Google tokens always carry the claim.
    if _google_email_is_unverified(email_verified):
        signup_refusals.google_login_refused("google_email_unverified")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google has not verified this email address",
        )

    # Check if user exists by email
    user = await get_user_by_email(db, email)

    if user:
        refuse_unconfirmed_address(db, user)
        # Link Google account to existing user
        user.google_id = google_id
        dropped_x: Optional[str] = None
        # Captured BEFORE the auto-verify below, because the entitlement belongs
        # to the unverified -> verified TRANSITION, not to the login.
        was_unverified = not user.is_email_verified
        if user.is_email_verified:
            # Owner-proven row: it was already verified before Google showed up, so
            # everything on it was written by someone who controlled the mailbox.
            if not user.name and name:
                user.name = name
            if not user.avatar_url and avatar_url:
                user.avatar_url = avatar_url
        else:
            # Pre-hijacking: registration is open, so an attacker can /auth/register
            # the victim's address, never verify it, and sit on a row carrying a
            # password_hash and display name they chose. Linking Google here flips
            # is_email_verified to True, which is the only thing authenticate_user
            # was using to keep that password out — the attacker would then log in
            # as the victim. Treat everything on an unverified row as attacker
            # controlled: drop the password (authenticate_user 401s on a null hash,
            # and the real owner can set one via set_user_password) and replace the
            # profile fields with Google's values.
            user.password_hash = None
            user.name = name
            user.avatar_url = avatar_url
            # The same holds for an X sign-up that typed this address: its X
            # sign-in was never proven to belong to the mailbox's owner, and
            # every session opened on the row so far is the typist's.
            dropped_x = drop_unproven_sign_ins(db, user, reason="google_link_unverified")
        # Google proving the mailbox finishes a pending email registration just
        # as a verification click or "Continue with X" does: the flag is cleared
        # in this commit, so the event and the welcome letter go out once.
        report_registration = was_unverified and bool(user.registration_event_pending)
        if was_unverified:  # stamp the transition only, never a legacy verified row
            user.mark_email_verified()  # Auto-verify email for Google users
            user.email_verification_token = None
            user.email_verification_expires = None
            user.registration_event_pending = False
        promote_signup_welcome_after_verification(user)
        user.last_login_at = datetime.now(timezone.utc)
        db.commit()
        await disconnect_unproven_x_connection(db, user, dropped_x)
        if was_unverified:
            ab_conversions.safe_record(db, user_id=user.id, goal="email_verified")
            db.commit()
            # Google just proved the address this row was registered with, so
            # this is the first moment the row is entitled to anything.
            #
            # Only on the transition. Running this for an ALREADY-verified row
            # would apply one-time signup entitlements again to an existing
            # account the first time its owner signs in with Google.
            apply_signup_entitlements(db, user)
        if report_registration:
            _track_registration(user, method="google", source=user.signup_source)
            queue_welcome_letter(user)
        return user, False

    # Block registration with internal email domains
    from app.schemas.auth import BLOCKED_EMAIL_DOMAINS

    email_domain = email.lower().split("@")[-1]
    if email_domain in BLOCKED_EMAIL_DOMAINS:
        signup_refusals.google_login_refused("email_domain_blocked")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration with this email domain is not allowed",
        )

    # Block new-user creation when registration is disabled
    try:
        owner.refuse_closed_registration(db)
    except HTTPException:
        signup_refusals.google_login_refused("registration_closed")
        raise

    # Create new user
    user = User(
        email=email,
        google_id=google_id,
        name=name,
        avatar_url=avatar_url,
        is_email_verified=True,  # Auto-verify for Google users
        signup_source=source,
        attribution=first_touch.current(),
        # A Google sign-up signs the person in at once, so it is their first login:
        # left empty, the row read as never signed in until a second sign-in.
        last_login_at=datetime.now(timezone.utc),
    )
    user.mark_email_verified()  # same commit as the insert: stamps email_verified_at
    arm_signup_welcome(
        user,
        state="pending",
        next_path=next_path,
        requires_connect=True,
        promo_code=promo_code,
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    prefs = EmailNotificationPreferences(user_id=user.id)
    db.add(prefs)
    db.commit()

    # From this moment the account ladder owns this address, so the guest
    # ladder has to go quiet for it. Its own transaction, after the one above
    # committed: a contact hiccup must never be able to fail a registration or
    # roll back the preferences row.
    _link_guest_contact(db, user, prefs)

    _track_registration(user, method="google", source=source)

    ab_conversions.register_signup(db, visitor_id=visitor_id, user_id=user.id)
    db.commit()

    apply_signup_entitlements(db, user)

    queue_welcome_letter(user)

    return user, True



def _link_guest_contact(db: Session, user: User, prefs: EmailNotificationPreferences) -> None:
    """Best-effort guest-ladder handoff. Never raises into a signup."""
    try:
        link_guest_contact_to_user(db, user=user, prefs=prefs)
        db.commit()
    except Exception:
        logger.warning("guest_contact_link_failed", exc_info=True)
        db.rollback()

#: The cookie the register route leaves in the registering browser, and how long: a letter's link lives a day,
#: and one asked for again a day more.
REGISTERING_BROWSER_COOKIE = "postory_registering"
REGISTERING_BROWSER_SECONDS = 7 * 24 * 3600


def registering_browser_proof(user: User) -> str:
    """What the browser that registered an account keeps (the register route's cookie): it says the letter's
    link was opened where the account's password was chosen. Bound to that password, so another password on
    the row ends it."""
    said = f"registering-browser:{user.id}:{user.password_hash or ''}".encode()
    return hmac.new(settings.jwt_secret_key.encode(), said, hashlib.sha256).hexdigest()


def _opened_by_its_registrant(user: User, viewer: Optional[User], proof: Optional[str]) -> bool:
    if viewer is not None and viewer.id == user.id:
        return True
    return bool(proof and user.password_hash) and hmac.compare_digest(proof, registering_browser_proof(user))


async def verify_email(
    db: Session, token: str, viewer: Optional[User] = None, *, proof: Optional[str] = None,
) -> User:
    """
    Verify a user's email with the verification token.

    The address of an account that already works unconfirmed (:func:`send_confirmation`) is confirmed only
    where ``viewer``, the browser's own session, is that account: the address may be a slip of the pen, and
    whoever holds its mailbox must not be signed in to the account by the link.

    Anyone can register an address that is not theirs, and its owner may then open the letter. The link
    proves the mailbox, never who chose the sign-in on the row: opened anywhere but the registering browser
    (``proof``, or ``viewer``), the password set at registration and every session leave the account, as
    they do when Google or a password reset proves such a row (:func:`drop_unproven_sign_ins`), and the
    person who opened it is signed in and asked for a new password (the route's ``needs_password``). A row whose only
    sign-in is an X account someone typed this address for is confirmed only where that X is signed in.

    Args:
        db: Database session
        token: Email verification token
        viewer: Whose session opened the link, if any
        proof: The registering browser's cookie (:func:`registering_browser_proof`), if it came

    Returns:
        Updated User object

    Raises:
        HTTPException: 404 if the token is invalid or past its 24 h window
    """
    # Locked until the commit below, so an address change (services/
    # unverified_email) cannot move the row between this read and the proof:
    # whichever comes second finds the old token gone or the account verified.
    user = (
        db.query(User)
        .filter(User.email_verification_token == emailed_token_digest(token))
        .with_for_update()
        .first()
    )

    if not user:
        signup_refusals.email_verify_failed("unknown")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired verification token",
        )

    # Mirroring reset_password exactly — including the leading
    # truthiness test. A NULL deadline means "no expiry recorded" and is
    # honoured: links already in flight when the column was added have no
    # deadline to compare against, and neither do tokens minted by the admin
    # panel, which does not set one. Refusing those
    # would strand real users mid-verification for no security gain.
    #
    # The token is deliberately NOT cleared on expiry. Leaving it lets the user
    # keep the same account row and simply request a fresh link, which rotates
    # both halves — the same shape the reset path uses.
    if (
        user.email_verification_expires
        and user.email_verification_expires < datetime.now(timezone.utc)
    ):
        db.commit()  # nothing to write: releases the row lock now
        signup_refusals.email_verify_failed("expired", user.id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired verification token",
        )

    if user.admitted_unconfirmed and not user.is_email_verified and (viewer is None or viewer.id != user.id):
        db.commit()  # nothing to write: releases the row lock now; the link stays good where they are signed in
        signup_refusals.email_verify_failed("not_signed_in", user.id)
        raise CodedHTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Open this link in the browser where you are signed in to this account.",
            code=SIGN_IN_TO_CONFIRM,
        )

    dropped_x: Optional[str] = None
    dropped_password = False
    if not user.is_email_verified and not _opened_by_its_registrant(user, viewer, proof):
        if user.x_user_id and not user.password_hash:
            db.commit()  # nothing to write: releases the row lock now; the link stays good where that X is signed in
            signup_refusals.email_verify_failed("not_signed_in", user.id)
            raise CodedHTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Open this link in the browser where you are signed in to this account.",
                code=SIGN_IN_TO_CONFIRM,
            )
        dropped_password = user.password_hash is not None
        user.password_hash = None
        dropped_x = drop_unproven_sign_ins(db, user, reason="email_verified_elsewhere")

    user.mark_email_verified()
    user.email_verification_token = None
    user.email_verification_expires = None
    # Email-verify auto-logs the user in, so count it as a login — otherwise a
    # freshly-verified user with no prior login is excluded from the
    # active-user-gated profile refresh sweep.
    user.last_login_at = datetime.now(timezone.utc)

    registered_by = _take_registration(user)
    promote_signup_welcome_after_verification(user)

    db.commit()
    await disconnect_unproven_x_connection(db, user, dropped_x)
    db.refresh(user)
    if dropped_password:
        signup_refusals.signup_password_dropped(user.id)
    _settle_proven_mailbox(db, user, registered_by)

    return user


def _take_registration(user: User) -> Optional[str]:
    """How a registration not yet reported was made ("x" | "email"), else None.

    Called before the proof's commit and before the welcome is promoted. This is
    the moment an email signup becomes real: clearing the flag inside the same
    commit makes the event one-per-user even if a link is somehow replayed; rows
    created before this behaviour existed have it false and were already counted
    at registration, so they are not re-sent.
    """
    if not user.registration_event_pending:
        return None
    user.registration_event_pending = False
    checklist = user.onboarding_checklist or {}
    is_x_signup = bool(user.x_user_id) or checklist.get("x_welcome") == "awaiting_verification"
    return "x" if is_x_signup else "email"


def _settle_proven_mailbox(db: Session, user: User, registered_by: Optional[str]) -> None:
    """What a mailbox proven by our own letter (verification or reset) entitles
    the row to, after the commit."""
    # Grant the welcome credits and apply any promo code the registration link
    # carried.
    apply_signup_entitlements(db, user)

    # Repair pass for the guest handoff. The contact row may not have existed
    # at registration — someone who signs up, then buys a one-off report, then
    # clicks the verification link. Idempotent: a no-op when already linked.
    _link_guest_contact(db, user, ensure_preferences(db, user.id))

    if registered_by:
        _track_registration(user, method=registered_by, source=user.signup_source)


async def request_password_reset(db: Session, email: str) -> None:
    """
    Request a password reset for a user.

    Args:
        db: Database session
        email: User's email address

    Note:
        This function does not raise an error if the user doesn't exist
        to prevent email enumeration attacks.
    """
    if not settings.sends_letters:
        raise CodedHTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This server sends no letters. Its owner can set a new password on it: "
            "python -m app.accounts reset-password <email>",
            code=MAIL_NOT_SET_UP,
        )

    user = await get_user_by_email(db, email)

    if not user or (user.admitted_unconfirmed and not user.is_email_verified):
        # Don't reveal if user exists. An address nobody confirmed opens nothing
        # either: its account is reset on the server (app/accounts.py).
        return

    # Per-address cooldown. Placed AFTER the existence guard on purpose: keying a
    # cooldown on addresses that have no account would turn Redis into a probe
    # surface and buy nothing, since a non-existent address is never mailed. The
    # route's response is identical whether or not this reserves, so the uniform
    # anti-enumeration answer is preserved.
    #
    # Placed BEFORE the token rotation, also on purpose: rotating first and then
    # discovering the send is suppressed would invalidate the reset link the user
    # already has in their inbox — a self-inflicted lockout, and a DoS primitive
    # an attacker could fire on demand.
    if not try_reserve_email_send(FLOW_PASSWORD_RESET, email):
        return

    if not user.is_email_verified:  # it may have been let in unconfirmed since the lookup
        db.refresh(user, with_for_update=True)
        if user.is_admitted and not user.is_email_verified:
            db.rollback()
            return

    # Generate reset token
    reset_token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=1)

    user.password_reset_token = emailed_token_digest(reset_token)
    user.password_reset_expires = expires
    db.commit()

    # Send reset email
    if not is_suppressed(db, email, transactional=True):
        await send_password_reset_email(email, reset_token, user_id=user.id)


async def reset_password(db: Session, token: str, new_password: str) -> User:
    """
    Reset a user's password with the reset token.

    Args:
        db: Database session
        token: Password reset token
        new_password: New plain text password

    Returns:
        Updated User object

    Raises:
        HTTPException: 404 if token is invalid or expired
    """
    token_digest = emailed_token_digest(token)
    user = db.query(User).filter(User.password_reset_token == token_digest).first()

    if not user:
        signup_refusals.password_reset_failed("unknown")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired reset token",
        )

    # Check if token is expired
    if user.password_reset_expires and user.password_reset_expires < datetime.now(timezone.utc):
        signup_refusals.password_reset_failed("expired", user.id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired reset token",
        )

    password_hash = await hash_password_async(new_password)

    # Locked until the commit, as in verify_email: an address change (services/
    # unverified_email) rotates this token away, and a link mailed to the old
    # inbox must not prove the new address. Nothing awaits under this lock.
    db.refresh(user, with_for_update=True)
    if user.password_reset_token != token_digest:
        db.commit()  # nothing to write: releases the row lock now
        signup_refusals.password_reset_failed("rotated", user.id)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired reset token",
        )

    # The reset link reached this mailbox, so it proves a never-verified row as
    # the verification link would: without this the new password answers "Email
    # not verified". An X sign-in someone attached to the row by typing this
    # address is not this person's (revoke_user_tokens below ends their sessions).
    was_unverified = not user.is_email_verified
    registered_by: Optional[str] = None
    dropped_x: Optional[str] = None
    if was_unverified:
        registered_by = _take_registration(user)
        dropped_x = drop_unproven_x_identity(user)
        user.mark_email_verified()
        user.email_verification_token = None
        user.email_verification_expires = None
        promote_signup_welcome_after_verification(user)

    # Update password
    user.password_hash = password_hash
    user.password_reset_token = None
    user.password_reset_expires = None

    # A reset is the "I lost control of this account" path, so every session
    # opened with the old credential dies with it — including the attacker's, if
    # that is why the user is here. Same transaction as the password write: the
    # two must never diverge.
    revoke_user_tokens(db, user, reason="password_reset")

    db.commit()
    await disconnect_unproven_x_connection(db, user, dropped_x)
    db.refresh(user)
    signup_refusals.password_reset_completed(user.id)

    if was_unverified:
        _settle_proven_mailbox(db, user, registered_by)
        ab_conversions.safe_record(db, user_id=user.id, goal="email_verified")
        db.commit()
        if registered_by:
            queue_welcome_letter(user)

    await send_security_notice(
        user.email,
        user.name or "",
        PASSWORD_CHANGED,
        user_id=user.id,
    )

    return user


async def resend_verification_email(db: Session, email: str) -> None:
    """
    Resend verification email to user.

    Args:
        db: Database session
        email: User's email address

    Note:
        This function does not raise an error if the user doesn't exist
        or is already verified, to prevent email enumeration attacks.
    """
    user = await get_user_by_email(db, email)

    # Don't reveal whether user exists or is already verified
    if not user or user.is_admitted:
        return

    # Per-address cooldown — after the guards above so nothing is keyed on an
    # address that would never be mailed anyway, and before the rotation below so
    # a suppressed attempt leaves the verification link already in the user's
    # inbox working. Shares its budget with registration (same message, same
    # mailbox). Response is unchanged either way.
    if not try_reserve_email_send(FLOW_VERIFICATION, email):
        signup_refusals.verification_email_skipped(user.id, "cooldown", path="resend")
        return

    # Re-read under the row lock: the account may have moved to another address
    # since the lookup, and its new link must never go to the old inbox.
    db.refresh(user, with_for_update=True)
    if user.is_admitted or user.email.lower() != email.strip().lower():
        db.rollback()
        return

    # Generate new verification token. The deadline is rotated with it, which is
    # what makes the 24 h window in verify_email self-service rather than a dead
    # end: a user whose link went stale asks for another one.
    verification_token = secrets.token_urlsafe(32)
    user.email_verification_token = emailed_token_digest(verification_token)
    user.email_verification_expires = datetime.now(timezone.utc) + EMAIL_VERIFICATION_TTL
    db.commit()

    # Send verification email. The route refuses a suppressed address first, so
    # this only meets one suppressed between that check and here.
    if is_suppressed(db, email, transactional=True):
        signup_refusals.verification_email_skipped(user.id, "suppressed", path="resend")
    else:
        await send_verification_email(email, verification_token, user_id=user.id)


def email_confirmable(user: User) -> bool:
    """Whether the account works with its address unconfirmed and this server can mail it a link to confirm it."""
    return bool(user.admitted_unconfirmed) and not user.is_email_verified and settings.sends_letters


async def send_confirmation(db: Session, user: User) -> None:
    """Mail a link that confirms the address of ``user``, an account that works unconfirmed (an own server's
    owner, or anyone who signed up while the server sent no letters). Only a confirmed address gets letters.

    The link is the verification letter's; :func:`verify_email` takes it only in a browser signed in to this
    account. A second ask inside the per-address cooldown sends nothing: the link already sent still works."""
    if not settings.sends_letters:
        raise CodedHTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This server sends no letters, so it cannot confirm an address.",
            code=MAIL_NOT_SET_UP,
        )
    db.refresh(user, with_for_update=True)
    if not email_confirmable(user):
        db.rollback()
        raise CodedHTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This address needs no confirmation.",
            code=NOTHING_TO_CONFIRM,
        )
    if is_suppressed(db, user.email, transactional=True):
        db.rollback()
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mail to that address bounces. Check the spelling.",
            code=EMAIL_BOUNCES,
        )
    if not try_reserve_email_send(FLOW_VERIFICATION, user.email):
        db.rollback()
        return
    token = secrets.token_urlsafe(32)
    user.email_verification_token = emailed_token_digest(token)
    user.email_verification_expires = datetime.now(timezone.utc) + EMAIL_VERIFICATION_TTL
    db.commit()
    if not await send_verification_email(user.email, token, user_id=user.id):
        release_email_send(FLOW_VERIFICATION, user.email)
        raise CodedHTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="This server's mail did not send the letter. Check its mail settings and try again.",
            code=MAIL_NOT_SENT,
        )


async def update_user_profile(db: Session, user: User, name: Optional[str], locale: Optional[str] = None) -> User:
    """Update user profile fields; None leaves one as it is."""
    if name is not None:
        user.name = name
    if locale is not None:
        user.locale = locale
    db.commit()
    db.refresh(user)
    return user


async def change_user_password(
    db: Session, user: User, current_password: str, new_password: str
) -> str:
    """Change password for a user who already has one.

    Every other session is revoked — changing a password is how a user evicts
    someone who has their old one, and leaving those tokens alive made the whole
    action decorative. The *calling* session is kept alive by minting a fresh
    token, which the route hands back; without that, changing your password in
    settings would log you out of the tab you did it in.

    Returns the replacement access token for the caller.
    """
    if not user.password_hash or not await verify_password_async(
        current_password, user.password_hash
    ):
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
            code=CURRENT_PASSWORD_INCORRECT,
        )
    user.password_hash = await hash_password_async(new_password)
    revoke_user_tokens(db, user, reason="password_change")
    db.commit()
    db.refresh(user)

    await send_security_notice(
        user.email,
        user.name or "",
        PASSWORD_CHANGED,
        user_id=user.id,
    )

    return create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )


async def set_user_password(db: Session, user: User, new_password: str) -> None:
    """Set password for a social-only user who has no password yet.

    Deliberately does NOT revoke sessions. There is no old password for anyone
    to be holding — this is the first one — so a bump would sign the user out of
    their own devices to protect against nothing. It is also the documented way
    back in for an account whose password H02 nulled out, and logging that user
    out mid-recovery is the opposite of helpful.
    """
    if user.password_hash is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password already set. Use change password instead.",
        )
    user.password_hash = await hash_password_async(new_password)
    db.commit()
    signup_refusals.password_set(user.id)


async def revoke_all_sessions(db: Session, user: User) -> None:
    """Log the user out everywhere, the calling session included.

    The blunt lever behind ``POST /auth/logout-all``: it is what a user reaches
    for after "was that login alert me?", so it must not leave the session that
    triggered it — potentially the attacker's — running.
    """
    revoke_user_tokens(db, user, reason="logout_all")
    db.commit()


async def delete_user_account(db: Session, user: User) -> None:
    """Delete user account and all associated data.

    Ordering is deliberate so a failure can never leave a half-deleted account:
    the only irreversible steps before the DB delete are fail-closed billing
    cleanup (the hosted edition's): expire an open checkout and cancel any live
    subscription.
    All DB rows + R2 blobs are purged and committed next; ADK sessions are wiped
    only after that commit succeeds.
    """
    if user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin accounts cannot be deleted.",
        )

    user_id = user.id

    # Capture identity before any destructive step. Subscription state is read
    # after the Checkout race is reconciled below.
    user_email = user.email
    user_name = user.name or ""
    try:
        await run_off_loop(account_closing.close, db, user)
    except account_closing.AccountNotClosable as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    # Reconciliation above may have discovered a just-completed Checkout and
    # updated the plan. Keep the final name in the legacy task argument so old
    # queued jobs and task callers remain compatible.
    plan_name = get_plan(user.plan).name

    # Purge every DB row + R2 blob the user owns (commits). Must succeed before we
    # touch the ADK session store, so a DB failure leaves the chat history intact.
    # Off the loop: it waits on locks and calls product analytics and R2.
    await run_off_loop(purge_user_data, db, user)

    # Delete ADK sessions (events + sessions + user_states) only after the account
    # row is gone. Guarded: the account is already committed away, so a failure here
    # must schedule a retry rather than 500 an erasure the user can never re-trigger.
    await purge_adk_sessions(user_id)

    # Fail-open: a broker hiccup must not undo a completed deletion.
    try:
        account_closing.closed(user_email, user_name, plan_name)
    except Exception:
        logger.error(
            "Failed to enqueue account-deletion confirmation email",
            exc_info=True,
            extra={"failure_kind": "account_deleted_email_enqueue"},
        )
