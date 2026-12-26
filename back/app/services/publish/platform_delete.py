"""Delete a published post or thread from its platform.

An irreversible act of the user's own: the web dialog they confirm, and the
public API's ``POST /api/v1/posts/{post_id}/delete-from-network`` (
``mcp/published_post_ops``). Never an MCP tool or a Postory Agent action
(the API may, MCP and the agent may not).

A *delivery* is one account's published copy of a post — a ``ScheduledPost``
or a direct ``PublishTask`` — and its platform ids are ``platform_post_ids``
in send order: the parts, then the first comment and the finisher (they are
parts of the delivery plan, ``services/post_plan``). Deleting goes newest
first, so no reply is ever left under a deleted parent mid-way, and each part
lands one ``platform_deletions`` row (``models/platform_deletion.py``).
Postory deletes what it sent: the delivery's Auto-plug reply (and on Bluesky
its repost, a record of its own that outlives the post) are the delivery's
last ids, so they go first (``_add_plug_ids``).

* **Idempotent.** A part already ``deleted`` / ``already_gone`` is skipped
  without a call; a platform that no longer has the part answers
  ``already_gone``.
* **Partial failure** stops that delivery at the failed part, recorded with its
  code (``networks/deletion.FAILURE_CODES``); the older parts stay live and a
  retry resumes there.
* **No data loss.** The delivery row and the archive keep what was published;
  ``platform_deletions`` is the record that it is gone.
* **Per account.** Each provider decides from ``capability_state(conn,
  "delete")``: Threads is ``not_available_yet`` until Meta grants
  ``threads_delete``, except on an admin's or app reviewer's account; nothing is
  sent for an account that is not ``available``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.platform_deletion import DONE_STATUSES, FAILED, PlatformDeletion
from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services.networks import deletion
from app.services.networks.base import UnsupportedCapability
from app.services.networks.registry import PROVIDERS

logger = logging.getLogger(__name__)

#: Delivery statuses, as the dialog reads them.
PUBLISHED = "published"
PARTLY_DELETED = "partly_deleted"
DELETED = "deleted"
#: Still sending (or waiting for its next part): stop the rest first.
IN_FLIGHT = "in_flight"


class PostNotFound(LookupError):
    """No post of this user, and no delivery of it either."""


@dataclass
class Delivery:
    kind: str  # scheduled | direct
    row: Any
    connection: Optional[SocialConnection]
    platform: str
    ids: list[str]
    done: set[str] = field(default_factory=set)
    failure_code: Optional[str] = None

    @property
    def id(self) -> uuid.UUID:
        return self.row.id

    @property
    def connection_id(self) -> Optional[uuid.UUID]:
        return self.connection.id if self.connection is not None else None

    @property
    def status(self) -> str:
        if self.row.status == "publishing":
            return IN_FLIGHT
        deleted = sum(1 for pid in self.ids if pid in self.done)
        if deleted == len(self.ids):
            return DELETED
        return PARTLY_DELETED if deleted or self.failure_code else PUBLISHED

    @property
    def capability(self) -> str:
        provider = PROVIDERS.get(self.platform)
        if provider is None or self.connection is None:
            return "unsupported"
        if self.ids and not any(provider.takes_delete(pid) for pid in self.ids):
            return "unsupported"
        return provider.capability_state(self.connection, "delete")


def _platform_ids(row) -> list[str]:
    ids = [str(pid) for pid in (row.platform_post_ids or []) if pid]
    if not ids and row.platform_post_id:
        ids = [str(row.platform_post_id)]
    return ids


def load_deliveries(db: Session, user_id, post_id) -> list[Delivery]:
    """Every delivery of ``post_id`` that put something on a platform, the
    user's own only, with what of it is already deleted. Oldest first."""
    scheduled = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.user_id == user_id,
            ScheduledPost.post_id == post_id,
            ScheduledPost.status.in_(("published", "failed", "publishing")),
        )
        .all()
    )
    direct = (
        db.query(PublishTask)
        .filter(
            PublishTask.user_id == user_id,
            PublishTask.post_id == post_id,
            PublishTask.status.in_(("success", "failed", "publishing")),
        )
        .all()
    )
    connection_ids = {r.social_connection_id for r in direct if r.social_connection_id}
    connections = {
        c.id: c
        for c in db.query(SocialConnection).filter(SocialConnection.id.in_(connection_ids)).all()
    } if connection_ids else {}

    out: list[Delivery] = []
    for row in scheduled:
        conn = row.social_connection
        out.append(Delivery("scheduled", row, conn, conn.platform if conn else "", _platform_ids(row)))
    for row in direct:
        out.append(Delivery("direct", row, connections.get(row.social_connection_id), row.platform, _platform_ids(row)))
    out = [d for d in out if d.ids]
    out.sort(key=lambda d: d.row.created_at)
    _add_plug_ids(db, out)
    if out:
        records = db.query(PlatformDeletion).filter(
            PlatformDeletion.delivery_id.in_([d.id for d in out])
        ).all()
        by_delivery: dict[uuid.UUID, list[PlatformDeletion]] = {}
        for rec in records:
            by_delivery.setdefault(rec.delivery_id, []).append(rec)
        for d in out:
            recs = by_delivery.get(d.id, [])
            d.done = {r.platform_post_id for r in recs if r.status in DONE_STATUSES}
            failed = [r for r in recs if r.status == FAILED]
            d.failure_code = failed[0].failure_code if failed else None
    return out


def _add_plug_ids(db: Session, deliveries: list[Delivery]) -> None:
    """Each delivery's Auto-plug reply (sent, or unknown with an id), and a
    Bluesky repost record, as its last ids: deleted first, counted and
    recorded like a part. A repost on X or Threads goes with its source."""
    from sqlalchemy import or_

    from app.models.post_plug_run import ACTION_DONE, ACTION_UNKNOWN, PostPlugRun

    scheduled = [d.id for d in deliveries if d.kind == "scheduled"]
    direct = [d.id for d in deliveries if d.kind == "direct"]
    if not scheduled and not direct:
        return
    runs = db.query(PostPlugRun).filter(or_(
        PostPlugRun.scheduled_post_id.in_(scheduled), PostPlugRun.publish_task_id.in_(direct),
    )).all()
    by_delivery = {
        ("scheduled", r.scheduled_post_id) if r.scheduled_post_id else ("direct", r.publish_task_id): r
        for r in runs
    }
    for d in deliveries:
        run = by_delivery.get((d.kind, d.id))
        if run is None:
            continue
        extra = []
        if run.reply_platform_post_id and run.reply_status in (ACTION_DONE, ACTION_UNKNOWN):
            extra.append(run.reply_platform_post_id)
        if d.platform == "bluesky" and run.repost_status == ACTION_DONE and (run.repost_platform_id or "").startswith("at://"):
            extra.append(run.repost_platform_id)
        d.ids.extend(pid for pid in extra if pid not in d.ids)


def _require_post(db: Session, user_id, post_id, deliveries: list[Delivery]) -> None:
    if deliveries:
        return
    owned = db.query(Post.id).filter(Post.id == post_id, Post.user_id == user_id).first()
    if owned is None:
        raise PostNotFound(str(post_id))


def describe(d: Delivery) -> dict:
    conn = d.connection
    return {
        "delivery_kind": d.kind,
        "delivery_id": str(d.id),
        "connection_id": str(conn.id) if conn else None,
        "platform": d.platform,
        "username": conn.platform_username if conn else None,
        # A chat with no @username (Telegram) is named by its title.
        "display_name": conn.platform_display_name if conn else None,
        "capability": d.capability,
        "status": d.status,
        "parts_total": len(d.ids),
        "parts_deleted": sum(1 for pid in d.ids if pid in d.done),
        "failure_code": d.failure_code if d.status != DELETED else None,
    }


def platform_delete_state(db: Session, user_id, post_id) -> list[dict]:
    """What the dialog lists: each delivery, whether it may be deleted, how far it got."""
    deliveries = load_deliveries(db, user_id, post_id)
    _require_post(db, user_id, post_id, deliveries)
    return [describe(d) for d in deliveries]


def _record(db: Session, d: Delivery, index: int, pid: str, status: str,
            code: Optional[str] = None, error: Optional[str] = None) -> None:
    now = datetime.now(timezone.utc)
    stmt = pg_insert(PlatformDeletion).values(
        id=uuid.uuid4(),
        user_id=d.row.user_id,
        social_connection_id=d.connection_id,
        platform=d.platform,
        post_id=d.row.post_id,
        delivery_kind=d.kind,
        delivery_id=d.id,
        platform_post_id=pid,
        part_index=index,
        status=status,
        failure_code=code,
        last_error=error,
        attempts=1,
        completed_at=now,
    )
    db.execute(stmt.on_conflict_do_update(
        constraint="uq_platform_deletions_part",
        set_={
            "status": status,
            "failure_code": code,
            "last_error": error,
            "attempts": PlatformDeletion.attempts + 1,
            "completed_at": func.now(),
        },
    ))
    db.commit()


async def _delete_delivery(db: Session, d: Delivery) -> None:
    from app.services.publish import added_comment
    from app.services.publish.cancel import _stop_if_waiting

    if added_comment.is_open(d.row) and not _stop_if_waiting(db, d.row):
        return  # its added comment is going out this moment: nothing is deleted under it
    provider = PROVIDERS[d.platform]
    for index in range(len(d.ids) - 1, -1, -1):
        pid = d.ids[index]
        if pid in d.done:
            continue
        db.commit()  # no transaction stays open across the platform call
        try:
            outcome = await provider.delete_post(db, d.connection, pid, is_first=index == 0)
        except deletion.DeleteFailed as exc:
            db.rollback()
            _record(db, d, index, pid, FAILED, exc.code, exc.detail[:500])
            d.failure_code = exc.code
            return
        except Exception as exc:  # recorded and reported; the part stays live
            db.rollback()
            logger.error("Platform delete of %s part %d (%s) failed", d.id, index, d.platform, exc_info=True)
            _record(db, d, index, pid, FAILED, deletion.PLATFORM_ERROR, type(exc).__name__)
            d.failure_code = deletion.PLATFORM_ERROR
            return
        _record(db, d, index, pid, outcome)
        d.done.add(pid)
        if index == 0:  # part 1 is gone: its Auto-plug has nothing to watch
            from app.services.plugs.runs import cancel_for_delivery

            cancel_for_delivery(db, d.id, "deleted")
    d.failure_code = None


async def request_platform_delete(
    db: Session, user, post_id, connection_ids: list, delivery_ids: Optional[list] = None,
) -> list[dict]:
    """Delete ``post_id``'s deliveries on the named accounts from their platforms.

    ``delivery_ids``, when given, names the deliveries themselves: one account
    can hold two published copies of the post, and only the ticked one goes.

    Answers every delivery of the post (``describe``) after the attempt. A
    named account with nothing deletable — not available there, still
    sending, already deleted — is left as it is and reads so in the answer.

    403 ``network_not_available``, before anything is deleted, when a named
    delivery is on a preview network the user may not use (a reviewer since
    demoted), as the edit refuses it (``platform_edit``).
    """
    from app.services.networks.registry import require_network_available

    deliveries = load_deliveries(db, user.id, post_id)
    _require_post(db, user.id, post_id, deliveries)
    wanted = {str(cid) for cid in connection_ids}
    wanted_deliveries = {str(did) for did in delivery_ids or []}
    named = [
        d for d in deliveries
        if (str(d.id) in wanted_deliveries if wanted_deliveries else str(d.connection_id) in wanted)
    ]
    for d in named:
        require_network_available(user, d.platform)
    for d in named:
        if d.capability != "available" or d.status not in (PUBLISHED, PARTLY_DELETED):
            continue
        try:
            await _delete_delivery(db, d)
        except UnsupportedCapability:
            logger.error("Provider %s declares delete available but does not implement it", d.platform)
    return [describe(d) for d in deliveries]
