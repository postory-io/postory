"""What a run on a non-X connection does differently.

Kept out of ``execute.py`` (at its cap): the walk and the landing are shared,
and only two things depend on the platform —

* **the token** (Threads, Instagram, Facebook Pages — :data:`TOKEN_READ_PLATFORMS`):
  a Threads token inside its 7-day refresh window is extended first, as the
  web's publish path does (``token_refresh.ensure_threads_token_fresh``); one
  already past its recorded expiry is still tried, because Meta's answer is the
  truth and the recorded date can lag a refresh. An Instagram Login token is
  kept fresh the same way (``token_refresh_instagram``); a Page token does not
  expire. A 190/102 from Meta lands the run ``token_expired`` and marks the
  connection — Threads ``expired``, Instagram and Facebook ``revoked``
  (``meta_oauth.mark_token_dead``) — the reconnect prompt, never "could not
  reach". Bluesky reads the public AppView and needs no token at all;
* **the words** a failed run lands with: the platform's own name, never "X".

The price is not one of them: a refresh costs 1 credit on every network
(``pricing.hold_for``).
"""

from __future__ import annotations

from datetime import datetime, timezone

from .classify import ARCHIVE_PLATFORMS
from .page_types import USER_UNAVAILABLE
from .pages_platform import TOKEN_EXPIRED
from app.edition_text import sold
from app.services import x_read_capacity



async def _threads_usable(db, connection) -> bool:
    from app.services.token_refresh import _in_refresh_window, ensure_threads_token_fresh

    if _in_refresh_window(connection, datetime.now(timezone.utc)):
        return await ensure_threads_token_fresh(connection, db)
    return True


async def _tiktok_usable(db, connection) -> bool:
    from app.services.token_refresh_tiktok import ensure_tiktok_token_fresh

    return await ensure_tiktok_token_fresh(connection, db)


async def _pinterest_usable(db, connection) -> bool:
    from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh

    return await ensure_pinterest_token_fresh(connection, db)


async def _instagram_usable(db, connection) -> bool:
    from app.services.token_refresh_instagram import ensure_instagram_token_fresh

    return await ensure_instagram_token_fresh(connection, db)


async def _page_usable(db, connection) -> bool:
    return True  # a Page token does not expire; Meta's answer is the truth


async def _x_usable(db, connection) -> bool:
    """The X token as ``x_connector_read.read_token`` takes it: refreshed first; one X could not be
    reached for is tried (the walk's own 401 tells)."""
    from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh
    from app.services.x_connector_auth import x_requires_reauth

    if x_requires_reauth(connection) or connection.token_status not in (None, "valid"):
        return False
    try:
        return await ensure_x_token_fresh(connection, db)
    except XTokenRefreshTransient:
        return True


def _mark_expired(db, connection) -> None:
    if connection.token_status != "expired":
        connection.token_status = "expired"
        db.commit()


def _mark_dead(db, connection) -> None:
    from app.services.connectors.meta_oauth import mark_token_dead

    if connection.token_status != "revoked":
        mark_token_dead(db, connection)


#: The archive platforms whose refresh reads with the user's own token: how a
#: token is made usable before the walk, and how a refused one is marked.
#: Bluesky reads its public AppView and needs no live grant. X reads with the
#: account's own token where ``x_read_capacity.READS_WITH_ACCOUNT_TOKEN`` says
#: so (the open edition); the cloud reads it through its data provider, so a
#: reconnect never blocks its X refresh.
_TOKENS = {
    "tiktok": (_tiktok_usable, _mark_expired),
    "threads": (_threads_usable, _mark_expired),
    "instagram": (_instagram_usable, _mark_dead),
    "facebook": (_page_usable, _mark_dead),
    "pinterest": (_pinterest_usable, _mark_expired),
}
if x_read_capacity.READS_WITH_ACCOUNT_TOKEN:
    _TOKENS["x"] = (_x_usable, _mark_expired)
TOKEN_READ_PLATFORMS = frozenset(_TOKENS)


def platform_name(platform) -> str:
    """The network's name in a run's words (its registry label)."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider.label if provider is not None else str(platform or "").title()


def walkable(connection) -> bool:
    """A connection a run can walk: an archive platform with a platform user id."""
    return (
        connection is not None
        and connection.platform in ARCHIVE_PLATFORMS
        and bool(connection.platform_user_id)
    )


async def land_if_token_dead(db, run_id, connection) -> bool:
    """Land the run ``token_expired`` when its token is known dead."""
    if await token_usable(db, connection):
        return False
    from .runs import finalize_run

    finalize_run(
        db, run_id, status="failed", error_code=TOKEN_EXPIRED,
        error_message=token_expired_message(connection.platform)[0],
    )
    return True


def failure_words(db, connection, failed, unavailable: tuple[str, str]):
    """``(error_code, (run words, connection words))`` for a run whose every
    stream failed: X's own unavailable answer, a refused token, or unreachable."""
    if all(o.stop_reason == USER_UNAVAILABLE for o in failed):
        return USER_UNAVAILABLE, unavailable
    # A walker that marks its own connection (X's, ``pages``) still lands the
    # reconnect words once it has: its stop says the token was refused.
    marked_by_walk = connection.token_status == "expired" and any(token_refused(o) for o in failed)
    if mark_token_expired(db, connection, failed) or marked_by_walk:
        return TOKEN_EXPIRED, token_expired_message(connection.platform)
    return "fetch_failed", unreachable_message(connection.platform)


async def token_usable(db, connection) -> bool:
    """False only when the token is known dead before any request."""
    if connection.platform not in TOKEN_READ_PLATFORMS:
        return True
    if not connection.access_token or connection.token_status in ("refresh_failed", "revoked"):
        return False
    usable, _mark = _TOKENS[connection.platform]
    return await usable(db, connection)


def token_expired_message(platform) -> tuple[str, str]:
    """``(run, connection)`` words for a run whose token Meta refused."""
    name = platform_name(platform)
    return (
        f"{name} needs to be reconnected before Postory can read this account. "
        f"Nothing was imported{sold(' and nothing was charged')}.",
        f"{name} needs to be reconnected.",
    )


def unreachable_message(platform) -> tuple[str, str]:
    name = platform_name(platform)
    return (
        f"Could not reach {name}. Nothing was imported{sold(' and nothing was charged')}.",
        f"Could not fetch this account's posts from {name}.",
    )


def token_refused(outcome) -> bool:
    """A stream walk the provider stopped on the token: the stream's own
    ``stop_reason``, or — the received-replies walk, whose stream stop is its
    mode's (``caught_up``…) — a per-post walk's stop in
    ``details["walks"]`` (``received_stream.land_walk``). Codes only;
    X's walks never write ``token_expired`` there."""
    if outcome.stop_reason == TOKEN_EXPIRED:
        return True
    walks = (outcome.details or {}).get("walks")
    return isinstance(walks, dict) and TOKEN_EXPIRED in walks.values()


def mark_token_expired(db, connection, outcomes) -> bool:
    """Flag the connection when a walk was refused for its token. Returns whether."""
    if connection.platform not in TOKEN_READ_PLATFORMS:
        return False
    if not any(token_refused(o) for o in outcomes):
        return False
    _usable, mark = _TOKENS[connection.platform]
    mark(db, connection)
    return True


__all__ = [
    "TOKEN_READ_PLATFORMS",
    "failure_words",
    "land_if_token_dead",
    "mark_token_expired",
    "platform_name",
    "token_expired_message",
    "token_refused",
    "token_usable",
    "unreachable_message",
    "walkable",
]
