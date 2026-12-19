"""Threads Graph API error classification, shared by every Threads call site.

The exceptions, Meta error-code readers, the Graph endpoint constants and the
publish-path account-block discriminator. The lowest module of the package:
it imports nothing from its siblings (``publish_failure_codes`` is a leaf
outside the package).
"""

import logging
from typing import NoReturn

import httpx
from fastapi import HTTPException, status
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code


logger = logging.getLogger(__name__)


class ThreadsReplyPermissionError(HTTPException):
    """Raised when Threads returns code 10 (missing reply permission).

    For our flows code 10 only fires on reply-chain container creation
    (``reply_to_id`` set), i.e. the account lacks ``threads_manage_replies``.
    The publisher catches this to fail the post fast (no retry) and flip the
    connection's ``reply_permission`` flag to False.
    """

    failure_code = failure_codes.REPLY_PERMISSION

    def __init__(self) -> None:
        super().__init__(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Your Threads connection is missing reply permission. Reconnect "
                "your Threads account to publish multi-part thread posts."
            ),
        )


class ThreadsTokenExpired(Exception):
    """Threads proved the stored OAuth token unusable during a live API call."""


# Meta's catch-all write error: HTTP 500, ``is_transient: true``, "An unexpected
# error has occurred. Please retry your request later." It is byte-identical
# whether Threads is genuinely blipping or this one account has been barred from
# API publishing — see ``_raise_threads_write_error`` for how we tell them apart.
THREADS_GENERIC_ERROR_CODE = 2


def _threads_oauth_error_code(response: httpx.Response) -> int | None:
    if response.status_code == 200:
        return None
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return None
    code = error.get("code")
    return code if isinstance(code, int) else None


def _check_threads_oauth_error(response: httpx.Response) -> None:
    """Raise a clear reconnect error if Threads API returns an OAuth exception."""
    if response.status_code == 200:
        return
    try:
        data = response.json()
        error = data.get("error", {})
        # Code 190 = actually invalid/expired token
        if error.get("code") == 190:
            raise with_failure_code(HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Threads access token is invalid or expired. Please reconnect your Threads account.",
                ), failure_codes.AUTH)
        # Code 102 = invalid session — also a reconnect case
        if error.get("code") == 102:
            raise with_failure_code(HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Threads access token is invalid or expired. Please reconnect your Threads account.",
                ), failure_codes.AUTH)
        # Code 10 = "Application does not have permission for this action". In our
        # flows this only arises on reply-chain container creation (reply_to_id),
        # i.e. the account lacks threads_manage_replies — a reconnect fixes it.
        if error.get("code") == 10:
            raise ThreadsReplyPermissionError()
        # Transient OAuthException (code 2, is_transient=true) = Meta server issue, not a token problem
        if error.get("is_transient"):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Threads API temporary error: {error.get('message', 'Please retry later.')}",
            )
        # Anything else (e.g. code 24 "media not found") is NOT a token
        # problem — fall through so the caller raises its own descriptive
        # error instead of a misleading "reconnect your account".
    except (ValueError, AttributeError):
        pass


def _log_threads_api_failure(
    response: httpx.Response, what: str, level: int = logging.ERROR
) -> None:
    """Log a failed Threads API call with enough context to diagnose it.

    Meta answers container/publish calls with anything from a JSON error
    envelope to an empty body, so logging ``response.text`` alone produced
    blank log lines that said nothing about what went wrong. The status code
    and the throttle counters are the only way to tell a rate-limited account
    from a genuine API fault.
    """
    usage = response.headers.get("x-business-use-case-usage") or response.headers.get(
        "x-app-usage"
    )
    logger.log(
        level,
        "%s (status=%d, usage=%s): %s",
        what,
        response.status_code,
        usage or "-",
        response.text.strip() or "<empty body>",
    )


def _raise_threads_api_error(
    response: httpx.Response, what: str, level: int = logging.ERROR
) -> NoReturn:
    """Log a failed Threads API call, then raise the caller's error carrying
    Meta's own message."""
    _log_threads_api_failure(response, what, level)
    # Raises on token/permission errors so the caller gets a reconnect prompt.
    _check_threads_oauth_error(response)

    meta_message = None
    try:
        error = response.json().get("error") or {}
        meta_message = error.get("error_user_msg") or error.get("message")
    except (ValueError, AttributeError):
        pass
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"{what}: {meta_message}" if meta_message else what,
    )


def _is_transient_threads_publish_error(response: httpx.Response) -> bool:
    """Meta sometimes returns code 24 ("the requested resource does not
    exist" / media not found) when threads_publish is called right after
    container creation — the container isn't visible to the publish
    endpoint yet. These resolve on retry, as do is_transient errors."""
    try:
        error = response.json().get("error", {})
    except ValueError:
        return False
    return error.get("code") == 24 or bool(error.get("is_transient"))

# Meta's docs (Get Access Tokens, read 2026-09-28) now use threads.com; the bare
# host 301s to www, so we go straight to www — one redirect hop fewer for the
# Threads Android app (handle_all_urls on threads.com) to claim.
THREADS_AUTH_URL = "https://www.threads.com/oauth/authorize"
THREADS_TOKEN_URL = "https://graph.threads.net/oauth/access_token"
THREADS_LONG_LIVED_URL = "https://graph.threads.net/access_token"
THREADS_REFRESH_URL = "https://graph.threads.net/refresh_access_token"
THREADS_API_BASE = "https://graph.threads.net/v1.0"


async def _threads_publish_health(
    client: httpx.AsyncClient, threads_user_id: str, access_token: str
) -> tuple[bool, int | None, int | None]:
    """Ask Threads for this account's publishing quota — a liveness probe for the
    *token*, not merely for the host.

    Returns ``(answered, quota_used, quota_total)``. Never raises: a probe that
    can't complete reports ``answered=False``, which keeps the caller on the
    existing transient path.
    """
    try:
        resp = await client.get(
            f"{THREADS_API_BASE}/{threads_user_id}/threads_publishing_limit",
            params={"fields": "quota_usage,config", "access_token": access_token},
            timeout=15.0,
        )
        if resp.status_code != 200:
            return False, None, None
        rows = resp.json().get("data") or []
        row = rows[0] if rows else {}
        return True, row.get("quota_usage"), (row.get("config") or {}).get("quota_total")
    except Exception:
        logger.warning("Threads publishing-limit probe failed", exc_info=True)
        return False, None, None


async def _raise_threads_write_error(
    client: httpx.AsyncClient,
    response: httpx.Response,
    what: str,
    *,
    threads_user_id: str,
    access_token: str,
    handle: str | None = None,
) -> NoReturn:
    """Raise for a failed Threads container-create / publish call, separating a
    real Threads outage from an account Meta has barred from publishing.

    Both arrive as the same envelope: HTTP 500, ``code: 2``, ``is_transient:
    true``, "An unexpected error has occurred. Please retry your request later."
    Taken at face value that becomes a retryable 502 and the user is told to
    retry a call that will never succeed — which is exactly how one account sat
    unable to publish for days while two others published fine through this same
    code path.

    ``threads_publishing_limit`` is the discriminator: same token, same host,
    read-only. A 200 from it proves Threads is up *for this account*, so the
    rejection is account-scoped — but not always lasting: a code-2 create can
    fail with the probe at 200 and the same post publish from the same account
    a minute later. So it stays a 5xx the publisher retries with its backoff (direct
    +1/+6 min, scheduled up to +51 min) and carries ``account_restricted``:
    a blip clears on the retry, a lasting block ends on this code, never Meta's
    "retry later". The probe alone does not settle it: on 12-14 it answered 200
    six minutes into an outage it had failed in twice, so the publisher records
    the code only for an account with nothing published in the last day
    (``publisher/failures._exhausted_code``).
    """
    if _threads_oauth_error_code(response) != THREADS_GENERIC_ERROR_CODE:
        _raise_threads_api_error(response, what)

    answered, used, total = await _threads_publish_health(
        client, threads_user_id, access_token
    )
    if not answered:
        # Threads is unhappy for reads too — genuinely transient. Keep the 502 so
        # the publisher retries with backoff. INFO, as the probe-200 branch below:
        # the publisher's exhausted ERROR is the alarm, not a first attempt.
        _raise_threads_api_error(response, what, logging.INFO)

    # INFO: the publisher logs the attempt (INFO while it will retry, ERROR once
    # exhausted), so a lasting block still alarms and a blip does not page.
    logger.info(
        "%s (status=%d): %s — but threads_publishing_limit answered 200 for %s "
        "(quota %s/%s), so Threads is reachable with this token and the write "
        "rejection is account-scoped, not an outage",
        what,
        response.status_code,
        response.text.strip() or "<empty body>",
        threads_user_id,
        used,
        total,
    )

    if total and used is not None and used >= total:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Threads daily publishing limit reached ({used}/{total} posts "
                "in 24 hours). Publishing resumes when the window rolls over."
            ),
        ), failure_codes.RATE_LIMITED)
    raise with_failure_code(HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=(
            f"Threads refused to publish from {f'@{handle}' if handle else 'this account'}. "
            "The connection is valid and Threads answers reads, so either its "
            "publishing is down or Meta has restricted API publishing for "
            "this account."
        ),
    ), failure_codes.ACCOUNT_RESTRICTED)
