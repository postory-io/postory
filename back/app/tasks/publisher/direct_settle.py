"""A direct execution's ends besides failure, cut out of ``direct.py`` (500-line cap).

* The archive write-back of a delivered post (:func:`write_back`).
* The answer of a run that leaves its row waiting on the part cursor
  (``chain.py``): part 1 live and a delayed next part (:func:`wait_for_next_part`),
  or an async transfer the network does not have yet (:func:`wait_for_transfer`,
  ``services/publish/async_delivery``). The row stays ``publishing`` until the
  continuation scanner's run settles it.
* A cancel that abandons an uncommitted transfer (:func:`abandon_transfer`).
* What of a delivered post's ids the Redis result and the return may hold (:func:`cacheable`).
"""

from datetime import datetime, timezone

from .constants import get_logger

logger = get_logger()


def write_back(db, *, user_id, connection_id, post_id, platform, parts, published_ids, permalink) -> None:
    """An X post Postory published is the user's own post, so it lands in
    ``x_imported_*`` now rather than whenever the next import reaches it; a
    Threads or Bluesky answer marks the reply it answers. Insert-only and
    never raises (the post is already live)."""
    from app.services.networks.registry import supports

    if not supports(platform, "archive"):
        return
    try:
        from app.models.social_connection import SocialConnection
        from app.services.x_data import writeback

        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id)
            .first()
        )
        writeback.record_published_post(
            db,
            connection,
            post_id=post_id,
            parts=parts,
            tweet_ids=published_ids,
            permalink=permalink,
            published_at=datetime.now(timezone.utc),
        )
    except Exception:
        logger.error(
            "Archive write-back failed for post %s on %s "
            "(post is already live; not a publish failure)",
            post_id, platform,
            exc_info=True,
        )


def cacheable(platform, **ids) -> dict:
    """``ids`` (the permalink, the platform post id) as the Redis result and the
    Celery return may hold them: none for a limited-use network (YouTube, privacy
    §14k), whose copy is the delivery row alone — the one Disconnect clears."""
    from app.services.networks.registry import limited_use

    return {} if limited_use(platform) else ids


def wait_for_next_part(task_id, user_id, platform, row) -> dict:
    """Part 1 (or a later part) is live and the next one waits on the cursor.

    The composer's poller reads this execution's Redis result: it hears
    ``completed`` with the live permalink now (plan decision 2 — a chain is
    answered when part 1 is live) and the in-flight slot is released; the row
    stays ``publishing`` until the scanner's continuation settles it."""
    from app.services.task_redis import clear_publish_task, set_publish_result

    next_at = row.next_part_at.isoformat() if row.next_part_at else None
    try:
        set_publish_result(task_id, {
            "status": "completed",
            **cacheable(platform, permalink=row.platform_post_url, platform_post_id=row.platform_post_id),
            "platform": platform,
            "next_part_at": next_at,
        })
        clear_publish_task(user_id, task_id)
    except Exception:
        logger.error("Redis publish bookkeeping failed for waiting task %s", row.id, exc_info=True)
    return {"status": "waiting", "next_part_at": next_at}


def wait_for_transfer(db, task_id, user_id, row, *, generation: int, result: dict) -> dict:
    """The network does not have the post yet: the row is parked on the cursor
    for the provider's ``retry_in`` (``async_delivery.wait_for_status``), with
    nothing recorded or charged. No Redis result is written — the poller reads
    the row, ``processing`` until a later run settles it — and the in-flight
    slot is released: the transfer may take far longer than a publish."""
    from app.services.publish import async_delivery
    from app.services.task_redis import clear_publish_task

    if row is None:
        # No row to keep a checkpoint on: an async provider refuses before this.
        raise RuntimeError("An async delivery needs its publish task row")
    verdict = async_delivery.wait_for_status(
        db, row, generation=generation, retry_in=async_delivery.retry_seconds(result),
    )
    try:
        clear_publish_task(user_id, task_id)
    except Exception:
        logger.error("Redis publish bookkeeping failed for pending task %s", row.id, exc_info=True)
    return verdict


def abandon_if_cancelled(db, row, task_id) -> dict | None:
    """At a run's entry: the result after a cancel abandoned the row's
    uncommitted transfer, else None (send). Under the delivery lock."""
    from app.services.publish.async_delivery import cancel_abandons

    from . import chain

    if row is None or not cancel_abandons(row):
        return None
    locked = chain.lock_row(db, row)
    if locked is None or locked.status != "publishing" or not cancel_abandons(locked):
        db.commit()
        return None
    return abandon_transfer(db, locked, task_id)


def abandon_transfer(db, row, task_id=None) -> dict:
    """End a Publish-now delivery whose cancel abandons its uncommitted transfer
    (``async_delivery.cancel_abandons``: YouTube's before its upload session, so
    the network made nothing). ``publish_tasks`` has no 'cancelled': the row fails
    with the ``cancelled`` code, its slot released, nothing charged and no
    failure alert, and dismissed: the user's own stop is no failure waiting on
    them (the Failed tab, the "failed publishes" badge). The caller holds the delivery lock (``chain.lock_row``)."""
    from app.services import publish_failure_codes as failure_codes
    from app.services.task_redis import clear_publish_task, set_publish_result

    from .settlement import record_publish_task_outcome

    error = "The post was cancelled before its upload started, so nothing was posted."
    row.next_part_at = None
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    row.dismissed_at = datetime.now(timezone.utc)
    db.commit()
    logger.info("Publish task %s: cancel abandoned its transfer", row.id)
    record_publish_task_outcome(db, row.id, "failed", error, failure_code=failure_codes.CANCELLED)
    task_id = task_id or row.celery_task_id
    if task_id:
        try:
            set_publish_result(task_id, {"status": "failed", "error": error, "platform": row.platform,
                                         "failure_code": failure_codes.CANCELLED})
            clear_publish_task(str(row.user_id), task_id)
        except Exception:
            logger.error("Redis publish bookkeeping failed for cancelled task %s", row.id, exc_info=True)
    return {"status": "cancelled"}


__all__ = ["abandon_if_cancelled", "abandon_transfer", "wait_for_next_part", "wait_for_transfer", "write_back"]
