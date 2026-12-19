"""Pre-flight for a direct delivery: may this execution send, and on what row.

``publish_post_task`` does two things before it is allowed to touch a platform:
it claims the execution (ownership + not-already-terminal) and it loads the
``PublishTask`` row plus its batch shape, which every later step — options,
parts, settlement — reads from. Neither is publishing, and both are pure
functions of ``(db, ids)``, so they live here with ``options.py`` / ``parts.py``
/ ``settlement.py`` rather than inline in the task.

What deliberately stayed in ``direct.py``: the AI-app authority check
(``require_mcp_delivery``) and its refusal branch. The check itself would move
cleanly, but its refusal has to be recorded through
``handle_direct_publish_failure`` with the task's full failure context (the
Celery ``self``, the Redis task id, the elapsed clock, the batch). Moving that
here would mean passing a dozen arguments back out, or re-representing a raised
refusal as a returned value — a second shape for one fact. It stays where the
context already is.
"""

from sqlalchemy import text

from .constants import get_logger

logger = get_logger()

#: Claims THIS execution of a delivery. Every execution runs it — the first one
#: and each Celery retry — because the stamp is what tells the reaper a live
#: attempt from a dead row, and a retry that did not re-stamp would be reaped
#: mid-flight ("Reaping is attempt-aware").
_CLAIM_ATTEMPT_SQL = text(
    """
    UPDATE publish_tasks
       SET attempt_started_at = now(), status = 'publishing'
     WHERE id = :id
       AND user_id = :user_id AND post_id = :post_id AND social_connection_id = :connection_id
       AND status IN ('pending', 'publishing')
    RETURNING id
    """
)


def claim_attempt(
    db, publish_task_id, *, user_id, post_id, connection_id,
    generation=None, part_index=None,
):
    """Whether this execution still owns the delivery: ``None`` to send, else
    the task's result (``{"status": "skipped" | "waiting" | "stale" | …}``).

    ``skipped`` means wrong ownership/target or a terminal delivery. Never send.
    Mark the row publishing, so cancellation cannot describe an in-flight send
    as a pending job. Checkpoints survive failed and cancelled retry attempts.
    A row waiting for its next part is the continuation scanner's: only the
    task it dispatched, at its generation, may send (``chain.entry_verdict``).

    Under the same advisory lock every writer of an active row takes, so a
    re-arm and a claim cannot interleave — after the post row, in the one lock
    order (``locks.lock_post_delivery``): a chain stopped here settles through
    ``record_publish_task_outcome``, which writes the post's media rows.
    """
    from app.models.publish_task import PublishTask
    from app.services.publish.locks import lock_post_delivery

    from . import chain

    try:
        lock_post_delivery(db, user_id, post_id, connection_id, require_post=False)
        row = (
            db.query(PublishTask)
            .populate_existing()
            .filter(PublishTask.id == publish_task_id)
            .with_for_update()
            .first()
        )
        if generation is not None and (row is None or row.status != "publishing"):
            db.commit()
            return {"status": "stale"}
        if row is not None and row.status == "publishing":
            verdict = chain.entry_verdict(db, row, generation=generation, part_index=part_index)
            if verdict is not None:
                db.commit()
                return verdict
            if generation is not None:
                db.commit()
                return None
        claimed = db.execute(
            _CLAIM_ATTEMPT_SQL, {"id": str(publish_task_id), "user_id": str(user_id),
                                 "post_id": str(post_id), "connection_id": str(connection_id)}
        ).fetchall()
        db.commit()
        return None if claimed else {"status": "skipped"}
    except Exception:
        # A claim that cannot be written is not a licence to publish: the row's
        # state is unknown and the reaper may already have finalised it.
        db.rollback()
        logger.error(
            "Could not claim publish task %s; skipping this execution",
            publish_task_id,
            exc_info=True,
        )
        return {"status": "skipped"}


def load_delivery_row(db, publish_task_id):
    """The meter row for this delivery and the shape of the batch it belongs to.

    Returns ``(row, batch_id, batch_size)``. All three are ``None`` on the
    legacy/session dispatch that carries no ``publish_task_id``, and the row is
    ``None`` if the id no longer resolves — which is NOT the same as "no id
    passed": the caller uses that difference to decide whether a partial chain
    was checkpointed and may therefore be resumed.
    """
    if not publish_task_id:
        return None, None, None

    from app.models.publish_task import PublishTask

    row = (
        db.query(PublishTask)
        .filter(PublishTask.id == publish_task_id)
        .first()
    )
    batch_id = row.batch_id if row else None
    batch_size = None
    if batch_id:
        batch_size = (
            db.query(PublishTask.id)
            .filter(PublishTask.batch_id == batch_id)
            .count()
        )
    return row, batch_id, batch_size
