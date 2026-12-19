"""Security utilities for password hashing and JWT token management."""

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import anyio.to_thread
import bcrypt
import jwt

from app.config import settings

logger = logging.getLogger(__name__)

# bcrypt cost factor. Module-level so the test suite can dial it down (rounds 12 is
# ~250 ms per hash by design). Direct bcrypt, not passlib: passlib 1.7.4 imports the
# stdlib `crypt` module, which Python 3.13 removed.
BCRYPT_ROUNDS = 12

# Longest password bcrypt actually hashes. Anything beyond this is ignored by the
# algorithm itself, and bcrypt >= 4.1 raises instead of silently truncating.
#
# New passwords can no longer reach this: `schemas/auth.py` rejects anything over
# PASSWORD_MAX_BYTES (the same 72) on registration, reset, change and set —
# This stays anyway, and must not be turned into a raise, because it
# is what keeps EXISTING accounts working. A user who registered before that
# check may have a longer password whose stored hash only ever covered its first
# 72 bytes; their client still sends the whole thing at login, so verification
# has to go on truncating exactly as it always did or the fix locks them out.
_BCRYPT_MAX_BYTES = 72

# A bcrypt hash is exactly 60 chars: $2<variant>$<cost>$ + 22 salt + 31 digest chars.
# checkpw must never see anything else — the Rust extension *panics* (a BaseException
# that no `except Exception` catches) on a short or malformed hash.
_BCRYPT_HASH_RE = re.compile(r"\A\$2[abxy]\$\d\d\$[./A-Za-z0-9]{53}\Z")

# Claims ``create_access_token`` owns. ``extra`` may not overwrite any of them:
# a caller that could set ``sub`` or ``ver`` from the outside could mint a token
# for someone else, or one that outlives a "log out everywhere".
_RESERVED_CLAIMS = frozenset(
    {"sub", "is_admin", "status", "ver", "exp", "iat", "use"}
)


def _prepare(password: str) -> bytes:
    """Encode a password to at most 72 bytes, never splitting a character."""
    return password.encode("utf-8")[:_BCRYPT_MAX_BYTES].decode("utf-8", errors="ignore").encode("utf-8")


def hash_password(password: str) -> str:
    """Hash a password using bcrypt.

    Args:
        password: The plain text password to hash.

    Returns:
        The hashed password string.

    Note:
        Bcrypt has a 72-byte password limit. Passwords are truncated
        to ensure compatibility with newer bcrypt versions.
    """
    return bcrypt.hashpw(_prepare(password), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("utf-8")


def emailed_token_digest(token: str) -> str:
    """The stored form of a one-time token sent by email (email verification,
    password reset): its S, hex. The letter carries the raw token; the
    row keeps only this, so a read of the users table yields no usable link.
    A random 256-bit token needs no salt or slow hash."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against a hash.

    Args:
        plain_password: The plain text password to verify.
        hashed_password: The hashed password to verify against.

    Returns:
        True if the password matches, False otherwise.

    Note:
        Bcrypt has a 72-byte password limit. Passwords are truncated
        to ensure compatibility with newer bcrypt versions.

        Verifies every bcrypt variant ($2a$/$2b$/$2y$), so hashes written by the
        previous passlib-backed implementation keep working.
    """
    if not isinstance(hashed_password, str) or not _BCRYPT_HASH_RE.match(hashed_password):
        # Stored value is not a bcrypt hash: a failed login, never a crash. Logged
        # because it means a corrupted row, not a user mistake.
        logger.error("verify_password: stored hash is not a valid bcrypt hash")
        return False
    try:
        return bcrypt.checkpw(_prepare(plain_password), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


async def hash_password_async(password: str) -> str:
    """``hash_password`` on a worker thread.

    bcrypt at cost 12 takes about a quarter second, and a uvicorn worker runs
    one event loop — so calling it inline on the event loop stalls
    *every* concurrent request for a quarter second, not just the caller's.
    About four logins a second is 100% loop occupancy (/ plan 4.2).

    Every ``async def`` call site must use this. The sync version stays for
    Celery tasks and scripts, which are not on the loop.
    """
    return await anyio.to_thread.run_sync(hash_password, password)


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """``verify_password`` on a worker thread — see :func:`hash_password_async`.

    Load-bearing on the login path in particular, which now runs bcrypt on every
    attempt (including ones that cannot succeed) to close the timing oracle in
    so the blocking cost applies to unauthenticated traffic.
    """
    return await anyio.to_thread.run_sync(verify_password, plain_password, hashed_password)


def create_access_token(
    user_id: str,
    is_admin: bool = False,
    status: str = "active",
    token_version: int = 0,
    purpose: str | None = None,
    expires_delta: timedelta | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    """Create a JWT access token for a user.

    Args:
        user_id: The user ID to encode in the token.
        is_admin: Whether the user has admin privileges.
        status: The user's account status.
        token_version: The user's current ``users.token_version``. Re-checked
            against the row on every request, so bumping the column revokes
            every token issued before the bump.

    Returns:
        The encoded JWT token string.

    Note:
        ``is_admin`` and ``status`` are informational only — every guard reads
        them from the database row, never from the claim, so a token minted
        before a demotion or a ban does not carry stale authority. ``ver`` is the
        one claim that is actually enforced against the row.

        ``purpose`` confines a token to one surface: ``"mcp"`` tokens (issued
        by the MCP OAuth flow) are accepted by the MCP verifier only —
        ``get_current_user`` rejects them, so an MCP connector can never call
        the normal API. ``None`` (the default) is a full login token.

        ``extra`` merges surface-specific claims into the payload — the MCP
        provider's ``cid`` (DCR client), ``gid`` (grant) and ``jti``. It may not
        overwrite a claim this function owns: a caller that tries gets a
        ``ValueError`` rather than a token whose ``sub`` or ``ver`` came from
        somewhere else. Like every other claim here except ``ver``, an ``extra``
        claim is informational until something re-checks it against a row —
        ``gid`` and ``cid`` are re-checked against ``mcp_oauth_grants`` on every
        MCP call (see ``app/mcp/auth.py``).
    """
    expire = datetime.now(timezone.utc) + (
        expires_delta
        if expires_delta is not None
        else timedelta(days=settings.access_token_expire_days)
    )
    to_encode: dict[str, Any] = {
        "sub": user_id,
        "is_admin": is_admin,
        "status": status,
        "ver": token_version,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    if purpose is not None:
        to_encode["use"] = purpose
    if extra:
        clashes = sorted(set(extra) & _RESERVED_CLAIMS)
        if clashes:
            raise ValueError(f"extra may not overwrite reserved claims: {clashes}")
        to_encode.update(extra)
    encoded_jwt = jwt.encode(
        to_encode,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return encoded_jwt


def decode_token(
    token: str, *, audience: str | None = None, issuer: str | None = None
) -> dict[str, Any]:
    """Decode and validate a JWT token.

    Args:
        token: The JWT token string to decode.

    Returns:
        The decoded token payload as a dictionary.

    Raises:
        jwt.PyJWTError: If the token is invalid or expired.
    """
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
        audience=audience,
        issuer=issuer,
    )
    return payload
