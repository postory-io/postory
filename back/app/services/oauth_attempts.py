"""Server-side OAuth attempts: one opaque id per start, carried in the OAuth state.

Browser events are not always sent (blockers, closed tabs), and X sign-up and
sign-in share one anonymous start endpoint, so the connect flow is measured here,
on the server, split by flow:

* every OAuth start (X sign-in/sign-up, X connect, Threads, Bluesky) mints an
  ``attempt_id`` (uuid4 hex) and a validated ``flow`` (``signup|login|connect``,
  else ``unknown``) into its Redis state payload, and emits
  ``oauth_attempt_started``;
* ``oauth_state.consume_state`` pops both keys back off the payload (callers see
  the payload exactly as before) and records them for the running callback;
* a callback wrapped in :func:`track_callback` emits ``oauth_attempt_failed``
  with a reason from :data:`REASONS` when it raises, and the completion events
  (``social_account_connected``, ``oauth_attempt_completed``) read
  :func:`current` for the id.

A state issued before this shipped has neither key: its callback still
completes, with ``attempt_id`` absent and the flow the route implies.

**Nothing here may raise into an OAuth start or callback.** Every public
function is guarded; a failure is logged and the flow carries on untracked.
"""

from __future__ import annotations

import functools
import json
import logging
from contextvars import ContextVar
from typing import Any, Callable, Optional
from uuid import uuid4

from app.services.analytics import capture as analytics_capture

logger = logging.getLogger(__name__)

FLOWS = frozenset({"signup", "login", "connect"})
UNKNOWN_FLOW = "unknown"
#: ``scope_variant`` (X sign-in only): ``write`` | ``read``.
ATTEMPT_KEYS = ("attempt_id", "flow", "scope_variant")

# ``oauth_attempt_failed.reason`` — a closed vocabulary (tracking plan TG-1g).
REASON_STATE_MISSING = "state_missing"  # no/unknown/expired/replayed state
REASON_STATE_OWNER_MISMATCH = "state_owner_mismatch"  # state issued to another user
REASON_BROWSER_MISMATCH = "browser_mismatch"  # X sign-in: state cookie absent here
REASON_EXCHANGE_FAILED = "exchange_failed"  # provider refused the code/profile read
REASON_PROVIDER_UNREACHABLE = "provider_unreachable"  # 502/503/504
REASON_ACCOUNT_CONFLICT = "account_conflict"  # 409: owned elsewhere, identity race
REASON_PLAN_LIMIT = "plan_limit"  # LimitExceeded / SubscriptionRequired
REASON_ACCOUNT_SUSPENDED = "account_suspended"  # X: the profile read says suspended
REASON_CONNECTED_ELSEWHERE = "connected_elsewhere"  # X sign-in: another user's connection
REASON_REFUSED = "refused"  # any other 4xx after the exchange
REASON_ERROR = "error"  # unexpected exception (a 500)
REASONS = frozenset(
    {
        REASON_STATE_MISSING,
        REASON_STATE_OWNER_MISMATCH,
        REASON_BROWSER_MISMATCH,
        REASON_EXCHANGE_FAILED,
        REASON_PROVIDER_UNREACHABLE,
        REASON_ACCOUNT_CONFLICT,
        REASON_PLAN_LIMIT,
        REASON_ACCOUNT_SUSPENDED,
        REASON_CONNECTED_ELSEWHERE,
        REASON_REFUSED,
        REASON_ERROR,
    }
)

_STAGE_START = "start"
_STAGE_CONSUMED = "consumed"
_STAGE_EXCHANGED = "exchanged"

#: The running callback's attempt: a mutable dict so a write from a copied
#: context (a worker thread) still lands. ``None`` outside a tracked callback.
_attempt: ContextVar[Optional[dict]] = ContextVar("oauth_attempt", default=None)


def normalize_flow(value: Any) -> str:
    """``signup|login|connect`` as given, anything else ``unknown``."""
    return value if isinstance(value, str) and value in FLOWS else UNKNOWN_FLOW


def sign_in_flow(mode: Any) -> str:
    """The anonymous X start's ``mode``: ``signup|login``, anything else ``unknown``."""
    return mode if mode in ("signup", "login") else UNKNOWN_FLOW


def new_attempt(flow: Any) -> dict[str, str]:
    """The keys a start adds to its state payload; ``{}`` if minting failed."""
    try:
        return {"attempt_id": uuid4().hex, "flow": normalize_flow(flow)}
    except Exception:
        logger.error("OAuth attempt id could not be minted", exc_info=True)
        return {}


def attempt_fields(payload: Any) -> dict[str, Any]:
    """The attempt keys a payload, exchanged dict or signup ticket carries."""
    try:
        if not isinstance(payload, dict):
            return {}
        return {k: payload[k] for k in ATTEMPT_KEYS if payload.get(k)}
    except Exception:
        logger.error("OAuth attempt fields unreadable", exc_info=True)
        return {}


def current() -> dict[str, Any]:
    """The running callback's ``{attempt_id, flow}``; ``{}`` outside one."""
    try:
        holder = _attempt.get()
        if holder is None:
            return {}
        return {
            "attempt_id": holder.get("attempt_id"),
            "flow": holder.get("flow"),
            **_variant_props(holder),
        }
    except Exception:
        logger.error("OAuth attempt context unreadable", exc_info=True)
        return {}


def _record(fields: dict, *, stage: str | None = None, reason: str | None = None) -> None:
    holder = _attempt.get()
    if holder is None:
        return
    if fields.get("attempt_id"):
        holder["attempt_id"] = fields["attempt_id"]
    if fields.get("scope_variant"):
        holder["scope_variant"] = fields["scope_variant"]
    if fields.get("flow") in FLOWS:
        holder["flow"] = fields["flow"]  # the state's own flow beats the route default
    if stage:
        holder["stage"] = stage
    if reason and not holder.get("reason"):
        holder["reason"] = reason


def take_from_state(payload: dict) -> None:
    """Pop the attempt keys off a consumed state payload and record them.

    Popped, like ``user_id``, so every caller reads the payload it read before
    T-2 (Bluesky hands the whole dict to the token request).
    """
    try:
        fields = {k: payload.pop(k, None) for k in ATTEMPT_KEYS}
        _record(fields, stage=_STAGE_CONSUMED)
    except Exception:
        logger.error("OAuth attempt could not be read from state", exc_info=True)


def note_failure(reason: str) -> None:
    """Name the reason the running callback is about to refuse with."""
    try:
        _record({}, reason=reason)
    except Exception:
        logger.error("OAuth attempt failure could not be noted", exc_info=True)


def note_platform(platform: str) -> None:
    """Name the network of a callback shared by several (Meta's): its state says which."""
    try:
        holder = _attempt.get()
        if holder is not None and platform:
            holder["platform"] = platform
    except Exception:
        logger.error("OAuth attempt platform could not be noted", exc_info=True)


def mark_exchanged(fields: dict | None = None) -> None:
    """The provider exchange succeeded: later refusals are not ``exchange_failed``."""
    try:
        _record(fields or {}, stage=_STAGE_EXCHANGED)
    except Exception:
        logger.error("OAuth attempt stage could not be marked", exc_info=True)


def peek_state(prefix: str, state: str | None, *, reason: str) -> None:
    """Read (never consume) a state's attempt before refusing its callback."""
    try:
        if state:
            from app.services.task_redis import get_redis

            raw = get_redis().get(f"{prefix}{state}")
            payload = json.loads(raw) if raw else None
            _record(attempt_fields(payload))
        _record({}, reason=reason)
    except Exception:
        logger.error("OAuth attempt could not be peeked", exc_info=True)


def _variant_props(attempt: Any) -> dict[str, Any]:
    """``scope_variant`` when the attempt carries one (X sign-in), else nothing."""
    value = attempt.get("scope_variant") if isinstance(attempt, dict) else None
    return {"scope_variant": value} if value else {}


def _person_props(distinct_id: Any) -> dict[str, Any]:
    # An anonymous attempt id is not a person: do not mint a product analytics profile.
    return {} if distinct_id else {"$process_person_profile": False}


def capture_started(
    attempt: dict,
    *,
    platform: str,
    distinct_id: Any = None,
    entry_point: str | None = None,
) -> None:
    """``oauth_attempt_started``: the user id for a connect, else the attempt id."""
    try:
        if not attempt.get("attempt_id"):
            return
        analytics_capture(
            distinct_id=distinct_id or attempt["attempt_id"],
            event="oauth_attempt_started",
            properties={
                "attempt_id": attempt["attempt_id"],
                "flow": normalize_flow(attempt.get("flow")),
                "platform": platform,
                "entry_point": entry_point,
                **_variant_props(attempt),
                **_person_props(distinct_id),
            },
        )
    except Exception:
        logger.error("oauth_attempt_started capture failed", exc_info=True)


def capture_completed(
    attempt: dict, *, user: Any, platform: str, is_new_user: Any
) -> None:
    """``oauth_attempt_completed`` for a sign-in/sign-up.

    ``outcome`` is ``signup`` when this callback created the user row, else
    ``login`` — whatever page the button sat on (that is ``flow``).
    """
    try:
        analytics_capture(
            distinct_id=user.id,
            event="oauth_attempt_completed",
            properties={
                "attempt_id": attempt.get("attempt_id"),
                "flow": normalize_flow(attempt.get("flow")),
                "platform": platform,
                "outcome": "signup" if is_new_user else "login",
                **_variant_props(attempt),
            },
        )
    except Exception:
        logger.error("oauth_attempt_completed capture failed", exc_info=True)


def _reason_for(holder: dict, exc: BaseException) -> str:
    if holder.get("reason") in REASONS:
        return holder["reason"]
    from fastapi import HTTPException

    from app.services.access import SubscriptionRequired
    from app.services.plan_limits import LimitExceeded

    if isinstance(exc, (LimitExceeded, SubscriptionRequired)):
        return REASON_PLAN_LIMIT
    if not isinstance(exc, HTTPException):
        return REASON_ERROR
    if exc.status_code == 409:
        return REASON_ACCOUNT_CONFLICT
    if exc.status_code in (502, 503, 504):
        return REASON_PROVIDER_UNREACHABLE
    if exc.status_code >= 500:
        return REASON_ERROR
    stage = holder.get("stage")
    if stage == _STAGE_START:
        return REASON_STATE_MISSING
    if stage == _STAGE_CONSUMED:
        return REASON_EXCHANGE_FAILED
    return REASON_REFUSED


def _capture_failed(holder: dict, exc: BaseException, user_id: Any) -> None:
    try:
        attempt_id = holder.get("attempt_id")
        distinct_id = user_id or attempt_id
        analytics_capture(
            distinct_id=distinct_id or uuid4().hex,
            event="oauth_attempt_failed",
            properties={
                "attempt_id": attempt_id,
                "flow": normalize_flow(holder.get("flow")),
                "platform": holder.get("platform"),
                "reason": _reason_for(holder, exc),
                **_variant_props(holder),
                **_person_props(user_id),
            },
        )
    except Exception:
        logger.error("oauth_attempt_failed capture failed", exc_info=True)


def _enter(platform: str, flow: str | None, kwargs: dict):
    try:
        # Read now: after a refusal the session may be rolled back or poisoned.
        user_id = getattr(kwargs.get("current_user"), "id", None)
        holder = {"platform": platform, "flow": flow, "stage": _STAGE_START}
        return holder, _attempt.set(holder), user_id
    except Exception:
        logger.error("OAuth attempt context could not be opened", exc_info=True)
        return None, None, None


def track_callback(platform: str, *, flow: str | None = None) -> Callable:
    """Wrap an async OAuth callback route: open the attempt, report a refusal.

    ``flow`` is the route's implied flow (``connect`` for in-app connects); a
    state that carries its own flow overrides it. The exception is always
    re-raised untouched — this only observes it.
    """

    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            holder, token, user_id = _enter(platform, flow, kwargs)
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:
                if holder is not None:
                    _capture_failed(holder, exc, user_id)
                raise
            finally:
                if token is not None:
                    try:
                        _attempt.reset(token)
                    except Exception:
                        logger.error("OAuth attempt context reset failed", exc_info=True)

        return wrapper

    return decorate
