"""A failed delivery the same post's later delivery to that account replaced,
as the AI apps and ``/api/v1`` read it.

The rule is ``services/delivery_supersede``; the web calendar
draws such a row grey "posted later" and offers no Retry. Every MCP/REST read
that shows a delivery's status keeps ``status: failed`` and adds
``superseded: true`` (absent otherwise), so a model never reports the post
unsent or queues it again: ``list_scheduled`` and ``get_draft``'s ``schedules``
through ``superseded_ids`` (one query a page), ``get_publish_status`` through
``delivery_superseded`` here. On such a row the answer offers no reconnect
for its failure code (``reconnect.reconnect_for_delivery``) and no credit hold
(``credit_holds``: a later delivery closed it); the cards draw it as the app's.
"""

from __future__ import annotations


def delivery_superseded(db, row) -> bool:
    """Whether this failed delivery (a ``ScheduledPost`` or a ``PublishTask``)
    is history.

    A schedule row: ``is_superseded``. A direct publish: the module's rule for
    ``publish_tasks``, as ``publish/batch`` refuses its retry — a scheduled
    delivery, or a succeeded direct publish, to that account after this
    attempt (``task_attempt_time``).
    """
    from sqlalchemy import func

    from app.models.publish_task import PublishTask
    from app.services import delivery_supersede as supersede

    if row.status != "failed":
        return False
    if not isinstance(row, PublishTask):
        return supersede.is_superseded(db, row)
    if row.social_connection_id is None:
        return False
    target = (row.post_id, row.social_connection_id)
    if supersede.superseded_by_schedule(
        row, supersede.scheduled_delivery_times(db, row.user_id, {row.post_id})
    ):
        return True
    went = db.query(func.max(supersede.task_delivered_at())).filter(
        PublishTask.user_id == row.user_id,
        PublishTask.post_id == row.post_id,
        PublishTask.social_connection_id == row.social_connection_id,
        PublishTask.status == "success",
    ).scalar()
    return went is not None and supersede.superseded_by_schedule(
        row, {target: supersede.as_utc(went)}
    )


__all__ = ["delivery_superseded"]
