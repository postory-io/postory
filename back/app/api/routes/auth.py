"""Authentication API routes."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, get_current_user, get_session_user
from app.config import settings
from app.database import get_db
from app.models.email_suppression import is_suppressed
from app.models.user import User
from app.schemas.auth import (
    BrowserHandoffCreateRequest,
    BrowserHandoffCreateResponse,
    BrowserHandoffExchangeRequest,
    BrowserHandoffExchangeResponse,
    ChangePasswordRequest,
    ChangePasswordResponse,
    ForgotPasswordRequest,
    GoogleAuthRequest,
    MessageResponse,
    RegistrationStatusResponse,
    ResetPasswordRequest,
    SetPasswordRequest,
    TokenResponse,
    UpdateProfileRequest,
    UserCreate,
    UserResponse,
)
from app.services import owner
from app.services.ab import conversions as ab_conversions
from app.services.analytics import capture as analytics_capture
from app.services.auth import (
    REGISTERING_BROWSER_COOKIE,
    REGISTERING_BROWSER_SECONDS,
    registering_browser_proof,
    authenticate_google,
    authenticate_user,
    change_user_password,
    delete_user_account,
    email_confirmable,
    register_user,
    request_password_reset,
    resend_verification_email,
    reset_password,
    revoke_all_sessions,
    send_confirmation,
    set_user_password,
    update_user_profile,
    verify_email,
)
from app.services.coded_http_error import EMAIL_BOUNCES, CodedHTTPException
from app.services.unverified_email import can_change_unverified_email
from app.services.browser_handoff import (
    BROWSER_HANDOFF_TTL_SECONDS,
    consume_browser_handoff,
    issue_browser_handoff,
)
from app.services.signup_welcome import (
    carry_sign_in_next,
    requires_signup_welcome,
)
from app.middleware.rate_limit import get_real_ip, ip_rate_key, limiter
from app.utils.security import create_access_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])


# Type aliases for dependency injection
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
ActiveUser = Annotated[User, Depends(get_current_active_user)]


def _browser_handoff_user_key(request: Request) -> str:
    user_id = getattr(request.state, "user_id", None)
    return f"user:{user_id}" if user_id else ip_rate_key(request)


@router.get(
    "/registration-status",
    response_model=RegistrationStatusResponse,
    summary="Check if registration is enabled",
)
def registration_status(db: DbSession) -> RegistrationStatusResponse:
    """Check whether new user registration is currently enabled."""
    awaited = owner.is_awaited(db)
    return RegistrationStatusResponse(
        registration_enabled=awaited or settings.registration_enabled, owner_code_required=awaited
    )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
@limiter.limit("5/minute")
async def register(
    request: Request,
    response: Response,
    data: UserCreate,
    db: DbSession,
) -> User:
    """
    Register a new user with email and password.

    A verification email will be sent to the provided email address.
    """
    for_owner = owner.is_awaited(db)
    if for_owner:
        owner.check_code(data.owner_code)
    elif not settings.registration_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is currently closed",
        )
    # Derive name from email local part if not provided
    name = data.name
    if not name:
        local_part = data.email.split("@")[0]
        name = local_part.replace(".", " ").replace("_", " ").replace("-", " ").title()

    user = await register_user(
        db=db,
        email=data.email,
        password=data.password,
        name=name,
        source=data.source,
        verification_next=data.next,
        visitor_id=data.visitor_id,
        promo_code=data.promo_code,
        for_owner=for_owner,
    )
    # After the commit, own try/except: the account exists
    # whatever product analytics does. `user_registered` waits for the email click; this
    # is the submit, so a signup that never verifies is still counted.
    try:
        analytics_capture(
            distinct_id=user.id,
            event="signup_submitted",
            properties={
                "method": "email",
                "signup_source": data.source,
                "source": "server",
            },
        )
    except Exception:
        logger.warning("signup_submitted capture failed", exc_info=True)
    if not user.is_email_verified and not user.admitted_unconfirmed:
        # This browser chose the password: its opening of the letter's link keeps it (``verify_email``).
        response.set_cookie(
            key=REGISTERING_BROWSER_COOKIE,
            value=registering_browser_proof(user),
            max_age=REGISTERING_BROWSER_SECONDS,
            httponly=True,
            secure=settings.frontend_url.lower().startswith("https://"),
            samesite="lax",
            path="/api/auth",
        )
    return user


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Login with email and password",
)
@limiter.limit("10/minute")
async def login(
    request: Request,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DbSession,
    next: Annotated[str | None, Form()] = None,
) -> TokenResponse:
    """
    Authenticate user with email and password.

    Uses OAuth2 password flow - username field contains email.
    Returns JWT access token. ``next`` (the login page's ``?next``) becomes the
    welcome's exit when the account's welcome is still pending.
    """
    user = await authenticate_user(
        db=db,
        email=form_data.username,  # OAuth2 spec uses username field
        password=form_data.password,
        # Feeds the per-account throttle, which exempts an IP that has signed
        # into this account before so the owner is never slowed by someone else
        # guessing at their address.
        ip=get_real_ip(request),
    )
    carry_sign_in_next(db, user, next)
    access_token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )
    return TokenResponse(
        access_token=access_token,
        requires_welcome=requires_signup_welcome(user),
    )


@router.post(
    "/google",
    response_model=TokenResponse,
    summary="Authenticate with Google OAuth",
)
@limiter.limit("10/minute")
async def google_auth(
    request: Request,
    data: GoogleAuthRequest,
    db: DbSession,
) -> TokenResponse:
    """
    Authenticate or register user with Google OAuth.

    If the user doesn't exist, a new account will be created.
    Email is automatically verified for Google users.
    """
    user, is_new_user = await authenticate_google(
        db=db,
        google_token=data.token,
        visitor_id=data.visitor_id,
        next_path=data.next,
        promo_code=data.promo_code,
        source=data.source,
    )
    if not is_new_user:
        carry_sign_in_next(db, user, data.next)
    access_token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )
    return TokenResponse(
        access_token=access_token,
        is_new_user=is_new_user,
        requires_welcome=requires_signup_welcome(user),
    )


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    summary="Request password reset",
)
@limiter.limit("3/minute")
async def forgot_password(
    request: Request,
    data: ForgotPasswordRequest,
    db: DbSession,
) -> MessageResponse:
    """
    Request a password reset email.

    If the email exists, a reset link will be sent.
    For security, this endpoint always returns success.
    """
    await request_password_reset(db=db, email=data.email)
    return MessageResponse(
        message="If an account with that email exists, a password reset link has been sent."
    )


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    summary="Reset password with token",
)
@limiter.limit("5/minute")
async def reset_password_route(
    request: Request,
    data: ResetPasswordRequest,
    db: DbSession,
) -> MessageResponse:
    """
    Reset user password using the reset token.

    Token must be valid and not expired (1 hour expiry).
    """
    await reset_password(
        db=db,
        token=data.token,
        new_password=data.password,
    )
    return MessageResponse(message="Password has been reset successfully.")


@router.get(
    "/verify-email/{token}",
    response_model=TokenResponse,
    summary="Verify email address",
)
async def verify_email_route(
    token: str,
    request: Request,
    response: Response,
    db: DbSession,
    viewer: Annotated[User | None, Depends(get_session_user)],
) -> TokenResponse:
    """
    Verify user email address with the verification token.

    Token is sent via email during registration.
    Returns an access token so the user is automatically logged in.
    An account that already works unconfirmed is confirmed only by its own
    session (``verify_email``'s ``viewer``).
    """
    user = await verify_email(
        db=db, token=token, viewer=viewer, proof=request.cookies.get(REGISTERING_BROWSER_COOKIE),
    )
    response.delete_cookie(REGISTERING_BROWSER_COOKIE, path="/api/auth")

    # A/B: no Request object here and none needed — the visitor was stitched to
    # this user at registration, so the goal is creditable from the user id.
    ab_conversions.safe_record(db, user_id=user.id, goal="email_verified")
    db.commit()

    from app.services.lifecycle_emails.welcome import queue_welcome_letter

    queue_welcome_letter(user)

    # Return access token for auto-login
    access_token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )
    return TokenResponse(
        access_token=access_token,
        requires_welcome=requires_signup_welcome(user),
        needs_password=not (user.password_hash or user.google_id or user.x_user_id),
    )


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    summary="Resend verification email",
)
@limiter.limit("3/minute")
async def resend_verification(
    request: Request,
    data: ForgotPasswordRequest,  # Reuse schema - just needs email
    db: DbSession,
) -> MessageResponse:
    """
    Resend email verification link.

    Use this if the original verification email was not received.
    """
    # A hard-bounced mailbox is never mailed again: say so instead of "sent",
    # so a mistyped address gets corrected.
    if is_suppressed(db, data.email, transactional=True):
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mail to that address bounces. Check the spelling.",
            code=EMAIL_BOUNCES,
        )
    await resend_verification_email(db=db, email=data.email)
    return MessageResponse(message="Verification email has been sent.")


@router.post(
    "/confirm-email",
    response_model=MessageResponse,
    summary="Mail a link that confirms the signed-in account's address",
)
@limiter.limit("3/minute")
async def confirm_email(
    request: Request,
    current_user: ActiveUser,
    db: DbSession,
) -> MessageResponse:
    """
    For an account that works with its address unconfirmed (``email_confirmable``
    on ``/me``): mails it the verification link, which confirms the address
    when opened where this account is signed in. Only a confirmed address gets
    letters.
    """
    await send_confirmation(db, current_user)
    return MessageResponse(message="A confirmation link has been sent.")


@router.post(
    "/browser-handoff",
    response_model=BrowserHandoffCreateResponse,
    summary="Create a secure system-browser handoff",
)
@limiter.limit("10/minute", key_func=_browser_handoff_user_key)
def create_browser_handoff(
    request: Request,
    data: BrowserHandoffCreateRequest,
    current_user: ActiveUser,
) -> BrowserHandoffCreateResponse:
    ticket, destination = issue_browser_handoff(
        current_user,
        surface=data.surface,
        platform=data.platform,
    )
    return BrowserHandoffCreateResponse(
        handoff_token=ticket,
        expires_in=BROWSER_HANDOFF_TTL_SECONDS,
        destination=destination,
    )


@router.post(
    "/browser-handoff/exchange",
    response_model=BrowserHandoffExchangeResponse,
    summary="Exchange a one-time system-browser handoff",
)
@limiter.limit("10/minute")
def exchange_browser_handoff(
    request: Request,
    data: BrowserHandoffExchangeRequest,
    db: DbSession,
    session_user: Annotated[User | None, Depends(get_session_user)],
) -> BrowserHandoffExchangeResponse:
    access_token, destination = consume_browser_handoff(
        db,
        data.ticket,
        session_user=session_user,
        confirm_switch=data.confirm_switch,
    )
    return BrowserHandoffExchangeResponse(
        access_token=access_token,
        destination=destination,
    )


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current user",
)
def get_me(
    request: Request,
    current_user: CurrentUser,
    db: DbSession,
    tz: str | None = None,
) -> UserResponse:
    """
    Get the currently authenticated user's profile.

    Requires valid JWT token in Authorization header.

    ``tz`` is the browser's IANA timezone, sent opportunistically by the FE so
    email send windows and background-task clocks work for users who open
    nothing else that sends it. Invalid values
    are ignored — profile reads must never fail over a timezone string.
    """
    from app.services.calendar_scope import remember_user_tz
    from app.models.social_connection import SocialConnection
    from app.services.calendar_timezone import resolve_tz

    # A token marked `qa` is an automated test browser's (the FE cannot tell),
    # and its zone is not the user's — skip it.
    if tz and not getattr(request.state, "qa_token", False):
        try:
            resolve_tz(tz)
        except ValueError:
            pass
        else:
            remember_user_tz(db, current_user, tz)

    has_connectors = (
        db.query(SocialConnection.id)
        .filter(SocialConnection.user_id == current_user.id)
        .first()
        is not None
    )
    response = UserResponse.model_validate(current_user)
    response.has_connectors = has_connectors
    response.email_confirmable = email_confirmable(current_user)
    if not current_user.is_admitted:
        response.can_change_email = can_change_unverified_email(current_user)
        response.email_bounced = is_suppressed(
            db, current_user.email, transactional=True
        )
    return response


@router.put(
    "/profile",
    response_model=UserResponse,
    summary="Update user profile",
)
async def update_profile(
    data: UpdateProfileRequest,
    current_user: ActiveUser,
    db: DbSession,
) -> User:
    """Update the current user's profile (name, interface language)."""
    return await update_user_profile(db=db, user=current_user, name=data.name, locale=data.locale)


@router.put(
    "/change-password",
    response_model=ChangePasswordResponse,
    summary="Change password",
)
async def change_password(
    data: ChangePasswordRequest,
    current_user: ActiveUser,
    db: DbSession,
) -> ChangePasswordResponse:
    """Change password for a user who already has one set.

    Signs every *other* session out. The replacement token in the response keeps
    the calling client logged in — it must store it, or its next request 401s.
    """
    access_token = await change_user_password(
        db=db,
        user=current_user,
        current_password=data.current_password,
        new_password=data.new_password,
    )
    return ChangePasswordResponse(
        message="Password changed successfully.",
        access_token=access_token,
    )


@router.post(
    "/logout-all",
    response_model=MessageResponse,
    summary="Log out of every device",
)
async def logout_all(
    current_user: ActiveUser,
    db: DbSession,
) -> MessageResponse:
    """Revoke every access token issued to the caller, this one included.

    Ends the calling session too, on purpose — this is what someone reaches for
    when they think a session is not theirs, and leaving the one that made the
    request alive would be exactly the wrong outcome if it were the attacker's.
    The client must discard its token and send the user back to login.
    """
    await revoke_all_sessions(db=db, user=current_user)
    return MessageResponse(message="Signed out of all devices.")


@router.put(
    "/set-password",
    response_model=MessageResponse,
    summary="Set password for social user",
)
async def set_password(
    data: SetPasswordRequest,
    current_user: ActiveUser,
    db: DbSession,
) -> MessageResponse:
    """Set password for a social-only user who doesn't have one yet."""
    await set_user_password(db=db, user=current_user, new_password=data.new_password)
    return MessageResponse(message="Password set successfully.")


@router.delete(
    "/account",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete account",
)
async def delete_account(
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Permanently delete the current user's account and all associated data."""
    await delete_user_account(db=db, user=current_user)


# Welcome + onboarding journey routes live in their own module (auth.py was
# past the 500-line cap); included last so they keep the `/auth` prefix and tag.
from app.api.routes.auth_onboarding import router as _onboarding_router  # noqa: E402

router.include_router(_onboarding_router)
