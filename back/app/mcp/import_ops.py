"""What the import tools DO — the DB half of ``tools_import``.

The import product is gone: one
**refresh** of one connected account — the last 90 days of posts with their
counts (at most 200), the profile with its follower count, the comments under
the last week's posts — costs 1 credit, and within an hour of the last
successful refresh every reader gets that data free
(``x_data.refresh.start_refresh``, THE entry, called here with ``trigger="mcp"``).
The tool names stay while the Claude directory review runs; what they do:

* ``preflight_import`` — :func:`run_preflight`: the price, whether a refresh
  now would charge it (``charge_now``), the cache's end and what a refresh
  fetches. Mints nothing: there is no token any more;
* ``start_import`` — :func:`run_start`: the refresh (cached → 0, a live one
  joined → 0 extra, else 1 credit held, settled 1 when the data landed, 0 on
  a failure). The tool waits for it (``tools_import``);
* the retired shapes — a full import (``mode="import"``, the ``*_count``
  arguments), one post's thread (``post_ids``), a confirmation token and the
  auto-update settings — are refused by name with the replacement
  (product decisions 3.3; ``errors.RETIRED_PARAMS``, :func:`retired_mode`,
  :func:`retired_settings`).

Product decisions 3.8: a refresh is billed like an update import was —
stated in the answer, no separate yes.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.mcp.common import ARCHIVE_PLATFORMS, iso, read_connections
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.edition_text import sold


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _credits(value):
    """Two decimals, ``null`` for an unlimited plan — ``publish_ops._credits``.

    Credits are summed floats, so a balance arrives as ``1670.1799999999998``
    and a model reads it out verbatim; a non-finite value (no ceiling at all)
    stays ``null`` rather than becoming a number.
    """
    from math import isfinite

    if isinstance(value, float):
        return round(value, 2) if isfinite(value) else None
    if isinstance(value, Decimal):
        return round(float(value), 2)
    return value


def price() -> float:
    """What one refresh costs (``plans.CREDIT_COST_CHANNEL_REFRESH``)."""
    from app.services.x_data import pricing

    return float(pricing.hold_for("refresh", "mcp"))


def what_it_fetches(platform: Optional[str]) -> str:
    """One sentence an agent relays: what a refresh of this account reads."""
    from app.mcp.accounts import platform_name
    from app.services.x_data.classify import RECEIVED_PLATFORMS
    from app.services.x_data.execute import REFRESH_DAYS, REFRESH_MAX_POSTS
    from app.services.x_data.received_anchors import DEFAULT_WINDOW_DAYS

    parts = [
        f"posts of the last {REFRESH_DAYS} days with their counts (at most "
        f"{REFRESH_MAX_POSTS})",
        "the profile with its follower count",
    ]
    if platform in RECEIVED_PLATFORMS:
        parts.append(f"the comments under the last {DEFAULT_WINDOW_DAYS} days' posts")
    return f"From {platform_name(platform)}: " + ", ".join(parts[:-1]) + f" and {parts[-1]}."


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #
def credit_limit(*, needed, available) -> McpFailure:
    """THE ``credit_limit`` body of a refresh the balance cannot pay."""
    from app.mcp.links import buy_hint, buy_url

    return McpFailure(
        "A refresh costs 1 credit and this Postory account has none left. " + buy_hint(),
        code="credit_limit",
        credits_needed=_credits(needed),
        credits_available=_credits(available),
        buy_url=buy_url(),
    )


def provider_busy() -> McpFailure:
    from app.services.x_read_capacity import BUSY_MESSAGE

    return McpFailure(BUSY_MESSAGE, code="provider_busy")


def refresh_failure(exc: Exception, *, needed, available) -> McpFailure:
    """``start_refresh``'s refusals in MCP codes (its docstring lists them)."""
    from app.services.guest_guard_core import AtCapacity
    from app.services.plan_limits import LimitExceeded
    from app.services.x_data import refresh, runs

    if isinstance(exc, LimitExceeded):
        if exc.code == "credit_limit":
            return credit_limit(needed=needed, available=available)
        from app.mcp.errors import error_body
        from app.mcp.links import purchase_links_allowed

        if purchase_links_allowed():
            return McpFailure(exc.upgrade_message, code=exc.code)
        body = error_body(exc)
        return McpFailure(body.pop("message"), **body)
    if isinstance(exc, AtCapacity):
        return provider_busy()
    if isinstance(exc, runs.ActiveRunConflict):
        return McpFailure(
            "A writing-profile rebuild is running for this account; its data can "
            "be refreshed once it ends, in about a minute.",
            code="import_active",
        )
    if isinstance(exc, (refresh.RefreshNotSupported, runs.XUserIdMissing)):
        return McpFailure(
            "This account has nothing Postory can refresh; reconnecting it "
            "in Postory restores the account id a refresh reads.",
            code="reconnect_required",
        )
    raise exc


#: A full import's ``mode`` (``preflight_import``/``start_import``).
_RETIRED_IMPORT = (
    f"Full imports are retired: Postory refreshes an account as a whole{sold('')} "
    "— start_import with no mode."
)


def retired_mode(mode: Optional[str]) -> None:
    """Refuse ``mode="import"``; ``update``, ``metrics`` and none mean the refresh."""
    if mode == "import":
        raise McpFailure(
            _RETIRED_IMPORT, code="parameter_retired", parameter="mode",
            use_tool="start_import", message_id="import_retired",
        )


def retired_settings() -> McpFailure:
    """``update_import_settings``: automatic updates are gone."""
    return McpFailure(
        "Automatic updates are retired: nothing refreshes an account in the "
        "background. start_import refreshes it, and a read of data "
        "older than an hour refreshes it.",
        code="parameter_retired", use_tool="start_import",
        message_id="autoupdate_retired",
    )


# --------------------------------------------------------------------------- #
# preflight_import
# --------------------------------------------------------------------------- #
def run_preflight(caller, connection_id: Optional[UUID]) -> dict:
    """The price of a refresh of one account, and whether one now would charge it."""
    from app.mcp.links import buy_url
    from app.services.plan_limits import credits_remaining
    from app.services.x_data import refresh

    db = _session()
    try:
        connection = read_connections(
            db, caller, connection_id, platforms=ARCHIVE_PLATFORMS
        )[0]
        user = require_writer(db, caller)
        stamp = refresh.refreshed_at(db, connection)
        cached = refresh.is_fresh(stamp)
        cost = price()
        balance = credits_remaining(db, user)
        body = {
            "account": {
                "id": str(connection.id),
                "platform": connection.platform,
                "handle": connection.platform_username,
            },
            "price": cost,
            # A refresh now: 0 inside the cache, else the price.
            "charge_now": 0.0 if cached else cost,
            "refreshed_at": iso(stamp),
            "cached_until": iso(stamp + refresh.CACHE_TTL) if stamp is not None else None,
            "what_it_fetches": what_it_fetches(connection.platform),
            "credits_available": _credits(balance),
            "note": PREFLIGHT_NOTE,
            "hint_id": "refresh_price",
        }
        if not cached and balance is not None and balance < cost and (url := buy_url()):
            body["buy_url"] = url
        return body
    finally:
        db.close()


PREFLIGHT_NOTE = (
    "start_import refreshes this account for the price; until cached_until it "
    "returns the data already refreshed at no charge. Reads of data older than "
    "an hour refresh it the same way, stated in their answer."
)


# --------------------------------------------------------------------------- #
# start_import
# --------------------------------------------------------------------------- #
def run_start(caller, connection_id: Optional[UUID]) -> dict:
    """Refresh one account for the caller: the cache, the live run, or a new 1-credit run."""
    from app.services.plan_limits import credits_remaining
    from app.services.x_data import refresh

    db = _session()
    try:
        user = require_writer(db, caller)
        connection = read_connections(
            db, caller, connection_id, platforms=ARCHIVE_PLATFORMS
        )[0]
        balance = credits_remaining(db, user)
        try:
            result = refresh.start_refresh(db, connection, trigger="mcp", user=user)
        except McpFailure:
            raise
        except Exception as exc:  # noqa: BLE001 — mapped, or re-raised there
            db.rollback()
            raise refresh_failure(exc, needed=price(), available=balance) from exc
        body = result.payload()
        body["account"] = {
            "id": str(connection.id), "platform": connection.platform,
            "handle": connection.platform_username,
        }
        if result.cached:
            body["note"] = CACHED_NOTE
        elif result.joined:
            body["note"] = JOINED_NOTE
        # What THIS call holds until the run settles: its own run's hold, 0
        # when it joined one (``credits_charged`` stays 0 until then).
        body["credits_held"] = (
            0.0 if result.cached or result.joined else float(result.run.credit_budget or 0)
        )
        return body
    finally:
        db.close()


#: The cache answered: nothing ran, nothing was charged.
CACHED_NOTE = (
    "This account was refreshed under an hour ago (refreshed_at), so that data "
    f"was returned{sold(' and nothing was charged; the next refresh is charged from', '; the next refresh runs from')} "
    "next_free_at."
)
#: A refresh already walking this account (the app, a read, another call).
JOINED_NOTE = (
    "A refresh of this account was already under way; this call waits on it "
    "and is not charged again."
)
#: Landed (``landed_body``).
LANDED_NOTE = (
    "The refresh ran: new counts what it saved, and credits_charged is what it "
    "cost (the price when the data landed, 0 when it failed)."
)
#: Still walking at the wait's end.
RUNNING_NOTE = (
    "A refresh is under way and holds 1 credit, charged only if the data "
    "lands; this answer is the archive before it. get_import_run with run_id "
    "shows what landed and the credits charged."
)


def landed_body(started: dict, body: dict) -> dict:
    """``start_import``'s answer once its run is terminal (``body`` is ``run_get``'s)."""
    out = {
        **{k: started[k] for k in ("run_id", "account", "cached", "joined") if k in started},
        "status": body.get("status"),
        "new": body.get("new") or {},
        "credits_charged": body.get("credits_charged"),
        "note": LANDED_NOTE,
    }
    if body.get("error_code"):
        out["error_code"] = body["error_code"]
        out["error_label"] = (body.get("result") or {}).get("error_label")
    return out


def pending_charge(amount) -> Optional[str]:
    """What a live run will cost, in words — None when it holds nothing.

    A live run's ``credits_charged`` is 0 until it lands, which reads as "free";
    this says the truth instead.
    """
    n = float(amount or 0)
    if n <= 0:
        return None
    words = "1 credit" if n == 1 else f"{n:g} credits"
    return f"{words} when it completes (0 if it fails)"


def running_body(started: dict) -> dict:
    """Still walking at the wait's end; a joined run keeps its own note."""
    if started.get("joined"):
        return {**started, "status": "running"}
    out = {
        **{k: v for k, v in started.items() if k not in ("note", "hint_id")},
        "status": "running",
        "note": RUNNING_NOTE, "hint_id": "refresh_running_start",
    }
    charge = pending_charge(started.get("credits_held"))
    if charge:
        out.pop("credits_charged", None)
        out["charge"] = charge
    return out


__all__ = [
    "credit_limit",
    "landed_body",
    "pending_charge",
    "price",
    "provider_busy",
    "refresh_failure",
    "retired_mode",
    "retired_settings",
    "run_preflight",
    "run_start",
    "running_body",
    "what_it_fetches",
]
