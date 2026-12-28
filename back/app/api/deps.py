"""FastAPI dependencies for authentication."""

from typing import Annotated
from uuid import UUID

import anyio.to_thread
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt import PyJWTError
from sqlalchemy.orm import Session

from app.api import view_mode
from app.database import get_db
from app.models.user import BLOCKED_STATUSES, User
from app.request_context import by_person_var, user_id_var
from app.services.coded_http_error import EMAIL_NOT_VERIFIED, CodedHTTPException
from app.utils.security import decode_token

# OAuth2 scheme with token URL pointing to login endpoint
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

# ``BLOCKED_STATUSES`` (account statuses that block every authenticated surface,
# admin included) is defined in ``app.models.user`` beside the ``status`` column
# and imported above; it stays re-exported from here because route modules have
# always imported it from this module.


def token_version_matches(payload: dict, user: User) -> bool:
    """Whether a decoded token is still current for ``user``.

    ``users.token_version`` is bumped on password change, password reset, a
    ban/suspend, and "log out everywhere"; a token minted before the bump
    carries the older ``ver`` and is dead from that moment.

    A token issued before the claim existed has no ``ver`` and reads as 0, which
    matches the column's default — so introducing this did not sign anyone out.
    Once Stage 2 rotates ``JWT_SECRET_KEY`` that whole population is gone anyway
    and the ``0`` default stops mattering.
    """
    claimed = payload.get("ver", 0)
    if not isinstance(claimed, int) or isinstance(claimed, bool):
        # A hand-crafted token with ``"ver": "0"`` or ``"ver": true`` must not
        # compare equal to the column by coercion.
        return False
    return claimed == (user.token_version or 0)


def _load_user(db: Session, user_id: UUID) -> User | None:
    """The blocking half of resolving a caller, isolated so it can be run off-loop.

    Everything that can wait lives here: the connection checkout (``pool_size=10``
    + 10 overflow, ``pool_timeout=5``), the ``pool_pre_ping`` ``SELECT 1``, and the
    users SELECT itself.
    """
    return db.query(User).filter(User.id == user_id).first()


#: The accounts automated tests sign up with on a development stack.
TEST_EMAIL_DOMAIN = "@test.postory"


async def get_current_user(
    request: Request,
    token: Annotated[str, Depends(oauth2_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """
    Get the currently authenticated user from JWT token.

    Mounted on essentially the whole authenticated API, so the row lookup ran on
    the event loop of a single-threaded uvicorn worker on every request — pool
    checkout, pre-ping and SELECT included. It is handed to a worker thread now.

    This dependency must stay ``async def``: FastAPI resolves a *sync* dependency
    via ``run_in_threadpool``, and anyio copies the context into that thread, so
    the ``user_id_var.set`` below would be written to a throwaway copy and every
    caught-and-logged error would fall back to distinct_id "server". Keeping
    the coroutine and offloading only the query keeps both writes in the request's
    own context while still taking the blocking part off the loop.

    Args:
        token: JWT access token from Authorization header
        db: Database session

    Returns:
        User object if authenticated

    Raises:
        HTTPException: 401 if token is invalid or expired
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = decode_token(token)
        # Purpose-confined tokens (MCP OAuth grants) must never authorize the
        # normal API — a connector's consent covers reading the import library,
        # not account mutation. Same 401 as any bad token.
        if payload.get("use") is not None:
            raise credentials_exception
        user_id_str: str | None = payload.get("sub")
        if user_id_str is None:
            raise credentials_exception
        user_id = UUID(user_id_str)
    except PyJWTError:
        raise credentials_exception
    except ValueError:
        # Invalid UUID format
        raise credentials_exception

    user = await anyio.to_thread.run_sync(_load_user, db, user_id)
    if user is None:
        raise credentials_exception

    # The token was signed by us and has not expired, but it may have been
    # revoked since. Same 401 as a bad signature — a revoked token is not a
    # different kind of failure to the client, and distinguishing them would
    # tell an attacker their stolen token was real.
    if not token_version_matches(payload, user):
        raise credentials_exception

    # Attribute an unhandled 500 on an authenticated route to the real caller. The
    # global exception handler reads request.state.user_id for product analytics; without this
    # every such error is logged against "server".
    request.state.user_id = str(user.id)
    # A token marked `qa` is an automated test browser's, not the person's own:
    # /api/auth/me must not save its zone as theirs.
    request.state.qa_token = payload.get("qa") is True
    # Same attribution for errors that never reach the global handler — anything
    # a route or service catches and logs itself. AnalyticsErrorHandler reads this
    # contextvar as the distinct_id fallback.
    user_id_var.set(str(user.id))
    by_person_var.set(not request.state.qa_token and not str(user.email or "").endswith(TEST_EMAIL_DOMAIN))
    from app.services.llm.local_ai_access import bind
    bind(user.agent_preferences)
    await view_mode.enforce(request, user)

    return user


def get_session_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User | None:
    """Whose live session the caller's token is, or None (no token, or a dead one).

    For a public route that must know the browser's session, never a gate: no
    access policy runs and nothing is refused here.
    """
    scheme, _, token = (request.headers.get("Authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        payload = decode_token(token)
        user_id = UUID(payload["sub"])
    except (PyJWTError, KeyError, TypeError, ValueError, AttributeError):
        return None
    if payload.get("use") is not None:
        return None
    user = _load_user(db, user_id)
    return user if user is not None and token_version_matches(payload, user) else None


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """
    Get the currently authenticated user with verified email.

    Args:
        current_user: User from get_current_user dependency

    Returns:
        User object if authenticated and email verified

    Raises:
        HTTPException: 401 if email not verified
    """
    if not current_user.is_admitted:
        raise CodedHTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email not verified",
            code=EMAIL_NOT_VERIFIED,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if current_user.status == "banned":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "type": "banned",
                "reason": current_user.status_reason or "Your account has been banned.",
            },
        )

    if current_user.status == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "type": "suspended",
                "reason": current_user.status_reason or "Your account has been suspended.",
            },
        )

    return current_user


def network_gate(platform: str):
    """A connect route's guard (auth-url and callback alike): 403
    ``network_not_available`` when ``platform`` is a network in preview and the
    user is neither an admin nor an app reviewer
    (``networks.registry.network_available``). Use as
    ``dependencies=[network_gate("<platform>")]``."""
    from app.services.networks.registry import require_connects_here, require_network_available

    def gate(current_user: Annotated[User, Depends(get_current_active_user)]) -> None:
        require_network_available(current_user, platform)
        require_connects_here(current_user, platform)

    return Depends(gate)
