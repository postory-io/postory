"""Durable proof that a scheduled task actually ran.

Five email beat entries carry ``ignore_result=True`` and leave no trace: a run
that fired and correctly found nothing to send is indistinguishable from a beat
entry that never fired at all, so the nightly sentinel can only ever report
"unproven". One row per task name, upserted on every execution, turns that into
a fact — ``last_fired_at`` proves the beat is alive, ``last_ok_at`` proves the
body completed, ``last_error`` says why it did not.

Deliberately keyed by task name rather than by run: this is a liveness marker,
not a run log. It stays one bounded row per task forever, and it is written from
its own short-lived session (``app.services.task_heartbeat``) so it survives the
rollback of whatever the task itself was doing.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TaskHeartbeat(Base):
    __tablename__ = "task_heartbeats"

    #: The Celery task name, exactly as registered (``app.tasks.x.y``).
    task_name: Mapped[str] = mapped_column(String(120), primary_key=True)
    #: Every execution, no-op runs included. This is the liveness signal.
    last_fired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    #: Last execution that finished without raising. NULL until one does.
    last_ok_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    runs: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    #: Trimmed repr of the last failure. Left in place after a later success on
    #: purpose — ``last_ok_at`` is what says "healthy now", this stays as the
    #: most recent diagnosis.
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
