"""Mention search building blocks for the providers.

* **Archive candidates** — people already in the account's own archive: the
  authors of replies the user received (``x_received_replies``) and the
  authors of posts the user replied to (``x_imported_replies``). Free, local.
* **X exact check** — one handle resolved through the existing public lookup
  (``x_connector_profile.fetch_x_user_by_username_status``). Cached in Redis
  per handle, capped per user per day; never a bulk lookup.
* **Bluesky typeahead** — ``app.bsky.actor.searchActorsTypeahead`` on the
  public AppView (``BSKY_PUBLIC_API``): free, no auth.

The service (``services/mentions.py``) checks ownership and the capability;
nothing here knows about users or routes.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)

MentionSource = Literal["archive", "lookup", "search"]

#: X handles: 1-15 letters, digits or underscores.
X_HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")
#: The shortest query the X exact check spends a lookup on (``@a`` / ``@ab``
#: would be a lookup per keystroke for handles nobody means).
X_LOOKUP_MIN_CHARS = 3
#: Live X lookups one user may cause a day (cache hits are free).
X_LOOKUP_DAILY_CAP = 200
#: …and a minute: a burst (a script, a stuck client) stops long before the day's cap.
X_LOOKUP_MINUTE_CAP = 5
X_LOOKUP_HIT_TTL_S = 24 * 3600
X_LOOKUP_MISS_TTL_S = 6 * 3600
_X_CACHE_PREFIX = "mentions:x:handle:"
_X_CAP_PREFIX = "mentions:x:cap:"
_MISS = "none"

BSKY_TYPEAHEAD_PATH = "/xrpc/app.bsky.actor.searchActorsTypeahead"
_X_VERIFIED_TYPES = frozenset({"blue", "business", "government"})


@dataclass(frozen=True)
class MentionCandidate:
    """One account a post may mention. ``handle`` has no ``@`` (a Bluesky one
    is the full ``name.bsky.social``); ``verified`` None = not known."""

    handle: str
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    verified: Optional[bool] = None
    source: MentionSource = "archive"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MentionAccount:
    """The plain facts of the account a search runs for, read before any
    network call so no ORM row is touched (and no transaction reopened) then."""

    id: UUID
    user_id: UUID
    platform: str
    handle: Optional[str]
    #: False: the archive is not read (the caller may not read account data).
    with_archive: bool = True

    @classmethod
    def of(cls, connection: Any, *, with_archive: bool = True) -> "MentionAccount":
        return cls(
            id=connection.id,
            user_id=connection.user_id,
            platform=connection.platform,
            handle=connection.platform_username,
            with_archive=with_archive,
        )


def _like_prefix(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def archive_candidates(db, account: MentionAccount, query: str, limit: int) -> list[MentionCandidate]:
    """People in the account's archive whose handle starts with ``query``, or
    whose display name (or one of its words) does — most seen first. [] when
    the account's archive may not be read."""
    from sqlalchemy import Boolean, cast, func, null, or_, select, union_all

    from app.models.x_import import XImportedReply
    from app.models.x_received_reply import XReceivedReply

    if not account.with_archive:
        return []
    q = query.lower()
    prefix, word = _like_prefix(q), "% " + _like_prefix(q)
    own = (account.handle or "").lower()

    def _rows(handle, name, avatar, verified, table_conn):
        return (
            select(
                handle.label("handle"), name.label("name"), avatar.label("avatar"),
                verified.label("verified"),
            )
            .where(table_conn == account.id, handle.isnot(None))
            .where(or_(
                func.lower(handle).like(prefix, escape="\\"),
                func.lower(name).like(prefix, escape="\\"),
                func.lower(name).like(word, escape="\\"),
            ))
        )

    received = _rows(
        XReceivedReply.author_username, XReceivedReply.author_display_name,
        XReceivedReply.author_avatar_url, XReceivedReply.author_verified,
        XReceivedReply.social_connection_id,
    )
    replied = _rows(
        XImportedReply.parent_author_username, XImportedReply.parent_author_display_name,
        XImportedReply.parent_author_avatar_url, cast(null(), Boolean),
        XImportedReply.social_connection_id,
    )
    both = union_all(received, replied).subquery()
    key = func.lower(both.c.handle)
    stmt = (
        select(
            func.min(both.c.handle), func.max(both.c.name), func.max(both.c.avatar),
            func.bool_or(both.c.verified), func.count().label("seen"),
        )
        .where(key != own)
        .group_by(key)
        # The exact handle first, then the most seen, then by handle.
        .order_by((key == q).desc(), func.count().desc(), key)
        .limit(limit)
    )
    return [
        MentionCandidate(handle=h, display_name=n, avatar_url=a, verified=v, source="archive")
        for h, n, a, v, _seen in db.execute(stmt).all()
    ]


# ─── X exact check ───────────────────────────────────────────────────────────


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _cache_read(handle: str) -> tuple[bool, Optional[MentionCandidate]]:
    """(hit, candidate). A miss or a Redis failure is ``(False, None)``."""
    try:
        raw = _redis().get(_X_CACHE_PREFIX + handle.lower())
    except Exception as exc:  # noqa: BLE001 - a cache is never a control
        logger.debug("mention cache read failed: %s", exc)
        return False, None
    if raw is None:
        return False, None
    if raw == _MISS:
        return True, None
    try:
        return True, MentionCandidate(**json.loads(raw))
    except (ValueError, TypeError):
        return False, None


def _cache_write(handle: str, candidate: Optional[MentionCandidate]) -> None:
    try:
        if candidate is None:
            _redis().set(_X_CACHE_PREFIX + handle.lower(), _MISS, ex=X_LOOKUP_MISS_TTL_S)
        else:
            _redis().set(
                _X_CACHE_PREFIX + handle.lower(), json.dumps(candidate.as_dict()), ex=X_LOOKUP_HIT_TTL_S
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("mention cache write failed: %s", exc)


def _take_lookup(user_id: UUID) -> bool:
    """Spend one of the user's live lookups for this minute and this day;
    False when either is spent or Redis cannot count (a lookup costs money, so
    it fails closed). A refused minute spends nothing of the day."""
    now = datetime.now(timezone.utc)
    minute_key = f"{_X_CAP_PREFIX}{user_id}:m:{now.strftime('%Y%m%d%H%M')}"
    day_key = f"{_X_CAP_PREFIX}{user_id}:{now.strftime('%Y%m%d')}"
    try:
        client = _redis()
        in_minute = client.incr(minute_key)
        if in_minute == 1:
            client.expire(minute_key, 120)
        if in_minute > X_LOOKUP_MINUTE_CAP:
            return False
        used = client.incr(day_key)
        if used == 1:
            client.expire(day_key, 26 * 3600)
    except Exception as exc:  # noqa: BLE001
        logger.warning("mention lookup cap unavailable, skipping X lookup: %s", exc)
        return False
    return used <= X_LOOKUP_DAILY_CAP


def x_lookup_wanted(query: str) -> bool:
    return len(query) >= X_LOOKUP_MIN_CHARS and X_HANDLE.fullmatch(query) is not None


async def x_exact_handle(account: MentionAccount, query: str) -> Optional[MentionCandidate]:
    """The X account whose handle is exactly ``query``, or None (no such
    account, not a handle, the day's cap spent, or the lookup failed)."""
    if not x_lookup_wanted(query):
        return None
    hit, cached = _cache_read(query)
    if hit:
        return cached
    if not _take_lookup(account.user_id):
        return None
    # Imported at call time: tests patch the lookup by string.
    from app.services.x_connector_profile import fetch_x_user_by_username_status

    profile, authoritative = await fetch_x_user_by_username_status(query, connection_id=account.id)
    if profile is None:
        if authoritative:
            _cache_write(query, None)
        return None
    candidate = MentionCandidate(
        handle=profile.get("username") or query,
        display_name=profile.get("name"),
        avatar_url=profile.get("avatar_url"),
        verified=profile.get("verified_type") in _X_VERIFIED_TYPES,
        source="lookup",
    )
    _cache_write(query, candidate)
    return candidate


# ─── Bluesky typeahead ───────────────────────────────────────────────────────


def _bsky_client() -> httpx.AsyncClient:
    """The client the typeahead uses; tests swap it for a stub transport."""
    return httpx.AsyncClient(timeout=8.0)


def _bsky_verified(actor: dict) -> Optional[bool]:
    status = (actor.get("verification") or {}).get("verifiedStatus")
    return None if status is None else status == "valid"


async def bluesky_typeahead(query: str, limit: int) -> list[MentionCandidate]:
    """Actors matching ``query`` on the public AppView; [] when it fails."""
    from app.services.bluesky.feed import BSKY_PUBLIC_API

    try:
        async with _bsky_client() as client:
            resp = await client.get(
                f"{BSKY_PUBLIC_API}{BSKY_TYPEAHEAD_PATH}", params={"q": query, "limit": limit}
            )
    except httpx.HTTPError as exc:
        logger.warning("Bluesky typeahead failed: %s", type(exc).__name__)
        return []
    if resp.status_code != 200:
        logger.warning("Bluesky typeahead status %s", resp.status_code)
        return []
    try:
        actors = resp.json().get("actors") or []
    except (ValueError, AttributeError):
        return []
    out = []
    for actor in actors[:limit]:
        handle = actor.get("handle") if isinstance(actor, dict) else None
        # handle.invalid: the AppView could not verify the handle; it is not mentionable.
        if not handle or handle == "handle.invalid":
            continue
        out.append(MentionCandidate(
            handle=handle,
            display_name=actor.get("displayName") or None,
            avatar_url=actor.get("avatar") or None,
            verified=_bsky_verified(actor),
            source="search",
        ))
    return out
