"""Single source of truth for reconciling a parent Post's scheduled status.

A Post is flipped to ``"scheduled"`` when its first schedule is created and
stays there as long as ANY ScheduledPost row exists — including terminal
cancelled/skipped rows, which keep the post in the Scheduled tab with their
status chips. Only deleting the last row drops the post back to
``"draft"``; a ``published`` row promotes it to ``"archived"``.

This invariant (draft ⇒ zero schedule rows) is what guarantees the
calendar timeline can never show the same post twice — once as a schedule card
and once as a draft item.

This helper centralizes the rule so every transition path (user cancel, delete,
scheduler duplicate-cancel, publisher success) reconciles consistently.

A ``failed`` row whose account later got the post — a later published row or a
successful Publish now on the same (post, account) — is superseded
(``delivery_supersede``): it counts as that account's ``published`` delivery,
never as an active one.
"""

import logging
from typing import Iterable, Optional

from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased, noload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.delivery_supersede import live_failure_clause, superseded_clause

logger = logging.getLogger(__name__)

# Statuses that keep a post legitimately "scheduled": something is still queued,
# in-flight, or failed-and-needing-attention. `failed` stays in Scheduled by
# design (shown with a red badge), so it counts as active here — unless a later
# delivery to its account superseded it (``delivery_supersede``). `reminded` is a
# nudged-but-not-yet-published reminder — still active and awaiting the user.
ACTIVE_STATUSES = ("pending", "publishing", "failed", "reminded")
# The active statuses that are active whatever else the post's rows say.
UNSETTLED_STATUSES = ("pending", "publishing", "reminded")


def row_status_for_post(status: str, superseded: bool) -> str:
    """The status a row counts as for its post: a superseded failure is its
    account's delivery, so it counts as ``published``."""
    return "published" if status == "failed" and superseded else status


def active_delivery_clause(sp=ScheduledPost):
    """SQL: a row that keeps its post in Scheduled — queued, in flight, a
    reminder, or a failure nothing replaced."""
    return or_(sp.status.in_(UNSETTLED_STATUSES), live_failure_clause(sp))


def derive_scheduled_status(statuses: Iterable[str]) -> Optional[str]:
    """Pure derivation of what a currently-"scheduled" Post should become, given
    the multiset of its ``ScheduledPost.status`` values.

    Returns the *new* Post status to apply, or ``None`` when the post must stay
    ``"scheduled"``:
      - any active row (pending/publishing/failed/reminded) -> ``None`` (stay)
        (pass a superseded failure as ``published``: ``row_status_for_post``)
      - else any ``published`` row                          -> ``"archived"``
      - else any row at all (cancelled/skipped)             -> ``None`` (stay)
      - else (zero rows)                                    -> ``"draft"``

    The decision depends only on which distinct statuses are *present*, not on
    their order or multiplicity. The non-``None`` results are terminal states
    (never ``"scheduled"``), which is what makes the reconciler idempotent.
    """
    present = set(statuses)
    if present & set(ACTIVE_STATUSES):
        return None
    if "published" in present:
        return "archived"
    if present:
        return None
    return "draft"


def has_active_delivery(db, post_id, user_id) -> bool:
    """Whether any delivery row for this post still needs attention
    (``active_delivery_clause``: a superseded failure does not).

    ``publisher.archive_post_if_settled`` reads it: don't archive a post that
    still has a live row.
    """
    return (
        db.query(ScheduledPost.id)
        .filter(
            ScheduledPost.post_id == post_id,
            ScheduledPost.user_id == user_id,
            active_delivery_clause(),
        )
        .first()
        is not None
    )


def ever_delivered_clause(post_id=Post.id, user_id=Post.user_id):
    """SQL: any part of this post ever went live on a platform.

    A published schedule row, a successful direct publish, or either kind of row
    holding thread parts that DID go live (``published_part_count > 0`` on a
    failed row — ``publish.cancel.rows_to_keep_clause``). An archived post with
    none of these was archived by hand and never delivered, so its row is not
    the only record of a delivery. Correlates to ``Post`` by default; pass ids to
    ask about one post (``was_ever_delivered``).
    """
    from app.models.publish_task import PublishTask

    sp = aliased(ScheduledPost)
    pt = aliased(PublishTask)
    return or_(
        exists().where(
            sp.post_id == post_id,
            sp.user_id == user_id,
            or_(sp.status == "published", sp.published_part_count > 0),
        ),
        exists().where(
            pt.post_id == post_id,
            pt.user_id == user_id,
            or_(pt.status == "success", pt.published_part_count > 0),
        ),
    )


def was_ever_delivered(db, post_id, user_id) -> bool:
    """Whether any part of this post ever went live (``ever_delivered_clause``)."""
    return bool(db.query(ever_delivered_clause(post_id, user_id)).scalar())


def delete_drops_delivery_clause(post_id=Post.id, user_id=Post.user_id):
    """SQL: deleting this post would drop a record of a delivery.

    The ``scheduled_posts`` arm of ``ever_delivered_clause`` alone: those rows
    die with the post (FK cascade). ``publish_tasks.post_id`` is no FK, so a
    direct publish's row — the meter and its delivery record — outlives the post.
    """
    sp = aliased(ScheduledPost)
    return exists().where(
        sp.post_id == post_id,
        sp.user_id == user_id,
        or_(sp.status == "published", sp.published_part_count > 0),
    )


def delete_drops_delivery(db, post_id, user_id) -> bool:
    """Whether deleting this post would drop a delivery record (``delete_drops_delivery_clause``)."""
    return bool(db.query(delete_drops_delivery_clause(post_id, user_id)).scalar())


def reconcile_post_scheduled_status(db, post_id, *, lock: bool = False, commit: bool = True) -> bool:
    """Reconcile a parent Post currently in ``"scheduled"`` against its rows.

    Rule (only applied when ``Post.status == "scheduled"``):
      - any active row (pending/publishing/failed)  -> leave ``scheduled``
        (a failure a later delivery to its account superseded is ``published``)
      - else any ``published`` row                  -> ``archived``
      - else any row at all (cancelled/skipped)     -> leave ``scheduled``
      - else (zero rows)                            -> ``draft``

    Idempotent. Commits by default (also releasing the row-lock when
    ``lock=True``); ``commit=False`` joins the caller's transaction instead.
    Returns ``True`` if the status was changed.

    ``lock=True`` row-locks the parent Post to avoid races between sibling
    publishers. ``noload(Post.media)`` is required with the lock: ``Post.media``
    uses ``lazy="joined"`` (a LEFT OUTER JOIN) and Postgres rejects ``FOR UPDATE``
    on the nullable side of an outer join.
    """
    query = db.query(Post).filter(Post.id == post_id)
    if lock:
        query = query.options(noload(Post.media)).with_for_update(of=Post)
    post = query.first()

    if post is None or post.status != "scheduled":
        if commit:
            db.commit()
        return False

    # Cancelled/skipped rows keep the post in "scheduled" so it stays visible in
    # the Scheduled tab (and on the calendar) with its status chips. Only a post
    # with zero rows left drops back to draft; a published row (with no
    # active sibling) promotes it to archived. See derive_scheduled_status.
    # A failure a later delivery to its account replaced counts as published.
    statuses = [
        row_status_for_post(row_status, superseded)
        for row_status, superseded in db.query(
            ScheduledPost.status,
            and_(ScheduledPost.status == "failed", superseded_clause()),
        )
        .filter(ScheduledPost.post_id == post_id)
        .all()
    ]
    new_status = derive_scheduled_status(statuses)
    if new_status is None:
        if commit:
            db.commit()
        return False

    post.status = new_status
    if commit:
        db.commit()
    else:
        db.flush()
    logger.info(
        "Reconciled post %s out of 'scheduled' -> '%s'", post_id, post.status
    )
    return True
