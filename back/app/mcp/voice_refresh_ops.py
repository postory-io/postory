"""What ``refresh_voice_profile`` DOES — the DB half of ``mcp/tools_voice.py``.

The app's "Refresh writing profile" for an AI app or an API key: the same entry
(``services/account_voice.start_voice_refresh``: the post minimum, a network with no
archive, a live data refresh refused, a live rebuild joined, a short balance refused
before any hold), the same ``voice`` run, the same 1 credit
(``pricing.hold_for("voice")``), charged only when a profile was built
(``account_voice.execute_voice_run``). Nothing rebuilds a profile by itself:
only this paid start, after the user's yes.

A paid start is two calls (product decisions 3.6, 3.8; ``image_ops`` is the
precedent):

* :func:`quote` checks what a start would check, prices it, says what the rebuild
  replaces and keeps, and mints a single-use chat-approved confirmation
  (``confirm_store``, kind ``voice``) bound to the user, the grant, the account and
  the price;
* :func:`start` spends it after the user's yes. Every refusal is read from the
  unspent record (``peek``) before the token is consumed; a replay of the same token
  from the same grant answers the run it started (the new run carries a key derived
  from the token and the grant; a joined run is remembered in Redis), never a second
  charge; another grant, or another account sent beside it, is a mismatch.

The build runs detached from the call (``account_voice.spawn_voice_run``), so a
client that drops the call still gets its run landed and settled.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from app.mcp import confirm_store
from app.mcp.common import ARCHIVE_PLATFORMS, iso, read_connections
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.mcp.import_ops import _credits, _session, refresh_failure
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: The namespace a token's run key is derived in.
NAMESPACE_VOICE = uuid5(NAMESPACE_URL, "https://postory.io/mcp/refresh_voice_profile")
#: A joined run, by token (``_remember``): long enough for any client's retry.
_JOINED_PREFIX = "mcp:voice:joined:"
_JOINED_TTL_S = 24 * 3600

QUOTE_NOTE = (
    "Show the user the price and what the rebuild replaces; call refresh_voice_profile "
    "with only this confirmation_token after an explicit yes."
)
RUNNING_NOTE = (
    f"The rebuild is running{sold(' and holds 1 credit, charged only if a profile is built')}; "
    "get_import_run with run_id follows it."
)
BUILT_NOTE = "The writing profile was rebuilt; get_voice_profile reads it."
FAILED_NOTE = "The writing profile could not be built this time."
CANCELLED_NOTE = "The rebuild was cancelled."


def key_for(token: str, grant_id=None) -> UUID:
    """The run key one confirmation token maps to FOR ONE GRANT: a replay finds its
    run only from the grant that spent the token (a replay from another
    grant answered the first grant's run). The run carries no grant, so the key
    holds the binding past the record's 10 minutes."""
    material = f"{hashlib.sha256(token.encode()).hexdigest()}:{grant_id or ''}"
    return uuid5(NAMESPACE_VOICE, material)


def price() -> float:
    """What one rebuild costs (``plans.CREDIT_COST_VOICE_REFRESH``), as the app charges it."""
    from app.services.x_data import pricing

    return float(pricing.hold_for("voice", "mcp"))


def _account(connection) -> dict:
    return {"id": str(connection.id), "platform": connection.platform, "handle": connection.platform_username}


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #
def _credit_limit(needed, available) -> McpFailure:
    from app.mcp.links import buy_hint, buy_url

    return McpFailure(
        "Rebuilding the writing profile costs 1 credit and this Postory account has none left. "
        + buy_hint(),
        code="credit_limit", credits_needed=_credits(needed), credits_available=_credits(available),
        buy_url=buy_url(),
    )


def _needs_posts(exc) -> McpFailure:
    return McpFailure(
        f"This account has {exc.posts} posts with text in Postory; a writing profile needs at least "
        f"{exc.minimum}. start_import refreshes its posts from the network.",
        code="voice_needs_posts", posts=exc.posts, min_posts=exc.minimum, message_id="voice_needs_posts",
    )


def _data_refreshing() -> McpFailure:
    return McpFailure(
        "This account's data is refreshing; its writing profile can be rebuilt once that ends, "
        "in about a minute.",
        code="import_active",
    )


def failure(exc: Exception, *, available) -> McpFailure:
    """``start_voice_refresh``'s refusals in MCP codes (its docstring lists them)."""
    from app.services import account_voice
    from app.services.plan_limits import LimitExceeded
    from app.services.x_data import refresh, runs

    if isinstance(exc, account_voice.VoiceNeedsPosts):
        return _needs_posts(exc)
    if isinstance(exc, runs.ActiveRunConflict):
        return _data_refreshing()
    if isinstance(exc, (refresh.RefreshNotSupported, runs.XUserIdMissing)):
        return McpFailure(
            "Postory cannot read this account's posts; reconnecting it in Postory restores the "
            "account id the writing profile is built from.",
            code="reconnect_required",
        )
    if isinstance(exc, LimitExceeded) and exc.code == "credit_limit":
        return _credit_limit(price(), available)
    # A plan's own wall and the X provider's capacity: the refresh's words.
    return refresh_failure(exc, needed=price(), available=available)


def _check(db, connection, user) -> tuple[int, Optional[float], object]:
    """What a start would refuse, before any token is minted or spent:
    ``(posts, balance, live_voice_run)``. A live data refresh refuses; a live
    rebuild is returned (a start joins it, nothing charged again)."""
    from app.services import account_voice
    from app.services.x_data import refresh, runs

    try:
        posts = account_voice.require_voice_posts(db, connection)
        refresh.ensure_refreshable(connection)
    except McpFailure:
        raise
    except Exception as exc:  # noqa: BLE001 — mapped, or re-raised there
        raise failure(exc, available=None) from exc
    runs.fail_stale_runs(db, connection_id=connection.id)
    live = runs.active_run_for(db, connection.id)
    if live is not None and live.kind != "voice":
        raise _data_refreshing()
    balance = _spendable(db, user)
    if live is None and balance is not None and balance < price():
        raise _credit_limit(price(), balance)
    return posts, balance, live


def _spendable(db, user) -> Optional[float]:
    """What a hold may take (credits less open image holds); None when unlimited."""
    from app.services.x_data import runs

    left = runs._spendable(db, user)
    return _credits(float(left)) if left is not None else None


# --------------------------------------------------------------------------- #
# quote
# --------------------------------------------------------------------------- #
def _replaces(connection, posts: int) -> tuple[str, str]:
    """What the rebuild writes and what it leaves, read off the account
    (``connectors.analysis.enrich_bio_best_effort``: the automatic profile and bio,
    the posting language unless the user set it; never the user's own texts)."""
    from app.services.x_data.voice import VOICE_SAMPLE_POSTS

    replaces = (
        f"The automatic writing profile and bio, built by a model from the newest "
        f"{min(posts, VOICE_SAMPLE_POSTS)} posts; the posting language is read again from them "
        "unless the user set it."
    )
    own = []
    if not connection.voice_profile_auto and (connection.voice_profile_override or "").strip():
        own.append("the user's own writing-profile text (drafts keep following it)")
    if not connection.bio_auto_enabled and connection.bio_override is not None:
        own.append("the user's own bio (drafts keep following it)")
    keeps = "; ".join(own + ["the writer instructions and saved posts"])
    return replaces, keeps[0].upper() + keeps[1:] + "."


def quote(caller, connection_id: Optional[UUID]) -> dict:
    """Price one rebuild, check it can start, and mint the confirmation for it."""
    db = _session()
    try:
        connection = read_connections(db, caller, connection_id, platforms=ARCHIVE_PLATFORMS)[0]
        user = require_writer(db, caller)
        posts, balance, live = _check(db, connection, user)
        body = {
            "account": _account(connection),
            "price_credits": price(),
            "balance_credits": balance,
            "writing_profile_built_at": iso(connection.voice_refreshed_at),
        }
        if live is not None:
            # Nothing to approve: a start now would join this run at no charge.
            return {
                **body, "status": "running", "run_id": str(live.id),
                "note": "A rebuild of this account's writing profile is already running; "
                "get_import_run with run_id follows it. Nothing was started or charged.",
                "hint_id": "voice_already_running",
            }
        replaces, keeps = _replaces(connection, posts)
        record = {
            "kind": confirm_store.KIND_VOICE,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
            "connection_id": str(connection.id),
            "price_credits": price(),
        }
        return {
            **body,
            "status": "quote",
            "replaces": replaces,
            "keeps": keeps,
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "expires_in": confirm_store.CONFIRM_TTL_SECONDS,
            "approval_status": confirm_store.NEEDS_CHAT_YES,
            "note": QUOTE_NOTE,
            "hint_id": "voice_quote",
        }
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# start
# --------------------------------------------------------------------------- #
def _expired() -> McpFailure:
    return McpFailure(
        "This confirmation is expired or already used. Call refresh_voice_profile without a "
        "token for a new price, and show it to the user.",
        code="confirmation_expired", message_id="voice_token_expired",
    )


def _mismatch() -> McpFailure:
    return McpFailure(
        "That confirmation was not issued to this app for a writing-profile rebuild. Call "
        "refresh_voice_profile without a token for one.",
        code="confirmation_mismatch", message_id="voice_token_mismatch",
    )


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _remember(key: UUID, run_id) -> None:
    """A joined run, by its token's key, so a replay answers it (best effort: a lost
    entry answers ``confirmation_expired``, never a second run)."""
    try:
        _redis().set(_JOINED_PREFIX + str(key), str(run_id), ex=_JOINED_TTL_S)
    except Exception:  # noqa: BLE001
        logger.warning("voice_refresh_ops: could not remember joined run %s", run_id, exc_info=True)


def _replayed_run(db, user_id, key: UUID):
    """The run this token's key already started or joined, else None."""
    from app.models.x_import import XImportRun

    run = (
        db.query(XImportRun)
        .filter(XImportRun.user_id == user_id, XImportRun.idempotency_key == key)
        .one_or_none()
    )
    if run is not None:
        return run
    try:
        joined = _redis().get(_JOINED_PREFIX + str(key))
    except Exception:  # noqa: BLE001
        return None
    if not joined:
        return None
    joined = joined.decode() if isinstance(joined, bytes) else joined
    return db.query(XImportRun).filter(XImportRun.id == joined, XImportRun.user_id == user_id).one_or_none()


def start(caller, token: str, connection_id: Optional[UUID] = None) -> tuple[dict, Optional[str]]:
    """Spend a confirmation and start (or join) the rebuild. Commits.

    Returns ``(answer, run_id to execute)``: the second is set when the run is still
    pending, for the tool to spawn on its loop (``account_voice.spawn_voice_run``);
    a second spawn of one run is a no-op. ``connection_id``, when sent beside the
    token, must be the account the token priced.
    """
    from app.services import account_voice

    db = _session()
    try:
        key = key_for(token, caller.grant_id)
        # (1) A replay answers the run it started or joined, before the token is
        # touched — only to the grant that spent it (the key holds the grant) and
        # for the account it priced.
        existing = _replayed_run(db, caller.user_id, key)
        if existing is not None:
            if connection_id is not None and str(connection_id) != str(existing.social_connection_id):
                raise _mismatch()
            return {**_run_body(db, existing), "replayed": True}, None
        user = require_writer(db, caller)
        # (2) The record as minted: foreign or of another kind is a mismatch, also
        # once spent (another grant's replay inside its 10 minutes); dead or spent
        # is refused without burning it.
        peeked = confirm_store.peek(token)
        if peeked is None:
            raise _expired()
        expected = {
            "kind": confirm_store.KIND_VOICE,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
        }
        if any(peeked.get(k) != v for k, v in expected.items()) or not peeked.get("connection_id"):
            raise _mismatch()
        if connection_id is not None and str(connection_id) != peeked["connection_id"]:
            raise _mismatch()
        if peeked.get("state") != "approved":
            raise _expired()
        from app.mcp.accounts import archive_connection_by_id

        connection = archive_connection_by_id(db, caller, UUID(str(peeked["connection_id"])))
        if price() != peeked.get("price_credits"):
            raise McpFailure(
                "The price of a writing-profile rebuild changed after the quote, so nothing was "
                "started. Call refresh_voice_profile without a token for the new price.",
                code="quote_changed", message_id="voice_quote_changed",
            )
        _posts, balance, _live = _check(db, connection, user)
        db.rollback()  # the checks' snapshot ends before the start takes its locks
        # (3) Spend it, then start.
        if confirm_store.consume(token) is None:
            raise _expired()
        try:
            # Postory's own chat (``caller.in_app``) starts it as the chat, as auto_refresh does.
            trigger = "chat" if getattr(caller, "in_app", False) else "mcp"
            run = account_voice.start_voice_refresh(db, connection, user, trigger=trigger, idempotency_key=key)
        except McpFailure:
            raise
        except Exception as exc:  # noqa: BLE001 — mapped, or re-raised there
            db.rollback()
            raise failure(exc, available=balance) from exc
        joined = run.idempotency_key != key
        if joined:
            _remember(key, run.id)
        body = {**_run_body(db, run), "joined": joined}
        return body, (str(run.id) if run.status == "pending" else None)
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# the answer
# --------------------------------------------------------------------------- #
def read(caller, run_id: UUID) -> dict:
    """One voice run of this user's, as the start answers it."""
    from app.models.x_import import XImportRun

    db = _session()
    try:
        run = (
            db.query(XImportRun)
            .filter(XImportRun.id == run_id, XImportRun.user_id == caller.user_id)
            .one_or_none()
        )
        if run is None:
            raise McpFailure("That run was not found.", code="not_found")
        return _run_body(db, run)
    finally:
        db.close()


def _run_body(db, run) -> dict:
    """``run_id``, ``status`` (the run's: ``pending``/``running`` until it lands,
    then ``completed`` or ``failed``), the account, what it cost, and on success
    when the new profile was built."""
    from app.models.social_connection import SocialConnection
    from app.services.x_data import runs
    from app.mcp.import_ops import pending_charge

    connection = db.get(SocialConnection, run.social_connection_id) if run.social_connection_id else None
    body = {"run_id": str(run.id), "status": run.status}
    if connection is not None:
        body["account"] = _account(connection)
    if run.status not in runs.TERMINAL_STATUSES:
        charge = pending_charge(run.credit_budget)
        if charge:
            body["charge"] = charge
        else:
            body["credits_charged"] = 0.0
        body["note"] = RUNNING_NOTE
        body["hint_id"] = "voice_running"
        return body
    body["credits_charged"] = _credits(float(run.credits_charged or 0))
    if run.status == "completed":
        if connection is not None:
            body["writing_profile_built_at"] = iso(connection.voice_refreshed_at)
        body["note"] = BUILT_NOTE
        body["hint_id"] = "voice_built"
        body["next"] = "get_voice_profile"
        return body
    if run.error_code:
        body["error_code"] = run.error_code
    body["note"] = CANCELLED_NOTE if run.status == "cancelled" else FAILED_NOTE
    return body


__all__ = ["failure", "key_for", "price", "quote", "read", "start"]
