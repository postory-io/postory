"""Instagram Graph calls shared by publishing and delete: which host and token a
connection uses, and what a refusal means.

One network, three ways in (``platform_auth_meta.auth_variant``):
``instagram_login`` calls graph.instagram.com with the Instagram user token;
``facebook_login`` calls graph.facebook.com with the linked Page's token,
``unified_login`` the same host with its system-user token. The paths are the
same on both hosts (``/{ig-user-id}/media``, ``/media_publish``,
``/{media-id}/comments``); only delete is graph.facebook.com's alone.

A refusal is classified by Meta's numeric ``code`` and ``error_subcode``,
never its prose: a dead token (190, 102) marks the row and answers 401
``auth``; a missing permission 403 ``auth``; a throttle 429 ``rate_limited``; a
transient fault 502 (the publisher retries); a media refusal 422 with the
reason; the rest 400. Each ``HTTPException`` stays literal so the
server-strings scan sees its detail.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, NoReturn

import httpx
from fastapi import HTTPException, status

from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code, with_media_reason

logger = logging.getLogger(__name__)

#: Throttling: app, user, page, custom-rate and Instagram's own (Graph error codes).
RATE_CODES = frozenset({4, 17, 32, 613, 80002})
#: The token lacks a permission the call needs (10, 200-299): a reconnect asks again.
PERMISSION_CODES = frozenset({10, *range(200, 300)})
#: Meta's own transient faults: unknown error, service unavailable.
TRANSIENT_CODES = frozenset({1, 2})
#: Subcodes that clear on a retry: media not ready yet, Meta could not fetch our
#: file in time, a temporary upload fault.
TRANSIENT_SUBCODES = frozenset({2207003, 2207027, 2207052, 2207082})
#: 25 API-published posts in 24 hours.
DAILY_LIMIT_SUBCODE = 2207042
#: Instagram restricts this account (``2207050``) or blocked the action (``2207051``).
RESTRICTED_SUBCODES = frozenset({2207050, 2207051})
#: A trial reel on an account with too few followers. Sent with code 10, the
#: missing-permission one, though a reconnect changes nothing.
TRIAL_FOLLOWERS_SUBCODE = 2207081

_SUBCODE_IN_STATUS = re.compile(r"\b(2207\d{3}|36\d{3})\b")


def auth_meta(connection: Any) -> dict:
    """The connection's ``platform_auth_meta`` as a dict (a JSON string on the row)."""
    raw = getattr(connection, "platform_auth_meta", None)
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def auth_variant(connection: Any) -> str | None:
    """``instagram_login``, ``facebook_login`` or ``unified_login``; None for a stand-in with no row."""
    from app.services.connectors.meta_oauth import FACEBOOK_LOGIN, INSTAGRAM_LOGIN, UNIFIED_LOGIN

    variant = auth_meta(connection).get("auth_variant")
    if variant in (INSTAGRAM_LOGIN, FACEBOOK_LOGIN, UNIFIED_LOGIN):
        return variant
    # A row from before the variant was written: a Page id means through Facebook.
    if auth_meta(connection).get("page_id"):
        return FACEBOOK_LOGIN
    return INSTAGRAM_LOGIN if getattr(connection, "platform", None) == "instagram" else None


def instagram_auth_variant(connection: Any) -> str | None:
    """The tile an Instagram row was connected by, None on any other network: Unified Login is
    the Instagram login tile's stand-in (``meta_oauth.instagram_login_way``).

    What a reconnect needs to open the same tile (the connection responses, MCP
    connect links). The platform is read first, so a row of another network
    never loads its encrypted ``platform_auth_meta`` (a list query defers it).
    """
    if getattr(connection, "platform", None) != "instagram":
        return None
    variant = auth_variant(connection)
    return "instagram_login" if variant == "unified_login" else variant


def graph_base(connection: Any) -> str:
    """The versioned Graph root this connection calls."""
    from app.services.connectors.meta_oauth import (
        FACEBOOK_GRAPH,
        GRAPH_VERSION,
        INSTAGRAM_GRAPH,
        INSTAGRAM_LOGIN,
    )

    if auth_variant(connection) == INSTAGRAM_LOGIN:
        return f"{INSTAGRAM_GRAPH}/{GRAPH_VERSION}"
    return FACEBOOK_GRAPH


def granted(connection: Any) -> set[str]:
    return set((getattr(connection, "granted_scopes", None) or "").replace(",", " ").split())


def graph_error(response: httpx.Response) -> tuple[int | None, int | None, bool]:
    """Meta's ``(code, error_subcode, is_transient)`` of a failed answer."""
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        return None, None, False
    code, subcode = error.get("code"), error.get("error_subcode")
    return (
        code if isinstance(code, int) else None,
        subcode if isinstance(subcode, int) else None,
        bool(error.get("is_transient")),
    )


def status_subcode(container_status: str | None) -> int | None:
    """The error subcode inside a container's ``status`` ("Error: … 2207026")."""
    match = _SUBCODE_IN_STATUS.search(container_status or "")
    return int(match.group(1)) if match else None


def media_refusal(subcode: int | None) -> HTTPException | None:
    """The 422 for a media refusal Instagram names by subcode; None when it is not one."""
    if subcode == 2207004:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram rejected the image: it is larger than 8 MB.",
        )
    if subcode == 2207005:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram rejected the image format. Instagram takes JPEG photos.",
        )
    if subcode in (2207009, 36003):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Instagram rejected the photo's aspect ratio. Feed photos must be between "
                "4:5 (portrait) and 1.91:1 (landscape)."
            ),
        )
    if subcode == 36001:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram rejected the image resolution.",
        )
    if subcode in (2207026, 2207053, 2207085):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Instagram could not process the video. Instagram needs an MP4 or MOV file "
                "with H.264 or HEVC video and AAC audio, "
                "up to 300 MB and 15 minutes (a story: 60 seconds, 100 MB)."
            ),
        )
    if subcode in (2207006, 2207020, 2207077):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Instagram could not download the media. Publish the post again; if it "
                "fails again, upload the file again."
            ),
        )
    if subcode == 2207010:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram rejected the caption: it is longer than 2,200 characters or has more than 30 hashtags.",
        )
    if subcode == 2207018:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Instagram could not invite a collaborator. Check each username, that the "
                "account is public and accepts collaboration invites."
            ),
        )
    if subcode == 2207028:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram rejected the carousel. A carousel takes 2 to 20 photos or videos.",
        )
    if subcode == 2207001:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Instagram took this post for spam and did not publish it.",
        )
    return None


def _log(response: httpx.Response, what: str, code, subcode) -> None:
    # INFO: a refusal is the user's outcome; the publisher logs the failure itself.
    logger.info(
        "%s: status=%d code=%s subcode=%s", what, response.status_code, code, subcode,
        extra={"platform": "instagram", "meta_code": code, "meta_subcode": subcode},
    )


def raise_graph_error(response: httpx.Response, what: str, *, db=None, connection=None) -> NoReturn:
    """Raise the classified refusal of a failed Graph write (see the module docstring)."""
    code, subcode, transient = graph_error(response)
    _log(response, what, code, subcode)
    from app.services.connectors.meta_oauth import META_TERMINAL_OAUTH_CODES, mark_token_dead

    if code in META_TERMINAL_OAUTH_CODES or response.status_code == 401:
        if db is not None and connection is not None and connection.token_status == "valid":
            mark_token_dead(db, connection, error_code=code)
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Instagram access was revoked or expired. Please reconnect your Instagram account.",
        ), failure_codes.AUTH)
    if code in RATE_CODES or response.status_code == 429:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Instagram is limiting requests from this account right now. Try again later.",
        ), failure_codes.RATE_LIMITED)
    if subcode == DAILY_LIMIT_SUBCODE:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Instagram allows 25 posts a day through apps; this account reached it. Publishing resumes within 24 hours.",
        ), failure_codes.RATE_LIMITED)
    if transient or code in TRANSIENT_CODES or subcode in TRANSIENT_SUBCODES or response.status_code >= 500:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{what}: Instagram had a temporary problem.",
        )
    if subcode in RESTRICTED_SUBCODES:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Instagram blocked publishing from this account. Open Instagram and check "
                "for a notice or restriction, then try again."
            ),
        ), failure_codes.ACCOUNT_RESTRICTED)
    if subcode == TRIAL_FOLLOWERS_SUBCODE:
        raise with_media_reason(HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Instagram needs more followers on this account before it can post a trial reel. "
                "Turn off Trial reel in the post's Instagram settings, then try again."
            ),
        ), failure_codes.INSTAGRAM_TRIAL_FOLLOWERS)
    if code in PERMISSION_CODES:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Instagram did not grant Postory the permission this needs. Please reconnect your Instagram account.",
        ), failure_codes.AUTH)
    refusal = media_refusal(subcode)
    if refusal is not None:
        raise refusal
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"{what} (Instagram code {code}, subcode {subcode})",
    )
