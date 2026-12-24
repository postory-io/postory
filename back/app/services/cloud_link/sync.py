"""One exchange between this copy and its user's account on Postory Cloud.

The cloud's changes are taken first, so a change made here is written over what the cloud holds now and
both sides of a conflict are known. A post due soon goes before everything else, and again between any
two records.
"""

import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models.sync import CloudLink, SyncAlias, SyncChange
from app.models.user import User
from app.services.sync import journal
from app.services.sync.journal import MEDIA, POST

from . import accounts, deliveries, posts, records
from .client import Cloud, Refused, Unreachable
from .exchange import Exchange

logger = logging.getLogger(__name__)

#: One run ends by then and the next goes on from the same place.
BUDGET = 240.0
PAGE = 50
#: A post due within it is handed over before anything else.
NEAR = timedelta(minutes=15)
#: Pauses between runs, in seconds: something is going on, nothing is, the cloud refuses the key.
BUSY, IDLE, STOPPED = 10, 60, 300
#: How long after a change the link counts as busy.
STAYS_BUSY = timedelta(minutes=5)

FAULT = "sync_failed"
#: A record being tried again is looked at next then, should this run end under it (the cloud went away, a restart).
HELD = timedelta(seconds=2 * BUDGET)


class KeyStopped(Exception):
    """The cloud takes nothing from this key until its user acts."""

    def __init__(self, no: Refused):
        super().__init__(no.message)
        self.code, self.message = no.code, no.message


@contextmanager
def _only_one(user_id):
    """One run at a time per user. The lock is the connection's, so a killed worker leaves none behind."""
    from app.database import engine

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as held:
        key = {"key": f"cloud-link|{user_id}"}
        if not held.execute(text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), key).scalar():
            yield False
            return
        try:
            yield True
        finally:
            held.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), key)


def _guarded(x: Exchange, kind: str, local_id, step: Callable[[], object], *, remote_id=None) -> None:
    """Do one record. What the cloud or this copy refuses is noted on it and stops no other."""
    try:
        step()
        return
    except Unreachable:
        x.db.rollback()
        raise
    except Refused as no:
        x.db.rollback()
        if no.status in (401, 403):
            raise KeyStopped(no) from no
        code, message = no.code, no.message
    except HTTPException as no:
        x.db.rollback()
        detail = no.detail if isinstance(no.detail, dict) else {"message": no.detail}
        code = getattr(no, "code", None) or detail.get("code") or "refused"
        message = str(detail.get("message") or "This copy could not take the change.")
    except Exception as exc:  # noqa: BLE001 - noted on the record, and tried again
        x.db.rollback()
        logger.error("A record did not sync", extra={"failure_kind": "cloud_sync_failed", "kind": kind}, exc_info=exc)
        code, message = FAULT, "This change could not be synced."
    if kind == POST and remote_id is None:
        posts.refused(x, local_id, Refused(409, code, message))
    else:
        x.refused(kind, local_id, code, message, remote_id=remote_id)


def _take(x: Exchange, doc: dict) -> None:
    kind, row = doc["kind"], x.alias_of(doc["kind"], doc["id"])
    if kind == POST:
        _guarded(x, POST, doc["id"], lambda: posts.take(x, doc), remote_id=doc["id"])
        return
    if not x.link.sync_content or row is None and not _wanted(x, kind, doc):
        # Off, a label, folder, skill or file travels only with a post that needs it (``records.bring_needs``).
        return
    _guarded(x, kind, row.local_id if row else doc["id"], lambda: records.take(x, doc), remote_id=doc["id"])


def _wanted(x: Exchange, kind: str, doc: Optional[dict]) -> bool:
    """Whether a label, folder, skill or file not paired yet travels on its own. One a post needs goes with
    the post; a file kept for one post alone is no library file."""
    return bool(x.link.sync_content and doc and not (kind == MEDIA and not doc.get("deleted") and not doc["content"]["keep"]))


def _give(x: Exchange, kind: str, local_id) -> None:
    if kind == POST:
        _guarded(x, POST, local_id, lambda: posts.give(x, local_id))
    elif x.link.sync_content and (x.alias(kind, local_id) is not None or _wanted(x, kind, x.here(kind, local_id))):
        _guarded(x, kind, local_id, lambda: records.give(x, kind, str(local_id)))


def _again(x: Exchange, row: SyncAlias) -> None:
    """A record put off: read there once more, then given."""
    kind, local_id, remote_id = row.kind, row.local_id, row.remote_id
    held = row.retry_at = datetime.now(timezone.utc) + HELD
    x.db.commit()
    if remote_id is not None:
        def read() -> None:
            answer = x.cloud.push({"kind": kind, "id": str(remote_id), "key": str(local_id)})
            if answer["status"] == "refused":
                raise Refused(409, answer["error"]["code"], answer["error"]["message"])
            if answer.get("doc"):
                (posts if kind == POST else records).take(x, {**answer["doc"], "kind": kind})

        _guarded(x, kind, local_id, read, remote_id=remote_id)
        row = x.alias(kind, local_id)
        if row is None or row.retry_at not in (None, held) and row.error_code:
            return
        held = row.retry_at = datetime.now(timezone.utc) + HELD
        x.db.commit()
    _give(x, kind, local_id)
    row = x.alias(kind, local_id)
    if row is not None and row.retry_at == held:  # nothing put it off again
        row.retry_at = None
        x.db.commit()


def _due_first(x: Exchange) -> None:
    """Hand over the posts whose time is near, each once in a run as it stands."""
    if x.rushing:
        return
    x.rushing = True
    try:
        for post_id in list(deliveries.waiting(x, NEAR)):
            deliveries.stop_denied(x, post_id)
            row = x.alias(POST, post_id)
            agreed = (row.deliveries if row else None) or {}
            waits = {i: state for i, r in deliveries.rows(x, post_id).items()
                     if (deliveries.is_live(r) or i in agreed) and agreed.get(i) != (state := deliveries.state(x, r))}
            if waits and x.rushed.get(post_id) != waits:
                x.rushed[post_id] = waits
                _give(x, POST, post_id)
    finally:
        x.rushing = False


def _state(x: Exchange, answer: dict) -> None:
    x.link.state = {**(x.link.state or {}), "account": answer["account"]}
    accounts.sync(x.db, x.user, x.link, answer["accounts"])
    x.read_accounts()


def _as_it_is_now(x: Exchange, doc: dict) -> Optional[dict]:
    """A record of the page in hand that was written from here after the page was read. None: not told now,
    and its change comes again."""
    x.db.commit()  # no transaction across a call
    kind, remote_id = doc["kind"], doc["id"]
    row = x.alias_of(kind, remote_id)
    answer = x.cloud.push({"kind": kind, "id": remote_id, "key": str(row.local_id) if row else remote_id})
    if answer["status"] == "refused":
        if row is not None:
            x.look_again(row)
        return None
    if not answer.get("doc"):
        return {"kind": kind, "id": remote_id, "deleted": True, "age": 0.0}
    return {**answer["doc"], "kind": kind}


def _pull(x: Exchange, until: float) -> tuple[bool, bool]:
    """``(anything changed, all of it read)``."""
    found = False
    while True:
        cursor, synced = x.link.pull_cursor, x.link.sync_content
        x.db.commit()  # no transaction across a call
        x.given.clear()
        answer = x.cloud.changes(cursor)
        read_at = time.monotonic()
        _state(x, answer)
        for doc in answer["changes"]:
            _due_first(x)
            if time.monotonic() > until:
                return True, False
            if (doc["kind"], doc["id"]) in x.given:
                doc = _as_it_is_now(x, doc)
            else:  # an age is as of the page's reading (``exchange.theirs_age``)
                doc = {**doc, "read_at": read_at}
            if doc:
                _take(x, doc)
            found = True
        x.db.commit()
        if not x.move_cursor("pull_cursor", cursor, answer["cursor"], synced=synced):
            return True, False
        if not answer["more"]:
            return found, True


def _put_off(x: Exchange, until: float) -> bool:
    due = x.db.query(SyncAlias).filter(
        SyncAlias.user_id == x.user.id, SyncAlias.retry_at <= datetime.now(timezone.utc),
    )
    if not x.link.sync_content:
        # Off, a label, folder, skill or file waits for it to be on again; a post needs it, it goes then.
        due = due.filter(SyncAlias.kind == POST)
    rows = due.order_by(SyncAlias.retry_at).limit(PAGE).all()
    for key in [(row.kind, row.local_id) for row in rows]:
        _due_first(x)
        if time.monotonic() > until:
            return True
        row = x.alias(*key)
        if row is not None:
            _again(x, row)
    return bool(rows)


def _push(x: Exchange, until: float) -> tuple[bool, bool]:
    found = False
    while True:
        cursor, synced = x.link.push_cursor, x.link.sync_content
        page = journal.read(x.db, x.user.id, cursor, PAGE)
        x.db.commit()
        for change in sorted(page.changes, key=lambda c: journal.KINDS.index(c.kind)):
            _due_first(x)
            if time.monotonic() > until:
                return True, False
            _give(x, change.kind, change.id)
            found = True
        x.db.commit()
        if not x.move_cursor("push_cursor", cursor, page.cursor, synced=synced):
            return True, False
        if not page.more:
            return found, True


def _tell_version(x: Exchange) -> None:
    """The release this copy runs, told the cloud once after each update (it was told at the link): the cloud may
    ask a copy too old for it to update."""
    if (x.link.state or {}).get("version") == settings.app_version:
        return
    x.db.commit()  # no transaction across a call
    x.cloud.call("POST", "/link", json={"url": settings.frontend_url, "version": settings.app_version})
    x.link.state = {**(x.link.state or {}), "version": settings.app_version}
    x.db.commit()


def _exchange(x: Exchange) -> tuple[bool, bool]:
    _tell_version(x)
    until = time.monotonic() + BUDGET
    took, all_taken = _pull(x, until)
    if not all_taken:
        return True, False
    tried = _put_off(x, until)
    gave, all_given = _push(x, until)
    _due_first(x)
    return took or tried or gave, all_given


def _next(x: Exchange, changed: bool, finished: bool) -> float:
    now = datetime.now(timezone.utc)
    if changed:
        x.link.state = {**(x.link.state or {}), "busy_until": (now + STAYS_BUSY).isoformat()}
    busy_until = (x.link.state or {}).get("busy_until")
    busy = busy_until is not None and datetime.fromisoformat(busy_until) > now
    if not finished:
        return 0
    return BUSY if busy or deliveries.waiting(x, NEAR) else IDLE


def run(db: Session, user_id) -> bool:
    """One exchange for this user, when one is due. False when it is not, or another is going on."""
    user_id = UUID(str(user_id))
    with _only_one(user_id) as mine:
        link = db.get(CloudLink, user_id, populate_existing=True) if mine else None
        user = db.get(User, user_id) if link else None
        started = datetime.now(timezone.utc)
        if user is None or link.next_at > started:
            return False
        # A kick while this runs moves ``next_at`` off this mark, and the next run follows at once.
        mark = link.next_at = started + timedelta(seconds=2 * BUDGET)
        db.commit()
        x = Exchange(db, user, link, Cloud(link.url, link.key))
        x.read_accounts()
        x.before_transfer = lambda: _due_first(x)
        try:
            changed, finished = _exchange(x)
            pause, problem = _next(x, changed, finished), None
            link.synced_at = started
            link.state = {**(link.state or {}), "behind": not finished}  # Settings: still bringing things over
        except Unreachable as no:
            db.rollback()
            logger.warning("Postory Cloud did not answer", extra={"failure_kind": "cloud_unreachable", "why": str(no)})
            pause, problem = 3 * BUSY, (no.code, "Postory Cloud could not be reached.")
        except (KeyStopped, Refused) as no:
            db.rollback()
            pause, problem = STOPPED, (no.code, no.message)
        if problem:
            link.error_at = link.error_at if link.error_code == problem[0] else started
            link.error_code = problem[0][:64]
            db.commit()
            deliveries.give_up(x, *problem)
        else:
            link.error_code = link.error_at = None
            db.commit()
        db.query(CloudLink).filter(CloudLink.user_id == user_id, CloudLink.next_at == mark).update(
            {CloudLink.next_at: datetime.now(timezone.utc) + timedelta(seconds=pause)}, synchronize_session=False)
        db.commit()
        return True


def due(db: Session) -> list[UUID]:
    """Whose exchange is due: its time came, or something changed here since the last one. Commits."""
    now = datetime.now(timezone.utc)
    changed = exists().where(SyncChange.user_id == CloudLink.user_id, SyncChange.changed_at > CloudLink.synced_at)
    # A run going on has its ``next_at`` further off; a link in trouble waits its pause out.
    db.query(CloudLink).filter(
        CloudLink.next_at > now, CloudLink.next_at <= now + timedelta(seconds=IDLE), CloudLink.error_code.is_(None), changed,
    ).update({CloudLink.next_at: now}, synchronize_session=False)
    db.commit()
    return [user_id for (user_id,) in db.query(CloudLink.user_id).filter(CloudLink.next_at <= now)]


def kick(db: Session, user_id) -> None:
    """Something waits to go out: the next exchange is now. Commits. Never raises."""
    try:
        linked = db.query(CloudLink).filter(CloudLink.user_id == user_id).update(
            {CloudLink.next_at: datetime.now(timezone.utc)}, synchronize_session=False)
        db.commit()
        if linked:
            from app.tasks.cloud_sync import sync_one

            sync_one.delay(str(user_id))
    except Exception:  # noqa: BLE001 - the schedule picks it up
        db.rollback()
        logger.error("A cloud sync could not be started", exc_info=True)


__all__ = ["due", "kick", "run"]
