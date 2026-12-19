"""What every card payload builder shares — the constants and the link rules.

Split out of ``payloads.py`` (widgets v2) on the seam *shared
helpers vs card builders*: ``payloads.py`` keeps the posts builder and
re-exports every name here; ``payloads_calendar``, ``payloads_replies``,
``payloads_post_cards``, ``payloads_media``, ``payloads_media_upload`` and
``payloads_performance`` hold the other cards'. The rules these enforce are
the ones in ``payloads.py``'s docstring; the tests are
``tests/unit/mcp/test_widget_payloads.py``.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlsplit

from app.mcp import networks
from app.mcp.widgets.build import csp_allows

#: The payload's schema version, read by the templates.
PAYLOAD_VERSION = 1

#: Keys no payload may carry, at any depth (§2c rule 2).
FORBIDDEN_KEYS = frozenset(
    {"confirmation_token", "idempotency_key", "approval_url"}
)

#: X's own hosts (its registry entry's ``web_hosts``) — a reply's "Reply on X"
#: intent link must land on one (``_x_link``: X alone has the intent composer).
X_HOSTS = networks.hosts("x")
#: Every network's post-page hosts — a card's "View on …" link must land on
#: one (each registry entry's ``web_hosts``). ``_bridge.js`` carries the same
#: union, written in when the card is built (``build._bridge_js``).
POST_HOSTS = networks.post_hosts()

#: The call arguments a card may replay, per tool — filters and scope only.
#: ``cursor`` is never carried: a card pages from ``next_cursor``. Only the
#: tools a card may call back (``WIDGET_READ_TOOLS``) are named.
ARG_KEYS: dict[str, tuple[str, ...]] = {
    "list_posts": (
        "limit", "days", "since", "until", "q", "connection_id", "sort", "include_total", "refresh", "selection", "post_id",
    ),
    "search_posts": (
        "query", "limit", "min_similarity", "days", "since", "until", "connection_id", "refresh",
    ),
    "list_scheduled": ("status", "connection_id", "since", "until", "limit", "tag", "include"),
    "list_received_replies": (
        "connection_id", "unanswered_only", "days", "since", "until", "post_id",
        "run_id", "include_low_quality", "under_my_posts_only", "limit", "refresh", "selection", "q", "author", "reply_id", "full_context",
    ),
    "list_replies": (
        "limit", "days", "since", "until", "q", "connection_id", "sort",
        "include_total", "parent_post_id", "refresh",
    ),
    "get_image_generation": ("generation_id", "wait_s"),
    "get_video_generation": ("generation_id", "wait_s"),
}

#: The longest string each replayed key may carry — the tool's OWN schema limit
#: (``Field(max_length=…)``; a ``Literal`` key: its longest value); for a list
#: key (``list_scheduled``'s ``include``) the most items it takes, each a
#: string of at most ``ARG_ITEM_MAX_LEN``. A string or list
#: key missing here is never replayed. A longer value is DROPPED, never cut: a
#: cut ``query`` would make "Load more" re-run a different search. The test
#: pins every number to the tool's signature (``test_widget_payloads.py``);
#: ``_bridge.js`` carries the same map (``ARG_MAX_LEN``, lint test).
ARG_MAX_LEN: dict[str, dict[str, int]] = {
    "list_posts": {"since": 40, "until": 40, "q": 200, "connection_id": 36, "sort": 10, "selection": 8, "post_id": 200},
    "search_posts": {"query": 500, "since": 40, "until": 40, "connection_id": 36},
    "list_scheduled": {"status": 9, "connection_id": 36, "since": 40, "until": 40, "tag": 40, "include": 2},
    "list_received_replies": {
        "connection_id": 36, "since": 40, "until": 40, "post_id": 200, "run_id": 36, "selection": 8, "q": 200, "author": 256, "reply_id": 200,
    },
    "list_replies": {
        "since": 40, "until": 40, "q": 200, "connection_id": 36, "sort": 10,
        "parent_post_id": 100,
    },
    "get_image_generation": {"generation_id": 36},
    "get_video_generation": {"generation_id": 36},
}

#: The longest item of a replayed list (``include``: "published").
ARG_ITEM_MAX_LEN = 40

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SNOWFLAKE = re.compile(r"^[0-9]{1,25}$")


def _str(value: Any, cap: int = 64) -> Optional[str]:
    return value[:cap] if isinstance(value, str) and value else None


def _int(value: Any) -> Optional[int]:
    """An int that is not a bool, else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _num(value: Any, digits: int = 2) -> Optional[float]:
    """A finite number rounded to ``digits``, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return round(number, digits) if number == number and abs(number) != float("inf") else None


def _uuid(value: Any) -> Optional[str]:
    """``value`` when it is a UUID string — the only id a card may hand back."""
    return value.lower() if isinstance(value, str) and _UUID.match(value) else None


def _handle(value: Any) -> Optional[str]:
    """An X handle (``@`` stripped) when it has X's own shape, else None."""
    return _social_handle(value, "x")


def _social_handle(value: Any, platform: Optional[str]) -> Optional[str]:
    """A display-only handle, valid for its network (its registry entry's
    ``handle_pattern``; ``networks.display_handle``). The card writes it with
    textContent; it is never used to build a link or a tool argument."""
    return networks.display_handle(platform, value)


def _acting_platform(body: dict) -> Optional[str]:
    acting = body.get("acting_as")
    return next(
        (name for name in networks.publish_platforms() if isinstance(acting, dict) and acting.get(name)), None
    )


def _snowflake(value: Any) -> Optional[str]:
    """An X status id (digits only), else None."""
    text = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
    return text if isinstance(text, str) and _SNOWFLAKE.match(text) else None


def _x_link(url: Any) -> Optional[str]:
    """``url`` when it is an https link on X's own hosts, else None.

    Python and the browser disagree on some URLs: WHATWG reads ``\\`` as ``/``,
    so ``https://evil.com\\@x.com/a`` is ``x.com`` to ``urlsplit`` and
    ``evil.com`` to the iframe. Anything either parser could read two ways — a
    backslash, userinfo, a port, whitespace — is dropped, not argued with.
    """
    if not isinstance(url, str) or "\\" in url or any(c.isspace() for c in url):
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or "@" in parts.netloc:
        return None
    try:
        if parts.port is not None:
            return None
    except ValueError:
        return None
    return url if parts.hostname in networks.hosts("x") else None


def _post_link(url: Any) -> Optional[str]:
    """``url`` when it is an https link on a publishing platform's own hosts
    (``_x_link``'s parsing rules), else None."""
    if not isinstance(url, str) or "\\" in url or any(c.isspace() for c in url):
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or "@" in parts.netloc:
        return None
    try:
        if parts.port is not None:
            return None
    except ValueError:
        return None
    return url if parts.hostname in networks.post_hosts() else None


def _link_platform(url: Optional[str]) -> Optional[str]:
    """Which platform a ``_post_link`` lands on."""
    return networks.platform_of_host(urlsplit(url).hostname if url else None)


def _thumbnail(item: dict) -> Optional[str]:
    """The first media URL, only when the card's CSP would load it."""
    urls = item.get("media_urls")
    first = urls[0] if isinstance(urls, list) and urls else None
    if not isinstance(first, str):
        return None
    return first if csp_allows(first) else None


def _media_source_link(url: Any) -> Optional[str]:
    """A saved media URL only when both browser and CSP allow its exact origin.

    The media tool fetched and verified this URL before the card is built. The
    card still refuses userinfo, ports, backslashes and ambiguous whitespace.
    """
    if not isinstance(url, str) or len(url) > 2048 or "\\" in url or any(c.isspace() for c in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.password or "@" in parts.netloc:
        return None
    try:
        if parts.port is not None:
            return None
    except ValueError:
        return None
    return url if csp_allows(f"https://{parts.hostname}") else None


def _args(tool: str, arguments: Optional[dict]) -> dict:
    """The call's replayable filters — scalars and short string lists, named in ``ARG_KEYS``.

    Each value is exactly what the tool accepted: a string over the tool's own
    limit (``ARG_MAX_LEN``) is dropped whole, never truncated."""
    out: dict = {}
    caps = ARG_MAX_LEN.get(tool, {})
    for key in ARG_KEYS.get(tool, ()):
        value = (arguments or {}).get(key)
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str) and value and len(value) <= caps.get(key, 0):
            out[key] = value
        elif isinstance(value, list) and 0 < len(value) <= caps.get(key, 0) and all(
            isinstance(v, str) and v and len(v) <= ARG_ITEM_MAX_LEN for v in value
        ):
            out[key] = list(value)
    if "refresh" in ARG_KEYS.get(tool, ()):
        out["refresh"] = False  # Cards cannot start a charged archive refresh.
    return out


def _account(body: dict) -> dict:
    """``{"handle": ...}`` — the account's handle only (``acting_as`` keys it
    by platform); the Postory email in ``acting_as.postory`` is not the card's
    to show."""
    acting = body.get("acting_as")
    handle = None
    if isinstance(acting, dict):
        handle = next((acting[n] for n in networks.publish_platforms() if acting.get(n)), None)
    account = body.get("account")
    if not handle and isinstance(account, dict):
        handle = account.get("handle")
    return {"handle": _str(handle)} if _str(handle) else {}


def _credits(value: Any) -> Optional[float]:
    """A credit amount the card may name: a positive finite number, else None."""
    number = _num(value)
    return (int(number) if number == int(number) else number) if number and number > 0 else None


def _freshness(body: dict) -> dict:
    """When the archive under this page was refreshed, and what this read paid.

    ``stale`` and ``as_of`` always (as_of: the account's last refresh — fresh,
    ``last_refreshed_at``; stale, the served stream's ``last_refresh_at``); then
    what ``auto_refresh.annotate`` put on the block: ``refreshed`` (this read
    refreshed the account and it landed) with ``credits`` (its charge, only when
    above 0: the hour's cache is free and says nothing about price);
    ``refreshing`` (still walking when the read answered); ``needs_credit`` (the
    refresh's price, when there was no credit for it). ``_kit.js``
    ``raw.freshness`` reads the same keys from a tool's own JSON. The user's own
    replies: ``newest_saved`` (``newest_saved_reply_at``, "" when none) is the
    age a card shows instead of ``as_of`` (no refresh walks them).
    """
    block = body.get("freshness")
    if not isinstance(block, dict):
        return {}
    as_of = block.get("last_refreshed_at")
    if not as_of:
        # A stale block keys its stamp by stream (posts, replies, received …);
        # every stream carries the account's one refresh stamp.
        as_of = next((s.get("last_refresh_at") for s in block.values()
                      if isinstance(s, dict) and isinstance(s.get("last_refresh_at"), str)), None)
    out: dict = {"stale": bool(block.get("stale"))}
    if isinstance(as_of, str):
        out["as_of"] = as_of[:40]
    if "newest_saved_reply_at" in block:
        out["newest_saved"] = _str(block["newest_saved_reply_at"], 40) or ""
    refreshed = block.get("refreshed")
    if isinstance(refreshed, dict) and refreshed.get("failed") is not True:
        out["refreshed"] = True
        charged = _credits(refreshed.get("credits_charged"))
        if charged is not None:
            out["credits"] = charged
    if isinstance(block.get("refreshing"), dict):
        out["refreshing"] = True
    needs = block.get("refresh_needs_credit")
    if isinstance(needs, dict) and _credits(needs.get("price")) is not None:
        out["needs_credit"] = _credits(needs.get("price"))
    return out


def _blocks(body: dict) -> list:
    """The freshness block(s) under this page: the answer's, or each
    ``accounts`` entry's on a read over every account."""
    if isinstance(body.get("freshness"), dict):
        return [body["freshness"]]
    accounts = body.get("accounts") if isinstance(body.get("accounts"), list) else []
    return [a.get("freshness") if isinstance(a, dict) else None for a in accounts]


def _holds_nothing(block) -> bool:
    """A stream never imported that holds no row at all (``saved`` all 0)."""
    if not isinstance(block, dict) or block.get("initial_import_needed") is not True:
        return False
    saved = block.get("saved")
    return isinstance(saved, dict) and not any(
        isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in saved.values()
    )


def _import_needed(body: dict) -> bool:
    """True only when the account(s) under this page hold NOTHING of the
    stream and no import is walking — the card then says "not imported yet".
    An archive that holds rows says "No posts match" when a filter found none
    (an X archive two-thirds imported, read with q=tea, said "isn't
    imported yet": ``initial_import_needed`` only says no FULL import ran)."""
    blocks = _blocks(body)
    return bool(blocks) and all(_holds_nothing(b) and not b.get("refreshing") for b in blocks)


def _importing(body: dict) -> bool:
    """Nothing held yet and the first import is walking now."""
    blocks = _blocks(body)
    return bool(blocks) and all(_holds_nothing(b) for b in blocks) and any(
        b.get("refreshing") for b in blocks
    )


def _compact(row: dict) -> dict:
    """``row`` without its None values."""
    return {k: v for k, v in row.items() if v is not None}


def caller_id(user_id=None):
    """The caller: the middleware's verified one, else this call's token, else
    None (a test, the harness's fixtures)."""
    from uuid import UUID

    if user_id is not None:
        return user_id if isinstance(user_id, UUID) else UUID(str(user_id))
    from app.mcp.auth import resolve_caller

    try:
        return resolve_caller().user_id
    except Exception:  # noqa: BLE001 — no caller
        return None


def caller_tz(user_id=None) -> Optional[str]:
    """The caller's own clock (``calendar_timezone.user_zone``: the zone the
    web app saved for them, UTC when none), or None without a caller."""
    caller = caller_id(user_id)
    if caller is None:
        return None
    from sqlalchemy.orm import load_only

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    db = SessionLocal()
    try:
        user = db.query(User).options(load_only(User.id, User.calendar_preferences)).filter(
            User.id == caller).first()
        return user_zone(user)[0] if user is not None else None
    finally:
        db.close()


#: What :func:`stamp_clock` adds to any card's payload, beside its builder's own keys.
CLOCK_KEYS = frozenset({"tz", "region"})


def stamp_clock(payload: dict, user_id=None) -> dict:
    """Every card draws its times on ONE clock, the user's:
    ``tz`` (the builder's when it read one, its period's, else the caller's saved zone) and
    ``region`` (that zone's country, ``user_time.region_of``), which the
    bridge adopts for every date and time the card shows — the 12- or 24-hour
    form is that country's. Never raises: a failed read leaves the payload."""
    from app.mcp.user_time import region_of

    period = payload.get("period") if isinstance(payload.get("period"), dict) else {}
    tz = payload.get("tz") or period.get("tz")  # the performance card's period names its zone
    if not isinstance(tz, str) or not tz:
        try:
            tz = caller_tz(user_id)
        except Exception:  # noqa: BLE001 — the card keeps the host's clock
            tz = None
    if isinstance(tz, str) and 0 < len(tz) <= 64:
        payload["tz"] = tz
        region = region_of(tz)
        if region:
            payload["region"] = region
    return payload


def find_forbidden(node: Any, path: str = "") -> list[str]:
    """Every path in ``node`` whose key is in ``FORBIDDEN_KEYS`` (tests + guard)."""
    hits: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            where = f"{path}.{key}" if path else str(key)
            if key in FORBIDDEN_KEYS:
                hits.append(where)
            hits.extend(find_forbidden(value, where))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            hits.extend(find_forbidden(value, f"{path}[{index}]"))
    return hits


__all__ = [
    "ARG_KEYS",
    "ARG_MAX_LEN",
    "CLOCK_KEYS",
    "FORBIDDEN_KEYS",
    "PAYLOAD_VERSION",
    "X_HOSTS",
    "caller_id",
    "caller_tz",
    "find_forbidden",
    "stamp_clock",
]


def _selection(body: dict) -> Optional[dict]:
    value = body.get("selection")
    if not isinstance(value, dict) or value.get("mode") not in ("latest", "unique"):
        return None
    if value.get("status") not in ("matched", "ambiguous", "not_found"):
        return None
    filters = value.get("filters") if isinstance(value.get("filters"), dict) else {}
    return {"mode": value["mode"], "status": value["status"],
            "hint": _str(value.get("hint"), 300),
            "filters": {k: v for k, v in filters.items()
                        if k in {"q", "author", "post_id", "reply_id", "since", "until",
                                 "unanswered_only", "include_low_quality", "include_unavailable",
                                 "under_my_posts_only", "run_id"}
                        and (v is None or isinstance(v, (str, bool)))}}
