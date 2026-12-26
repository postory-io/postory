"""Shared param parsing, opaque cursors and X-only POST scoping.

What every read tool needs, in one place:

* **parameter parsing** — ids, tweet ids and links, instants, periods, limits and
  similarities, each refusing with the same ``invalid_argument`` body and naming
  the PARAMETER, never the value.
* **cursors** — opaque base64url JSON. Opaque so the shape can change without
  breaking a client that stored one, and so an agent cannot hand-craft a
  cursor into someone else's page (the scope is re-derived from the token on
  every call; the cursor only ever carries a position). They live in
  ``app.mcp.cursors`` since 2026-09-18 and are re-exported here, so
  ``common.encode_cursor`` and friends stay the spelling callers have.
* **post scoping** — the publishing platforms carried through to POSTS
  (``platform_in_scope`` / ``require_post_in_scope``): a draft with no account
  or aimed at X, Threads, Bluesky or LinkedIn is the surface's, one aimed at
  any other platform (Instagram, Facebook) is not, and the refusal is the
  uniform ``not_found``.
* **the error vocabulary** these raise: ``not_found``, ``bad_cursor`` and
  ``invalid_argument`` — every one the same ``{code, message}`` body, never a
  bare string an agent has to pattern-match.

**Account scoping moved to ``app.mcp.accounts``** (this file hit
the 500-line cap) and is re-exported below unchanged.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Annotated, Any, Optional
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy.orm import object_session

from app.mcp.accounts import (  # noqa: F401 — see the re-export note below
    ACCOUNT_CHOICE_MESSAGE,
    ARCHIVE_PLATFORMS,
    PLATFORM,
    publish_platforms,
    X_ONLY,
    _one_account,
    _one_of,
    _require_x_connections,
    archive_connection_by_id,
    merged_read_connections,
    handles_for,
    platform_name,
    publish_connection_by_id,
    publish_connections,
    read_connections,
    read_scope,
    read_scope_connections,
    require_account_named,
    resolve_read_scope,
    resolve_write_target,
    x_connection_by_id,
    x_connections,
)
from app.mcp.cursors import (  # noqa: F401 — cursors re-exported; `common.<name>` stays the spelling callers have
    BAD_CURSOR,
    bad_cursor,
    decode_cursor,
    encode_cursor,
    page_envelope,
)
from app.mcp.errors import McpFailure
from app.models.social_connection import SocialConnection

# Why the two import blocks above re-export rather than being replaced by a
# call-site edit: ~15 modules under `app/mcp/` and several tests spell these
# names through `common` (`common.read_connections`, `common.PLATFORM`,
# `common.encode_cursor`). Deleting this block therefore breaks ~15 call sites;
# it is load-bearing, not dead weight.


# --------------------------------------------------------------------------- #
# Parameter parsing
# --------------------------------------------------------------------------- #
def invalid_argument(message: str) -> McpFailure:
    """The failure for a parameter we refuse. ``raise invalid_argument(...)``.

    The message is always our own sentence naming the PARAMETER, never the value
    (``errors.py``: an error never echoes user input).
    """
    return McpFailure(message, code="invalid_argument")


def parse_uuid(value: Optional[str], name: str) -> Optional[UUID]:
    if value is None:
        return None
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError):
        raise invalid_argument(f"{name} is not a valid id: send it exactly as Postory returned it.")


#: Namespace for keys a model sends that are not UUIDs (call-log 10-18 and
#: 10-19: one made up "UUID-like" keys with non-hex characters and lost a call
#: to ``invalid_argument``). The key's job is "the same string again means a
#: retry", so any string is mapped to a fixed UUID; the stores' unique indexes
#: are per user, so two users' equal strings never meet.
_IDEMPOTENCY_NS = UUID("5d3c1b6e-8f2a-4c71-9a0e-6b4f2d8c7e15")

#: The argument itself, one for every tool and /api/v1 body. Never a UUID's 36 characters: a scheduled run names
#: its key after the work ("daily-news-2026-12-24-<story>-publish") and lost its first publish to that limit.
IdempotencyKey = Annotated[Optional[str], Field(max_length=128)]


def parse_idempotency_key(value: Optional[str]) -> Optional[UUID]:
    """A UUID as sent; any other non-empty string, its fixed uuid5."""
    if value is None or not value.strip():
        return None
    try:
        return UUID(value)
    except (TypeError, ValueError, AttributeError):
        return uuid5(_IDEMPOTENCY_NS, value.strip())


#: A tweet id, and the id inside an x.com / twitter.com status URL. A user (and
#: the agent quoting them) reaches for the URL, not the 19 digits inside it.
_TWEET_ID_RE = re.compile(r"\A\d{1,25}\Z")
#: A Facebook Page post id as Meta and the archive spell it: ``<page id>_<post id>``.
_FACEBOOK_POST_ID_RE = re.compile(r"\A\d{1,25}_\d{1,25}\Z")
_STATUS_URL_RE = re.compile(r"/status(?:es)?/(\d{1,25})")
#: A Bluesky post: its AT-URI, or a bsky.app link that names the DID (a link
#: by handle needs a lookup, so it is refused with the AT-URI asked for).
_AT_URI_RE = re.compile(r"\Aat://(did:[a-z]+:[A-Za-z0-9._:%-]{1,64})/app\.bsky\.feed\.post/([A-Za-z0-9._~:-]{1,32})\Z")
#: Links whose number IS the network's post id: a TikTok video or photo post, a Pin.
TIKTOK_URL_RE = re.compile(r"(?:^|[/.])tiktok\.com/@[^/?#]+/(?:video|photo)/(\d{1,25})")
PINTEREST_URL_RE = re.compile(r"(?:^|[/.])pinterest\.[a-z.]{2,8}/pin/(\d{1,25})")
_BSKY_DID_URL_RE = re.compile(r"bsky\.app/profile/(did:[a-z]+:[A-Za-z0-9._:%-]{1,64})/post/([A-Za-z0-9._~:-]{1,32})")


def parse_tweet_id(value: str, name: str) -> str:
    """A post id — X, Threads or Instagram digits, a Facebook ``<page>_<post>``
    id (as the archive stores it), a Bluesky AT-URI — or the id in an X status
    URL, a TikTok or Pin link, or a DID-form bsky.app link. Refuses anything else.

    One reader for both surfaces that take a post from the user's own words:
    ``get_replies_to_answer(post_id=...)`` and ``preflight_import(post_ids=[...])``.
    The refusal names the parameter, never the value (``errors.py``).
    """
    raw = (value or "").strip()
    if _TWEET_ID_RE.match(raw) or _FACEBOOK_POST_ID_RE.match(raw) or _AT_URI_RE.match(raw):
        return raw
    found = _STATUS_URL_RE.search(raw) or TIKTOK_URL_RE.search(raw) or PINTEREST_URL_RE.search(raw)
    if found:
        return found.group(1)
    found = _BSKY_DID_URL_RE.search(raw)
    if found:
        return f"at://{found.group(1)}/app.bsky.feed.post/{found.group(2)}"
    raise invalid_argument(
        f"{name} must be a post id (X, Threads or Instagram digits, a Facebook "
        "<page>_<post> id, a Bluesky at:// URI) "
        "or an X link to one (…/status/123…), or a TikTok or Pinterest link."
    )


def _as_utc(value: datetime, zone: Optional[ZoneInfo] = None) -> datetime:
    """Every instant, expressed in UTC. Naive in is read on ``zone``'s clock, UTC without one.

    An offset-bearing value is CONVERTED, not left on its own offset. It used to
    be left alone, and every consumer that then compared ``iso(...)`` strings was
    comparing spellings rather than instants: the same moment sent as
    ``+02:00`` and as ``Z`` read as two different deliveries
    (``schedule_ops._same_delivery``) and as two different confirmations (the
    schedule token, gone). One spelling per instant is what
    makes those compares mean what they say.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=zone or timezone.utc)
    return value.astimezone(timezone.utc)


def as_instant(value: Any) -> Optional[datetime]:
    """The UTC moment ``value`` denotes, or ``None`` when it denotes none.

    Takes a ``datetime`` or an ISO 8601 string, because the two sides of a
    compare are rarely the same type: a confirmation payload carries the string
    it was minted with and the call carries the parsed value.
    """
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str) and value:
        try:
            return _as_utc(datetime.fromisoformat(value))
        except (ValueError, OverflowError):
            return None
    return None


def same_instant(left: Any, right: Any) -> bool:
    """Whether two times are the same moment, whatever offset they wear.

    ``None`` matches only ``None`` (an immediate publish has no time at all). A
    value that denotes no moment — a string we cannot parse — matches nothing,
    itself included: two unreadable times are not evidence of agreement.
    """
    if left is None and right is None:
        return True
    first, second = as_instant(left), as_instant(right)
    return first is not None and second is not None and first == second


def parse_period(
    days: Optional[int], since: Optional[str], until: Optional[str],
    *, zone: Optional[ZoneInfo] = None, now: Optional[datetime] = None,
) -> tuple[Optional[datetime], Optional[datetime]]:
    """``days`` is a convenience alternative to ``since`` (not combinable).

    ``days=N`` is today plus the N-1 days before it on ``zone`` (the user's
    saved clock, ``user_time.caller_period``; UTC when ``None``), from local
    midnight — ``performance.days_since``, the start ``get_performance_summary``
    reads, so one ``days`` selects the same posts on every read.
    With no ``until`` it ends at now, as the summary does: a row dated later
    (a Bluesky ``createdAt`` can be) is in no ``days`` read. A cursor keeps
    that end (``content_selection.next_cursor``).

    ``since`` / ``until`` accept a date (``2026-08-01``) or a datetime; a value
    with no offset is read as UTC, and a bare date is that day's midnight UTC —
    so ``until="2026-08-31"`` stops at the start of the 31st, which is what the
    docstrings tell the model.
    """
    if days is not None and since is not None:
        raise invalid_argument("Pass either days or since, not both.")
    since_dt = until_dt = None
    try:
        if since is not None:
            since_dt = _as_utc(datetime.fromisoformat(since))
        if until is not None:
            until_dt = _as_utc(datetime.fromisoformat(until))
    except (TypeError, ValueError, OverflowError):
        raise invalid_argument("since/until must be ISO 8601 dates or datetimes.")
    if days is not None:
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365_250:
            raise invalid_argument("days must be an integer between 1 and 365250.")
        from app.services.x_data.performance import days_since

        now = now or datetime.now(timezone.utc)
        try:
            since_dt = days_since(zone or ZoneInfo("UTC"), days, now)
        except (OverflowError, ValueError):
            raise invalid_argument("days exceeds the supported date range.")
        if until_dt is None:
            until_dt = now
    validate_date_range(since_dt, until_dt, "since", "until")
    return since_dt, until_dt


def validate_date_range(start, end, start_name: str, end_name: str) -> None:
    if start is not None and end is not None and start > end:
        raise invalid_argument(f"{start_name} must be earlier than or equal to {end_name}.")


def parse_datetime(value: Optional[str], name: str, zone: Optional[ZoneInfo] = None) -> Optional[datetime]:
    """One ISO 8601 instant, UTC out. A time with no offset, and a bare date's
    midnight, are on ``zone``'s clock (the user's, ``user_time.zone_for``), UTC without one.

    ``parse_period`` covers the read tools' ``since``/``until`` pair; this is
    the single-value form of what is planned on the calendar: ``scheduled_at``,
    ``event_date`` and the filters on them.
    """
    if value is None or value == "":
        return None
    try:
        return _as_utc(datetime.fromisoformat(value), zone)
    except (TypeError, ValueError, OverflowError):
        # TypeError as well as ValueError: over the wire the schema guarantees a
        # string, but an in-process caller handing this a number or a dict must
        # get the same refusal — not a TypeError surfacing as internal_error.
        raise invalid_argument(
            f"{name} must be an ISO 8601 date or datetime, such as 2026-12-20T09:00:00+01:00."
        )


_BARE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_bare_date(value: Any) -> bool:
    """Whether ``value`` is a day with no clock time (``YYYY-MM-DD``)."""
    return isinstance(value, str) and _BARE_DATE.fullmatch(value) is not None


def parse_day_end(value: Optional[str], name: str, zone: Optional[ZoneInfo] = None) -> Optional[datetime]:
    """An inclusive upper bound: ``parse_datetime``, but a bare date
    (``YYYY-MM-DD``) is the last instant of that day, so a ``<=`` filter
    keeps the whole day (``list_drafts`` ``date_to``)."""
    return parse_datetime(f"{value}T23:59:59.999999" if is_bare_date(value) else value, name, zone)


def clamp(limit: int, cap: int, default: int) -> int:
    if not isinstance(limit, int) or limit <= 0:
        return default
    return min(limit, cap)


def clamp_similarity(value: Optional[float], default: float) -> float:
    """``min_similarity`` into ``[0, 1]``; a value in ``(1, 100]`` is a percentage.

    A model that sends 30 means "30%". Clamping it to 1.0 — what this did until
    2026-09-13 — asked for an exact match and returned an empty list, the
    opposite of the intent. So ``(1, 100]`` is divided by 100, anything above
    100 is 1.0 and anything below 0 is 0.0. Exactly 1 stays 1.0 (a fraction).
    """
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    number = float(value)
    if 1.0 < number <= 100.0:
        number /= 100.0
    return max(0.0, min(1.0, number))


_SENTENCE_PUNCT = (".", "!", "?")
_WHITESPACE = re.compile(r"\s")
ELLIPSIS = "…"
#: The mark after a cut on a sentence end: "ago. …", never "ago.…".
SENTENCE_ELLIPSIS = " " + ELLIPSIS


def _marked(kept: str) -> str:
    return kept + (SENTENCE_ELLIPSIS if kept.endswith(_SENTENCE_PUNCT) else ELLIPSIS)


def cap_text(text: Any, limit: int) -> Optional[str]:
    """``text`` within ``limit`` characters, a cut marked ``…``.

    Over the limit it cuts before a whitespace: the last one after a sentence end
    (``.``/``!``/``?``) in the second half, else the last one, else hard. The kept
    text is rstripped and marked — `` …`` after a sentence end, ``…`` after a
    word — and the mark counts toward ``limit``. Punctuation only: it never
    reads what the words say. A non-str is ``None``.
    """
    if not isinstance(text, str):
        return None
    if len(text) <= limit:
        return text
    sentence = word = None
    for match in _WHITESPACE.finditer(text, 0, limit):
        kept = text[: match.start()].rstrip()
        if not kept or len(_marked(kept)) > limit:
            continue
        word = kept
        if kept.endswith(_SENTENCE_PUNCT) and len(kept) >= limit / 2:
            sentence = kept
    kept = sentence or word
    if kept is None:
        return text[: limit - len(ELLIPSIS)] + ELLIPSIS
    return _marked(kept)


def iso(value: Any) -> Any:
    """Datetimes out as ISO 8601 with an explicit offset; everything else as-is."""
    if isinstance(value, datetime):
        return _as_utc(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def iso_values(payload: dict) -> dict:
    """``iso`` over one flat dict — the shape every tool response is built from."""
    return {key: iso(value) for key, value in payload.items()}


# --------------------------------------------------------------------------- #
# Post scoping — the publishing platforms, carried through to POSTS
# --------------------------------------------------------------------------- #
def platform_in_scope(platform: Optional[str]) -> bool:
    """Whether a post whose target account is on ``platform`` is this surface's.

    ``None`` — a draft with no account — IS in scope: a draft legitimately has
    none (``list_drafts`` deliberately serves a user with no connection at
    all). X, Threads, Bluesky and LinkedIn are (``publish_platforms()``); a draft
    aimed at any other platform is not — the AI-app tools do not publish there.
    """
    return platform is None or platform in publish_platforms()


def require_post_in_scope(post, *, write: bool = False) -> None:
    """Refuse a post targeted at an account off the publishing platforms.

    ``not_found``, not ``unsupported_platform``: a connection id an agent NAMED
    gets the distinct code (``_one_of``) because the agent chose it and can fix
    the choice, but a post id is the user's own data — saying "that draft is on
    another platform" tells an agent more about the account than a refusal
    needs to, and this surface hides every foreign id the same way.

    It takes the post alone and reads the account through the session the post
    is already attached to, so the one call site every draft tool passes through
    (``drafts_ops.require_visible``) covers the media tools too — they call
    ``require_editable`` and never hand a connection down.

    An account on a PAUSED network the owner may otherwise use is the user's own
    data too: a read sees the draft, a ``write`` (edit, publish, schedule) is
    refused ``network_paused`` — never ``not_found``.
    """
    if post.social_connection_id is None:
        return
    platform = (
        object_session(post)
        .query(SocialConnection.platform)
        .filter(SocialConnection.id == post.social_connection_id)
        .scalar()
    )
    # An account we cannot read is treated as untargeted: the FK is SET NULL, so
    # this is a disconnect racing the call, not a Threads draft in disguise.
    if not platform_in_scope(platform):
        _require_owner_network_open(post, platform)
        if paused_owned(platform, post.user_id, object_session(post)):
            if write:
                refuse_paused(platform)
            return
        raise McpFailure("Draft not found.", code="not_found")


def paused_owned(platform: Optional[str], user_id, db) -> bool:
    """Whether ``platform`` is a paused network its owner may otherwise use: a
    draft there is the owner's own data, shown, never hidden as foreign."""
    from app.models.user import User
    from app.services.networks.registry import PROVIDERS, network_available

    provider = PROVIDERS.get(platform or "")
    return bool(provider is not None and provider.paused
                and network_available(db.get(User, user_id), platform))


def paused_owned_connection(db, user_id, connection_id) -> Optional[SocialConnection]:
    """The user's own connection ``connection_id`` when it is on a paused network
    they may otherwise use (``paused_owned``), else None: a delivery there is
    theirs to see and stop, never a foreign id."""
    if connection_id is None:
        return None
    connection = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id)
        .first()
    )
    if connection is None or not paused_owned(connection.platform, user_id, db):
        return None
    return connection


def owned_platforms(db, user_id) -> tuple[str, ...]:
    """``publish_platforms()`` plus each paused network its owner may otherwise
    use: what a READ of the user's own deliveries reaches."""
    from app.services.networks.registry import PROVIDERS

    live = tuple(publish_platforms())
    return live + tuple(p for p in PROVIDERS if p not in live and paused_owned(p, user_id, db))


def refuse_paused(platform: str) -> None:
    """``registry.require_publishing_enabled``'s refusal, as this surface's."""
    from app.services.networks.registry import PROVIDERS

    raise McpFailure(
        f"Publishing to {PROVIDERS[platform].network_name} is paused.",
        code="network_paused", platform=platform,
    )


def _require_owner_network_open(post, platform: str) -> None:
    """The draft's own account is on a network in preview its owner may no longer
    use (a reviewer since demoted): ``network_not_available``, so the refusal
    says so — it is the user's own account, nothing foreign to hide."""
    from app.mcp.errors import Denied
    from app.models.user import User
    from app.services.networks.registry import (
        NETWORK_NOT_AVAILABLE, PROVIDERS, network_available, open_to_everyone,
    )

    provider = PROVIDERS.get(platform or "")
    if provider is None or open_to_everyone(provider):
        return
    if not network_available(object_session(post).get(User, post.user_id), platform):
        raise Denied(
            "This network is not available to this Postory account yet.",
            code=NETWORK_NOT_AVAILABLE, network=platform,
        )
