"""One channel refresh: the cache, the live run, the balance, the run.

One refresh = one connected account
= 1 credit on every network that has something to read — X, Threads, Bluesky.
LinkedIn has nothing to read: it is refused (:class:`RefreshNotSupported`) and
never charged. A refresh fetches the last 90 days of posts with their counts
(at most 200), the profile with its follower count and the comments under the
last week's posts (``execute._execute``).

:func:`start_refresh` is THE entry — the web route ``POST
/api/accounts/{id}/data/refresh`` (``trigger`` user | analytics), the chat and
the MCP tools (``chat`` | ``mcp``) all call it. Under the connection's write
fence (``write_fence.lock_connection``), in this order:

1. the last successful refresh started under :data:`CACHE_TTL` ago → that run
   is returned as the cache: ``cached=True``, 0 credits, no new row — for the
   chat and AI apps only. The web's "Refresh now" button passes
   ``reuse_fresh=False``: a press always reads the network,
   (the button works at any time);
2. a refresh is already live → that run is returned (``joined=True``), 0
   extra; a live voice rebuild refuses it (``runs.ActiveRunConflict``, the
   route's 409 ``refresh_active``);
3. the owner cannot pay the hold → ``CreditShortfall`` (``credit_limit``)
   BEFORE anything is inserted;
4. otherwise a new ``refresh`` run holding 1 credit is inserted and queued.

Only the connect-time refresh is free (``connect.run_connect_ingestion``,
``trigger="connect"``), and only as the network account's first successful
refresh for its user (:func:`free_refresh_used`) — a disconnect and reconnect
makes a new connection row, never a second free refresh;
there is no background refresh anywhere.

The account's ONE freshness stamp is :func:`refreshed_at`: when the last
successful refresh (or a pre-refresh connect) STARTED — the data is as of then.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.x_import import XImportRun

from . import runs
from .classify import ARCHIVE_PLATFORMS
from .execute import refresh_streams
from .write_fence import lock_connection

#: Within this long of the last successful refresh, the chat and AI apps read its data free.
CACHE_TTL = timedelta(hours=1)
#: A run that delivered — the posts and the profile landed; ``partial`` is one
#: whose comments did not. A run that did not deliver lands ``failed``
#: (``execute._land_undelivered``), so it never starts the hour's cache.
SUCCESS_STATUSES = ("completed", "partial")
#: Kinds whose success refreshes the account: a refresh, and a connect run
#: written before refreshes existed (history only; nothing creates one now).
REFRESH_KINDS = ("refresh", "connect")
#: The triggers a web client may name (chat and MCP call the service directly).
WEB_TRIGGERS = ("user", "analytics")


class RefreshNotSupported(ValueError):
    """This network has nothing a refresh could read (LinkedIn). Never charged."""

    code = "refresh_not_supported"


@dataclass
class PriceNotConfirmed(ValueError):
    """A new paid run would cost more than the caller's ``max_charge`` (the price the user
    confirmed; 0 when none was): nothing was written, the caller quotes ``price`` again."""

    code = "price_not_confirmed"

    def __init__(self, price: float):
        super().__init__(f"a refresh costs {price:g}")
        self.price = price


@dataclass
class RefreshResult:
    """What one refresh request got: a cache hit, a live run, or a new run."""

    run: XImportRun
    cached: bool
    joined: bool
    refreshed_at: Optional[datetime]
    credits_charged: float

    def payload(self) -> dict:
        """The JSON every caller answers with (route, chat, MCP)."""
        return {
            "run_id": str(self.run.id),
            "status": self.run.status,
            "cached": self.cached,
            "joined": self.joined,
            "refreshed_at": _iso(self.refreshed_at),
            "next_free_at": _iso(self.refreshed_at + CACHE_TTL) if self.cached else None,
            "credits_charged": self.credits_charged,
        }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _stamp(run: XImportRun) -> datetime:
    return run.started_at or run.created_at


def last_refresh(db: Session, connection_id) -> Optional[XImportRun]:
    """The account's newest successful refresh (or legacy connect), or None."""
    return (
        db.query(XImportRun)
        .filter(
            XImportRun.social_connection_id == connection_id,
            XImportRun.kind.in_(REFRESH_KINDS),
            XImportRun.status.in_(SUCCESS_STATUSES),
        )
        .order_by(XImportRun.started_at.desc().nulls_last(), XImportRun.created_at.desc())
        .first()
    )


def free_refresh_used(db: Session, connection) -> bool:
    """Whether the account already had its one free refresh.

    The free connect refresh is the network ACCOUNT's for its user — once per
    (user, platform, platform user id), ever — not the connection row's: a
    disconnect deletes the row, and its runs keep only ``ACCOUNT_KEY``
    (``runs.create_run`` stamps it on every run). So: a successful refresh of
    this account on another, deleted row, or one on ``connection`` itself
    (rows from before the stamp have only this) — on X too, so an unhealthy
    reconnect or a retry of a row that already walked once pays like any
    refresh; a failed first walk is no success and still retries free
    (one free refresh per account, strictly). The caller holds the
    connection fence (``write_fence.lock_connection``), keyed by the same
    account, so two connects racing cannot both read False.
    """
    if last_refresh(db, connection.id) is not None:
        return True
    stamped = db.query(XImportRun.id).filter(
        XImportRun.user_id == connection.user_id,
        XImportRun.kind.in_(REFRESH_KINDS),
        XImportRun.status.in_(SUCCESS_STATUSES),
        XImportRun.result_json[runs.ACCOUNT_KEY].astext == runs.account_key(connection),
        XImportRun.social_connection_id.is_distinct_from(connection.id),
    )
    return bool(db.query(stamped.exists()).scalar())


def refreshed_at(db: Session, connection) -> Optional[datetime]:
    """When the account's data was last refreshed (its run's start), or None."""
    last = last_refresh(db, connection.id)
    return _stamp(last) if last is not None else None


def is_fresh(stamp: Optional[datetime], now: Optional[datetime] = None) -> bool:
    """Whether data refreshed at ``stamp`` is still the free cache."""
    if stamp is None:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (now or _now()) - stamp < CACHE_TTL


def ensure_refreshable(connection) -> None:
    """Raise :class:`RefreshNotSupported` (LinkedIn) or ``runs.XUserIdMissing``."""
    if connection.platform not in ARCHIVE_PLATFORMS:
        raise RefreshNotSupported(
            f"{connection.platform} has nothing a refresh can read"
        )
    if connection.platform == "tiktok":
        from app.services.coded_http_error import CodedHTTPException
        from app.services.networks.tiktok import PROVIDER

        if PROVIDER.capability_state(connection, "analytics") == "needs_reconnect":
            raise CodedHTTPException(403, detail="Reconnect TikTok to read account or video statistics.", code="tiktok_video_scope_missing")
    runs.ensure_readable(connection)


def start_refresh(
    db: Session,
    connection,
    *,
    trigger: str,
    user,
    idempotency_key=None,
    max_charge: Optional[float] = None,
    reuse_fresh: bool = True,
) -> RefreshResult:
    """Refresh ``connection`` for ``user`` — or hand back the cache or the live run.

    ``reuse_fresh=False`` (the "Refresh now" button): data under an hour old is
    read again, never handed back as the answer.

    ``max_charge``: the most a NEW run may hold (a caller that told the user a price);
    a cache hit or a joined run is free and passes. Past it,
    :class:`PriceNotConfirmed` before any write. None (the default): no cap.

    Raises :class:`RefreshNotSupported`, ``runs.XUserIdMissing``,
    ``CreditShortfall`` / ``LimitExceeded`` (no credits, a suspended
    connection), ``guest_guard_core.AtCapacity`` (X limiting reads) or
    ``runs.ActiveRunConflict`` (a voice rebuild is running, or an insert race
    the fence did not see).
    ``user`` is who asked: the owner, or a caller who may reach another user's account (charged nothing).
    """
    ensure_refreshable(connection)
    # Reaping commits, so it runs BEFORE the fence (a commit releases it).
    runs.fail_stale_runs(db, connection_id=connection.id)
    lock_connection(db, connection)
    last = last_refresh(db, connection.id)
    if reuse_fresh and last is not None and is_fresh(_stamp(last)):
        db.rollback()  # releases the fence; nothing was written
        return RefreshResult(
            run=last, cached=True, joined=False, refreshed_at=_stamp(last), credits_charged=0.0,
        )
    previous = _stamp(last) if last is not None else None
    live = runs.active_run_for(db, connection.id)
    if live is not None and live.kind not in REFRESH_KINDS:
        # A voice rebuild holds the connection's one run slot: its run is not
        # the data the caller asked for, so it is refused, never handed back.
        db.rollback()
        raise runs.ActiveRunConflict(str(connection.id))
    if live is not None:
        db.rollback()
        return RefreshResult(
            run=live, cached=False, joined=True, refreshed_at=previous, credits_charged=0.0,
        )
    if max_charge is not None and getattr(user, "id", None) == connection.user_id:
        from . import pricing

        price = float(pricing.hold_for("refresh", trigger))
        if price > max_charge:
            db.rollback()  # releases the fence; nothing was written
            raise PriceNotConfirmed(price)
    run = runs.create_run(
        db, connection=connection, actor=user, kind="refresh", trigger=trigger,
        idempotency_key=idempotency_key, locked=True,
        result_json={"streams": list(refresh_streams(connection.platform, connection))},
    )
    # What this request was charged: nothing while the run only HOLDS its credit
    # (it settles at the end, refunded when nothing landed); a replayed key's
    # finished run says what it settled at.
    settled = run.status in runs.TERMINAL_STATUSES
    return RefreshResult(
        run=run, cached=False, joined=False, refreshed_at=previous,
        credits_charged=float(run.credits_charged or 0) if settled else 0.0,
    )


def start_paid_run(
    db: Session,
    connection,
    *,
    kind: str,
    trigger: str,
    user,
    enqueue: Optional[bool] = None,
    idempotency_key=None,
) -> XImportRun:
    """Start a paid run of ``kind`` — locked, balance-checked, holding its price.

    ``kind="refresh"`` is :func:`start_refresh` (cache and live-run rules
    included). ``kind="voice"`` is one voice-profile rebuild:
    under the connection fence, a live ``voice`` run is returned as is
    (idempotent), any other live run raises ``runs.ActiveRunConflict``, a
    balance under the price raises ``CreditShortfall`` before the insert, and
    the new row holds :data:`pricing.VOICE_PRICE`. A voice run is NOT queued
    (``enqueue`` defaults to False for it): the caller executes it, then lands
    it with ``runs.mark_running(db, run.id)`` and
    ``runs.finalize_run(db, run.id, status="completed", delivered=True)``
    (charged) or ``status="failed"`` (0). ``idempotency_key`` is stamped on a NEW
    voice run only (a joined live run keeps its own).
    """
    if kind == "refresh":
        return start_refresh(db, connection, trigger=trigger, user=user).run
    ensure_refreshable(connection)
    runs.fail_stale_runs(db, connection_id=connection.id)
    lock_connection(db, connection)
    live = runs.active_run_for(db, connection.id)
    if live is not None:
        db.rollback()
        if live.kind == kind:
            return live
        raise runs.ActiveRunConflict(str(connection.id))
    return runs.create_run(
        db, connection=connection, actor=user, kind=kind, trigger=trigger,
        enqueue=bool(enqueue) if enqueue is not None else kind != "voice", locked=True,
        idempotency_key=idempotency_key,
    )


__all__ = [
    "CACHE_TTL",
    "REFRESH_KINDS",
    "PriceNotConfirmed",
    "RefreshNotSupported",
    "RefreshResult",
    "SUCCESS_STATUSES",
    "WEB_TRIGGERS",
    "ensure_refreshable",
    "free_refresh_used",
    "is_fresh",
    "last_refresh",
    "refreshed_at",
    "start_paid_run",
    "start_refresh",
]
