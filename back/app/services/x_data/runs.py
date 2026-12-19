"""The run row: gate, hold, insert, enqueue. Progress, settlement and the reaper
live in ``run_state.py`` and are re-exported here, so ``runs.<name>`` remains
the one import for callers.

Since 2026-11-21 a run that fetches is one of two kinds:

* ``refresh`` — one refresh of one connected account (``refresh.py`` decides
  WHETHER one starts: the hour's cache, the live run, the balance);
* ``voice`` — one voice-profile rebuild (AGENT/ executes it).

Both hold their flat price (``pricing.hold_for``) inside
``acquire_credits_lock`` so the hold is visible to every other meter the
instant the row exists; both settle by CLAMPING in SQL. Rows of the retired
kinds (``connect``, ``import``, ``update``, ``scan``, ``voice_refresh``,
``reset``) stay readable as history; nothing creates them any more.

There is no autoretry anywhere. A billed run's retry is an accounting event; the
reaper plus a re-click cover it.
"""

from __future__ import annotations

import logging
import uuid as uuid_mod
from decimal import Decimal
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.x_import import XImportRun
from app.services import x_read_capacity
from app.services.plan_limits import (
    CreditShortfall,
    acquire_credits_lock,
    check_credit_limit,
    credits_remaining,
    require_connection_active,
    settle_extra_credits,
)

from . import pricing
from .classify import ARCHIVE_PLATFORMS
from .run_state import (  # noqa: F401 — `runs.<name>` stays the one import
    ACTIVE_STATUSES,
    STALE_HEARTBEAT_MINUTES,
    STALE_PENDING_MINUTES,
    TERMINAL_STATUSES,
    XDataRunCancelled,
    _now,
    active_run_for,
    fail_stale_runs,
    finalize_run,
    mark_running,
    reap_stale_runs_once,
    request_cancel,
    set_progress,
)
from .write_fence import lock_connection

logger = logging.getLogger(__name__)

#: The kinds a run may be created as. Each fetches, so each is a live row.
LIVE_KINDS = ("refresh", "voice")
#: What started a run — the Activity list's "who".
TRIGGERS = ("user", "analytics", "chat", "mcp", "connect", "admin")
#: The ``result_json`` key every run carries its network account under
#: (:func:`account_key`). The row outlives its connection (``ON DELETE SET
#: NULL``), so this is how a reconnect of the same account finds the refreshes
#: it already had.
ACCOUNT_KEY = "account"


def account_key(connection) -> str:
    """``"<platform>:<platform_user_id>"`` — the network account a run reads."""
    return f"{connection.platform}:{connection.platform_user_id}"


class XUserIdMissing(ValueError):
    """This connection cannot be read — not an archive network, or no platform user id.

    A PERMANENT refusal: retrying never fixes it, only a reconnect does. A
    ``ValueError`` subclass so every existing ``except ValueError`` keeps
    catching it.
    """


class RetiredRunKind(ValueError):
    """A caller asked for a run kind the import product used to create.

    ``import``/``update``/``voice_refresh``/``connect`` runs are gone:
    a refresh (``refresh.start_refresh``) replaces them.
    """


class ActiveRunConflict(Exception):
    """One active run per connection, and the live one is not the kind asked for."""


# --------------------------------------------------------------------------- #
# Create
# --------------------------------------------------------------------------- #
def _spendable(db: Session, owner) -> Optional[float]:
    """What a hold may take: the credits left less what the owner's open AI image
    and video generations hold (``plan_limits.generation_holds``), never below 0; None when
    enforcement is off (an X data hold and an image must not
    both take the same credits)."""
    left = credits_remaining(db, owner)
    if left is None:
        return None
    from app.services.plan_limits.generation_holds import generation_holds
    from app.services.turn_credits import owed_by

    return max(0.0, left - float(generation_holds(db, owner.id)) - owed_by(owner.id))


def ensure_readable(connection) -> None:
    """Raise :class:`XUserIdMissing` for a connection no run can read; 409 for one Postory Cloud holds."""
    from app.services.cloud_accounts import refuse_on_cloud

    refuse_on_cloud(connection)
    if connection.platform not in ARCHIVE_PLATFORMS or not connection.platform_user_id:
        from app.mcp import networks  # the registry's names; lazy like the agent adapters'

        raise XUserIdMissing(
            f"Account data needs an {networks.names(networks.archive_platforms())} "
            "connection with a platform user id"
        )


def hold_or_refuse(db: Session, owner, budget: Decimal) -> None:
    """Take the owner's credits lock and refuse a balance under ``budget``.

    Raises ``LimitExceeded`` (the plan's own wall) or ``CreditShortfall``
    (``credit_limit``: "buy credits"), BEFORE anything is inserted. The lock is
    held until the caller's commit, so two requests cannot both pass on the
    same last credit.
    """
    acquire_credits_lock(db, owner.id)
    check_credit_limit(db, owner)
    left = _spendable(db, owner)
    if left is not None and Decimal(str(left)) < budget:
        raise CreditShortfall(
            balance=left,
            cost=budget,
            current=int(float(left)),
            limit=int(float(budget)),
            plan=owner.plan,
            upgrade_message=(
                "A refresh costs 1 credit and you have none left. Buy credits "
                "to refresh this account."
            ),
        )


def _replay(db: Session, owner_id, connection_id, idempotency_key) -> Optional[XImportRun]:
    if idempotency_key is None:
        return None
    return (
        db.query(XImportRun)
        .filter(
            XImportRun.user_id == owner_id,
            XImportRun.social_connection_id == connection_id,
            XImportRun.idempotency_key == idempotency_key,
        )
        .one_or_none()
    )


def create_run(
    db: Session,
    *,
    connection,
    actor,
    kind: str,
    trigger: str = "user",
    idempotency_key=None,
    enqueue: bool = True,
    result_json: Optional[dict] = None,
    locked: bool = False,
    **retired,
) -> XImportRun:
    """Gate, reserve, insert and (``enqueue``) queue one live run.

    Raises ``ActiveRunConflict``, ``LimitExceeded`` / ``CreditShortfall``,
    ``guest_guard_core.AtCapacity`` (X), ``XUserIdMissing`` or
    ``RetiredRunKind``. ``locked`` says the caller already holds the
    connection fence (``refresh.start_refresh``); the fence is taken here
    otherwise.

    A run on another user's connection (a caller who may reach it, ``foreign_access``) is
    recorded with ``trigger="admin"`` and a zero budget: the owner's balance is not the
    caller's to spend, and the meter excludes those rows anyway.

    ``**retired`` swallows the import-era keywords (``mode``, ``streams``,
    ``posts_count`` …) a not-yet-migrated caller may still pass.
    """
    if kind not in LIVE_KINDS:
        raise RetiredRunKind(
            f"'{kind}' runs are retired: refresh the account instead"
        )
    del retired
    ensure_readable(connection)
    owner_id = connection.user_id
    foreign_run = actor is not None and actor.id != owner_id
    if foreign_run:
        trigger = "admin"
    if trigger not in TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")

    if not locked:
        # Reaping commits, which would release a fence the caller holds: a
        # locked caller reaps before it takes the fence (`refresh.start_refresh`).
        fail_stale_runs(db, connection_id=connection.id)
    replay = _replay(db, owner_id, connection.id, idempotency_key)
    if replay is not None:
        return replay

    # The provider wall first, outside any lock: a refusal must not hold one.
    # A run on another user's connection reads the same X pages, so the wall applies to it.
    if connection.platform == "x":
        x_read_capacity.ensure_available()

    if not locked:
        lock_connection(db, connection)
    if active_run_for(db, connection.id) is not None:
        raise ActiveRunConflict(str(connection.id))

    budget = Decimal(0) if foreign_run else pricing.hold_for(kind, trigger)
    if not foreign_run:
        require_connection_active(db, actor, connection.id)
        if budget > 0:
            hold_or_refuse(db, actor, budget)

    task_id = str(uuid_mod.uuid4()) if enqueue else None
    run = XImportRun(
        id=uuid_mod.uuid4(),
        user_id=owner_id,
        social_connection_id=connection.id,
        initiated_by_user_id=getattr(actor, "id", None),
        kind=kind,
        trigger=trigger,
        mode=None,
        requested_posts=0,
        requested_replies=0,
        requested_received_replies=0,
        credit_budget=budget,
        credits_charged=Decimal(0),
        status="pending",
        progress_pct=0,
        celery_task_id=task_id,
        idempotency_key=idempotency_key,
        result_json={**(result_json or {}), ACCOUNT_KEY: account_key(connection)},
    )
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        # Lost the race on uq_x_import_runs_active or the idempotency index.
        db.rollback()
        replay = _replay(db, owner_id, connection.id, idempotency_key)
        if replay is not None:
            return replay
        raise ActiveRunConflict(str(connection.id))
    db.refresh(run)

    if task_id:
        try:
            from app.tasks.x_import import run_x_import_task

            run_x_import_task.apply_async(args=[str(run.id)], task_id=task_id)
        except Exception:
            logger.error(
                "x_data: could not enqueue run %s", run.id, exc_info=True,
                extra={"failure_kind": "x_data_enqueue"},
            )
            finalize_run(
                db, run.id, status="failed", error_code="enqueue_failed",
                error_message="Could not start the refresh.",
            )
            db.refresh(run)

    # The hold must be visible to the balance immediately, not at finalize.
    if budget > 0:
        try:
            settle_extra_credits(db, actor)
        except Exception:
            logger.error(
                "x_data: extra-credit settlement failed after creating run %s",
                run.id, exc_info=True,
            )
    return run
