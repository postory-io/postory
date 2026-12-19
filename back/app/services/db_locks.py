"""Bounded row-lock acquisition for the guest payment path.

Two rules, both for any route that locks a row and then calls out (a payment
provider, any outside service) before it commits.

Bound the wait. With ``lock_timeout = 0`` a request stuck holding a row lock
makes every later request on the same row queue forever, and a lock wait raises
nothing on its own — no traceback, no error log. So the wait is bounded here,
and exceeding the bound is logged at ERROR so it is visible.

Keep the wait off the event loop. The routes are ``async def``; a ``FOR UPDATE``
taken synchronously on the loop blocks the whole worker while it waits, and if
the holder of the lock needs that same loop to finish (anyio yields before it
hands work to a thread), the worker deadlocks. :func:`lock_order_row` waits in a
worker thread instead.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, TypeVar

from anyio import to_thread
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

M = TypeVar("M")

# Long enough that ordinary contention (two tabs, the pay form's own
# checkout+email pair) still resolves and nobody notices; far below nginx's
# 100s proxy_read_timeout, so a stuck holder can never turn into a 504.
LOCK_WAIT_MS = 3000

# Postgres raises this when lock_timeout expires waiting for a lock.
_LOCK_NOT_AVAILABLE = "55P03"

ORDER_BUSY = "That order is being updated right now. Please try again in a moment."


@contextmanager
def bounded_row_lock(db: Session, *, endpoint: str, order_token: str) -> Iterator[None]:
    """Cap how long a ``FOR UPDATE`` inside this block may wait for its row.

    On timeout the caller gets a 503 they can retry in seconds instead of a
    request that hangs until nginx returns 504. ``set_config(..., true)`` is the
    parameterised form of ``SET LOCAL``: it lasts for this transaction only, so
    the pooled connection is never left with a changed setting.
    """
    db.execute(
        text("SELECT set_config('lock_timeout', :ms, true)"),
        {"ms": f"{LOCK_WAIT_MS}ms"},
    )
    try:
        yield
    except OperationalError as e:
        if getattr(getattr(e, "orig", None), "pgcode", None) != _LOCK_NOT_AVAILABLE:
            raise
        db.rollback()
        # ERROR on purpose: this is the signal that used to exist nowhere. It
        # means a transaction is sitting on a buyer's order row, which is always
        # a defect on our side, never the buyer's doing.
        logger.error(
            "db_locks: gave up waiting %sms for the order row on %s",
            LOCK_WAIT_MS,
            endpoint,
            extra={
                "failure_kind": "order_row_lock_timeout",
                "endpoint": endpoint,
                "order_token": order_token,
            },
        )
        raise HTTPException(status_code=503, detail=ORDER_BUSY) from e


async def lock_order_row(
    db: Session,
    model: type[M],
    token: str,
    *,
    endpoint: str,
    options: Iterable[Any] = (),
) -> M | None:
    """Take the order row ``FOR UPDATE`` in a worker thread, under the bounded wait.

    Same session, same transaction as the caller: the lock is still held when
    this returns, and the caller commits or rolls back as before. The coroutine
    is suspended while the thread runs, so the session is touched by one thread
    at a time. The 503 (and its rollback) from :func:`bounded_row_lock`
    propagates unchanged. ``anyio`` directly rather than the routes'
    ``off_loop``: a service does not import from ``app.api``.
    """
    opts = tuple(options)

    def _lock() -> M | None:
        with bounded_row_lock(db, endpoint=endpoint, order_token=token):
            return (
                db.query(model)
                .options(*opts)
                .filter(model.access_token == token)  # type: ignore[attr-defined]
                .with_for_update()
                .one_or_none()
            )

    return await to_thread.run_sync(_lock)
