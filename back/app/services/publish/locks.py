"""The one lock every writer of an active publish row takes.

``uq_publish_tasks_active`` makes a second active delivery for the same
(post, account) impossible. The lock is what makes the refusal *readable*: two
concurrent dispatches with different idempotency keys both pass their in-flight
check, both insert, and one gets an IntegrityError from deep inside a flush —
which is a 500 unless somebody catches it and knows which index fired. Holding
this lock across guard-and-insert means the loser sees the winner's row on its
own SELECT and returns ``already_publishing`` with the winner's id.

``pg_advisory_xact_lock`` and not ``SELECT … FOR UPDATE``: there is nothing to
lock. The row being guarded against does not exist yet (that is the race), and
``publish_tasks.post_id`` is not a foreign key, so there is no ``posts`` row to
borrow either — a direct publish is allowed on a session-only post that was
never saved.

Transaction-scoped, so it is released by the commit or rollback that ends the
work; no caller can leak one. It NEVER covers a platform call — only the
guard-and-insert, the re-arm, the attempt claim and the reaper's finalisation.
A delivery can only cross the reaper's cutoff after the hard time limit has
already killed its last execution, so the lock does not need to span the send.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Optional

from sqlalchemy import text

#: One int4 per (user, post, account). ``hashtext`` is stable within a major
#: version, which is all this needs: a collision costs two unrelated deliveries
#: a moment of serialisation, never correctness (the unique index is the
#: correctness boundary).
_LOCK_SQL = text("SELECT pg_advisory_xact_lock(hashtext(:key))")


def lock_key(user_id, post_id, connection_id: Optional[object]) -> str:
    """The lock's identity. ``None`` is spelled out rather than dropped so a
    NULL-connection row cannot share a key with a real account's."""
    return f"{user_id}|{post_id}|{connection_id if connection_id else '-'}"


def take_delivery_lock(db, user_id, post_id, connection_id) -> None:
    """Take the lock on this session's current transaction. Blocks."""
    db.execute(_LOCK_SQL, {"key": lock_key(user_id, post_id, connection_id)})


def lock_post_delivery(db, user_id, post_id, connection_id, *, require_post=True) -> bool:
    """The saved post's row lock, then its delivery lock. False: no such post.

    **The one lock order of every direct-publish writer:** account pace lock →
    post row (``posts/locking.lock_post``) → this module's delivery lock →
    ``scheduled_posts`` / ``publish_tasks`` rows. ``dispatch_direct_publish``,
    ``schedule_post``, ``gate_publish_now`` and the reply sends take it; a writer
    of an existing delivery row that may touch its post (re-arm, cancel, delete)
    takes it through here. Taking the delivery lock first and the post row later
    deadlocks against a publish of the same post — one request is aborted, a 500.
    Several posts: lock them sorted by id, then their
    delivery locks, sorted too.

    ``require_post=False`` (the worker's own entry, ``chain.lock_row``,
    ``claim_attempt``, the reaper): the delivery lock is taken even when no
    post row resolves — a direct publish of a session-only post, or one deleted
    since — and the result only says whether the post row is held.
    """
    from app.services.posts.locking import lock_post

    found = lock_post(db, user_id, post_id)
    if not found and require_post:
        return False
    take_delivery_lock(db, user_id, post_id, connection_id)
    return found


@contextmanager
def delivery_lock(db, user_id, post_id, connection_id):
    """``with delivery_lock(db, …):`` around a guard-and-insert.

    The lock lives until the transaction ends, not until the block does — the
    context manager exists to mark the guarded region, and every caller commits
    (or rolls back) inside or immediately after it.
    """
    take_delivery_lock(db, user_id, post_id, connection_id)
    yield


def pace_lock_key(user_id, connection_id) -> str:
    """The account-level lock's identity — a different namespace from
    ``lock_key``, so it can never collide with a (post, account) key."""
    return f"pace|{user_id}|{connection_id}"


def reply_target_key(user_id, platform_post_id: str) -> str:
    """The reply-claim lock's identity — a THIRD namespace, so it can collide
    with neither ``lock_key`` nor ``pace_lock_key``."""
    return f"reply|{user_id}|{platform_post_id}"


def take_reply_target_lock(db, user_id, platform_post_id: str) -> None:
    """Take the reply-claim lock on this session's current transaction."""
    db.execute(_LOCK_SQL, {"key": reply_target_key(user_id, platform_post_id)})


@contextmanager
def reply_target_lock(db, user_id, platform_post_id: str):
    """``with reply_target_lock(db, …):`` around "is this received reply already
    answered?" and the draft insert that claims it.

    ``reply_target._taken_by`` is plain SELECTs — no row lock, and no unique
    constraint behind it, because the thing being claimed (an X status id) is a
    column on ``posts`` that most rows leave NULL. So two concurrent
    ``answer_replies`` batches can both resolve the same unclaimed reply before
    either inserts, and each then blocks the other at reconfirm time with a
    draft already written. Serialising the check-and-claim on this key is what
    makes the second one refuse ``reply_target_taken`` while it can still be
    told about it.

    Transaction-scoped like the other two: it lives until the commit that
    writes the claim, so nothing may commit between taking it and that write.
    """
    take_reply_target_lock(db, user_id, platform_post_id)
    yield


@contextmanager
def account_pace_lock(db, user_id, connection_id):
    """``with account_pace_lock(db, …):`` around the per-account pace check and
    the insert it clears (``services/publish/pacing.py``).

    ``delivery_lock`` is per POST, so two AI-app schedules of different posts
    to one account would both pass the pace check without this. **Lock order:
    this one is always taken before ``delivery_lock``** (and before the posts
    row lock ``load_post_for_schedule`` takes). Only the AI-app dispatch paths
    take it, all in that order, so no cycle exists. Transaction-scoped like the
    other: it lives until the commit that inserts the delivery, so nothing may
    commit between taking it and that insert.
    """
    db.execute(_LOCK_SQL, {"key": pace_lock_key(user_id, connection_id)})
    yield
