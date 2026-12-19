"""Sign in / sign up with X.

Separate from ``auth.py`` (already at the 500-line ceiling) and mounted under
``/auth/x``.

**These endpoints are deliberately unauthenticated and never look at the
caller's session.** OAuth state is single-use in Redis and additionally bound to
the initiating browser with an HttpOnly cookie. A callback can only mint a new
session for the X account that consented; it cannot be forwarded into another
browser or attached to an existing session.
"""

import hashlib
import hmac
import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import settings
from app.database import get_db
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.schemas.auth import (
    ChangeUnverifiedEmailRequest,
    MessageResponse,
    XAuthUrlResponse,
    XCompleteSignupRequest,
    XLoginCallbackRequest,
    XLoginResponse,
    normalize_auth_next_path,
    normalize_promo_code_value,
)
from app.services import oauth_attempts, signup_refusals
from app.services.oauth_state import OAUTH_STATE_TTL_SECONDS
from app.services.signup_welcome import carry_sign_in_next, requires_signup_welcome
from app.services.unverified_email import change_unverified_email
from app.services.x_connector_auth import normalize_scope_variant
from app.services.x_login import (
    _X_LOGIN_PKCE_PREFIX,
    attach_x_connection,
    complete_x_signup,
    exchange_x_login_code,
    get_x_login_auth_url,
    mark_x_welcome_done,
    resolve_x_login,
)
from app.utils.security import create_access_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/x", tags=["Authentication"])

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

_STATE_COOKIE_PREFIX = "postory_x_login_"


def _state_cookie_name(state: str) -> str:
    """Stable cookie name without putting the full OAuth state in headers."""
    digest = hashlib.sha256(state.encode()).hexdigest()[:32]
    return f"{_STATE_COOKIE_PREFIX}{digest}"


def _set_state_cookie(response: Response, state: str) -> None:
    response.set_cookie(
        key=_state_cookie_name(state),
        value=state,
        max_age=OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=settings.frontend_url.lower().startswith("https://"),
        samesite="lax",
        path="/api/auth/x",
    )


def _require_browser_state(request: Request, state: str) -> str:
    cookie_name = _state_cookie_name(state)
    cookie_state = request.cookies.get(cookie_name)
    if not cookie_state or not hmac.compare_digest(cookie_state, state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired authorization. Please start sign-in again.",
        )
    return cookie_name


def _authenticated_response(result: dict) -> XLoginResponse:
    user = result["user"]
    return XLoginResponse(
        status="authenticated",
        access_token=create_access_token(
            str(user.id),
            is_admin=user.is_admin,
            status=user.status,
            token_version=user.token_version,
        ),
        is_new_user=result["is_new_user"],
        requires_welcome=requires_signup_welcome(user),
        requires_email_verification=result.get("requires_email_verification", False),
        next=result.get("next"),
    )


@router.get(
    "/auth-url",
    response_model=XAuthUrlResponse,
    summary="Start sign-in with X",
)
@limiter.limit("10/minute")
async def x_auth_url(
    request: Request,
    response: Response,
    next: Annotated[str | None, Query(max_length=512)] = None,
    visitor_id: Annotated[str | None, Query(max_length=64)] = None,
    ref: Annotated[str | None, Query(max_length=64)] = None,
    promote: Annotated[str | None, Query(max_length=64)] = None,
    mode: Annotated[str | None, Query(max_length=32)] = None,
    scopes: Annotated[str | None, Query(max_length=16)] = None,
) -> XAuthUrlResponse:
    """Build the X authorization URL for the login/register page.

    ``next``, ``visitor_id``, ``ref`` and ``promote`` travel in the OAuth state
    rather than the redirect URI — X calls back exactly one registered URI, and
    dropping ``visitor_id`` here would strip A/B attribution from every X signup
    while dropping ``promote`` would silently void a promo link for anyone who
    signs up with X rather than an address.

    ``mode`` (``signup|login``, the page the button sits on) is analytics only:
    it labels the attempt's ``flow``; any other value is ``unknown``, never a
    refusal.

    ``scopes=read`` (the front's product analytics flag ``x-signin-read-scopes``)
    asks X for read scopes only; anything else is today's write scopes.
    The variant rides in the attempt and labels its events.
    """
    attempt = oauth_attempts.new_attempt(oauth_attempts.sign_in_flow(mode))
    if attempt:
        attempt["scope_variant"] = normalize_scope_variant(scopes)
    result = get_x_login_auth_url(
        next_path=normalize_auth_next_path(next),
        visitor_id=visitor_id,
        source=ref,
        promo_code=normalize_promo_code_value(promote),
        attempt=attempt,
    )
    _set_state_cookie(response, result["state"])
    oauth_attempts.capture_started(attempt, platform="x", entry_point="x_login")
    return XAuthUrlResponse(**result)


@router.post(
    "/callback",
    response_model=XLoginResponse,
    summary="Complete sign-in with X",
)
@limiter.limit("10/minute")
@oauth_attempts.track_callback("x")
async def x_login_callback(
    request: Request,
    response: Response,
    data: XLoginCallbackRequest,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> XLoginResponse:
    """Exchange the X authorization code for a Postory session.

    A missing or unhealthy X connection is created/recovered in the same request,
    so its analysis starts immediately. A healthy returning connection only gets
    fresh tokens/profile metadata; ordinary login must not repeat paid work.
    """
    try:
        cookie_name = _require_browser_state(request, data.state)
    except HTTPException:
        oauth_attempts.peek_state(
            _X_LOGIN_PKCE_PREFIX,
            data.state,
            reason=oauth_attempts.REASON_BROWSER_MISMATCH,
        )
        raise
    exchanged = await exchange_x_login_code(data.code, data.state)
    oauth_attempts.mark_exchanged()
    # The attempt rides on with the tokens: into the connection event and,
    # when X gives no address, through the signup ticket.
    exchanged = {**exchanged, **oauth_attempts.current()}
    result = await resolve_x_login(db, exchanged)
    response.delete_cookie(cookie_name, path="/api/auth/x")

    if result["status"] == "email_required":
        signup_refusals.x_signup_email_required(exchanged)
        profile = result["profile"]
        return XLoginResponse(
            status="email_required",
            ticket=result["ticket"],
            x_username=profile.get("username"),
            x_display_name=profile.get("name"),
            x_avatar_url=profile.get("profile_image_url"),
        )

    # Blocked accounts may authenticate so the frontend can render their status,
    # but they must not refresh tokens or trigger paid provider work.
    if result["user"].status not in {"banned", "suspended"}:
        attach_x_connection(db, result["user"], exchanged, background_tasks)
    oauth_attempts.capture_completed(
        exchanged, user=result["user"], platform="x", is_new_user=result.get("is_new_user")
    )
    if not result.get("is_new_user"):
        carry_sign_in_next(db, result["user"], result.get("next"))
    return _authenticated_response(result)


@router.post(
    "/complete-signup",
    response_model=XLoginResponse,
    summary="Finish an X sign-up that needs an email address",
)
@limiter.limit("5/minute")
async def x_complete_signup(
    request: Request,
    data: XCompleteSignupRequest,
    db: DbSession,
    background_tasks: BackgroundTasks,
) -> XLoginResponse:
    """Create the account held under ``ticket`` using the supplied address.

    The address is unverified — nobody vouched for it — so the account is created
    unverified and gets the standard verification email. An address that already
    belongs to someone is refused (409), never linked.
    """
    result = await complete_x_signup(db, data.ticket, data.email)
    attach_x_connection(db, result["user"], result["tokens"], background_tasks)
    oauth_attempts.capture_completed(
        result["tokens"],
        user=result["user"],
        platform="x",
        is_new_user=result.get("is_new_user"),
    )
    return _authenticated_response(result)


@router.put(
    "/unverified-email",
    response_model=MessageResponse,
    summary="Correct the address of an unverified X sign-up",
)
@limiter.limit("5/minute")
async def x_change_unverified_email(
    request: Request,
    data: ChangeUnverifiedEmailRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MessageResponse:
    """Move a never-verified, typed-address X account to another address.

    The verification link goes to the new address and the old link dies.
    """
    await change_unverified_email(db, current_user, data.email)
    return MessageResponse(message="Verification link sent")


@router.post(
    "/welcome-done",
    response_model=MessageResponse,
    summary="Retire the post-signup wizard",
)
def x_welcome_done(
    current_user: CurrentUser,
    db: DbSession,
) -> MessageResponse:
    """Mark the X post-signup wizard finished so the app stops redirecting to it."""
    mark_x_welcome_done(db, current_user)
    return MessageResponse(message="OK")
