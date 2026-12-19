"""The ``created_at`` a factory stamps when the caller passes none.

Rows made inside one test's transaction used to share one instant (``datetime.now()``
read twice in the same microsecond, or Postgres ``now()`` — the transaction's start —
for a column the factory never set), so every query that orders by ``created_at`` broke
the tie by uuid: a coin flip. :func:`created_stamp` is "now", but never
at or before the stamp it handed out last: two rows made in order sort in that order.

Per process, not per suite: ties only matter inside one test's transaction, which never
spans processes, so xdist workers each keeping their own last stamp is correct.

The step is one microsecond (Postgres ``timestamptz`` resolution), so a burst of rows
drifts ahead of the clock by microseconds, not seconds. Under ``freeze()``
(``tests/support/time.py``) the first row is exactly the frozen instant and the next
ones follow it by a microsecond each; a clock moved back further than ``_RESTART``
(a ``freeze()`` at an earlier instant) starts the sequence again from it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

__all__ = ["created_stamp"]

_STEP = timedelta(microseconds=1)
_RESTART = timedelta(seconds=1)
_last: datetime | None = None


def created_stamp() -> datetime:
    """Aware UTC "now", strictly after the previous stamp this process returned."""
    global _last
    now = datetime.now(timezone.utc)
    if _last is not None and now <= _last < now + _RESTART:
        now = _last + _STEP
    _last = now
    return now
