"""A post's deliveries on the cloud's accounts.

The cloud sends them. A delivery planned here is asked for there under its own id, and what becomes of
it comes back into the same row: the calendar, the alerts and the webhooks of this copy see an ordinary
delivery. ``SyncAlias.deliveries`` holds each one as both sides last agreed on it, so a delivery changed
here since is asked for again, and one that only the cloud changed is taken.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import lazyload

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.sync import documents
from app.services.sync.journal import MEDIA, POST

from .exchange import Exchange

logger = logging.getLogger(__name__)

#: Planned in the cloud, not here: nobody here asked for it, no app of this copy answers for it.
VIA = "cloud"

LIVE, CANCELLING, FAILED = "live", "cancelling", "failed"
IN_FLIGHT = ("pending", "publishing")

GONE, ALREADY_OUT = "sync_delivery_gone", "sync_already_out"
#: Not a no: the same ask is made again.
TRANSIENT = ("sync_failed", "delivery_publishing", "sync_file_stuck", "upload_bytes_daily_limit", "uploads_in_progress")

#: Nobody answers for a post this long after its time: its user is told.
PATIENCE = timedelta(minutes=15)

#: Why the cloud did not take or send a post, in this copy's words.
_HERE = {
    "subscription_required": failure_codes.CLOUD_PLAN_NEEDED,
    failure_codes.PLAN_NEEDED: failure_codes.CLOUD_PLAN_NEEDED,
    failure_codes.CREDITS_EXHAUSTED: failure_codes.CLOUD_PLAN_NEEDED,
    "sync_key_stopped": failure_codes.CLOUD_KEY_STOPPED,
    "cloud_key_refused": failure_codes.CLOUD_KEY_STOPPED,
    "sync_too_late": failure_codes.CLOUD_TOO_LATE,
    "sync_account_gone": failure_codes.CONNECTION_MISSING,
    "sync_file_missing": failure_codes.MEDIA_UNAVAILABLE,
}


def _code(there: Optional[str]) -> Optional[str]:
    if there is None:
        return None
    return _HERE.get(there) or (there if there in failure_codes.FAILURE_CODES else failure_codes.CLOUD_REFUSED)


# What each side holds ----------------------------------------------------------
def rows(x: Exchange, post_id) -> dict[str, object]:
    """This copy's deliveries of a post on the cloud's accounts, by id."""
    mirrored = [UUID(value) for value in x.mirrored]
    if not mirrored:
        return {}
    scheduled = x.db.query(ScheduledPost).options(lazyload("*")).filter(
        ScheduledPost.post_id == post_id, ScheduledPost.user_id == x.user.id, ScheduledPost.mode == "auto",
        ScheduledPost.social_connection_id.in_(mirrored),
    )
    direct = x.db.query(PublishTask).filter(
        PublishTask.post_id == post_id, PublishTask.user_id == x.user.id, PublishTask.social_connection_id.in_(mirrored),
    )
    return {str(row.id): row for row in [*scheduled, *direct]}


def _status(row) -> str:
    return "published" if row.status == "success" else row.status


def _time(row) -> Optional[str]:
    return documents.moment(
        (row.attempted_at or row.created_at) if isinstance(row, PublishTask) else row.scheduled_at)


def _confirmed(x: Exchange, row) -> Optional[dict]:
    """The copy its user approved in an AI app: it goes out as approved."""
    from app.services.publish.mcp_authorization import is_mcp_delivery

    if isinstance(row, PublishTask):
        if not is_mcp_delivery(row) or not row.resolved_parts:
            return None
    elif row.parts_confirmed_at is None:
        return None
    return _named_there({"parts": row.resolved_parts, "settings": row.confirmed_settings or {}}, x.ids_there)


def _named_there(confirmed: dict, ids_of) -> dict:
    """An approved copy with its library files (a cover) under the other side's ids, wherever it names them:
    its settings, and the network settings frozen with a part."""
    parts, settings = confirmed["parts"], confirmed["settings"]
    entries = [settings, *(part.get("network_settings") or {} for part in parts)]
    ids = ids_of([
        (MEDIA, entry[key]) for entry in entries for key in documents.FILE_SETTINGS if isinstance(entry.get(key), str)])

    def named(entry: dict) -> dict:
        return documents.translate_settings(entry, lambda value: ids.get((MEDIA, value), value))

    return {
        **confirmed, "settings": named(settings),
        "parts": [{**part, "network_settings": named(part["network_settings"])} if part.get("network_settings") else part
                  for part in parts],
    }


def state(x: Exchange, row) -> dict:
    status = _status(row)
    if status in IN_FLIGHT:
        status = CANCELLING if row.cancel_requested_at is not None else LIVE
    confirmed = _confirmed(x, row) if status == LIVE else None
    raw = json.dumps(confirmed, sort_keys=True, default=str) if confirmed else ""
    return {"at": _time(row), "status": status, "confirmed": hashlib.sha256(raw.encode()).hexdigest()[:16] if raw else None}


def is_live(row) -> bool:
    return _status(row) in IN_FLIGHT


# Asking the cloud ---------------------------------------------------------------
def asks(x: Exchange, post_id, agreed: dict) -> dict:
    """What the cloud's queue does not hold yet: ``{set, cancel}``."""
    mine = {row_id: (row, state(x, row)) for row_id, row in rows(x, post_id).items()}
    wanted, cancel = [], []
    for row_id, (row, now) in mine.items():
        before = agreed.get(row_id)
        if now["status"] == LIVE and before != now:
            wanted.append({
                "id": row_id, "account": str(row.social_connection_id), "at": now["at"],
                "now": isinstance(row, PublishTask), "confirmed": _confirmed(x, row),
                "since": documents.moment(x.began),
            })
        elif before and before["status"] == LIVE and now["status"] in (CANCELLING, "cancelled", "skipped", FAILED):
            # A failed one too: its user was told it did not go out, so what the cloud still holds of it must not.
            cancel.append(row_id)
    cancel += [row_id for row_id, before in agreed.items() if before["status"] == LIVE and row_id not in mine]
    return {"set": wanted, "cancel": cancel}


def taken_back(agreed: dict, asked: dict, cancel: list, again: set[str]) -> None:
    """What is agreed once the cloud heard these cancels. One that failed here keeps its failure and its reason,
    whatever the cloud now says of it."""
    for row_id in cancel:
        if row_id not in again:
            agreed.pop(row_id, None)
            if row_id in asked and asked[row_id]["status"] != FAILED:
                agreed[row_id] = asked[row_id]


# Telling this copy ---------------------------------------------------------------
def fail(x: Exchange, row, code: str, message: str) -> None:
    """A delivery the cloud will not send: failed here, its user told. Commits."""
    _outcome(x, row, "failed", error=message, code=_code(code))


def _outcome(
    x: Exchange, row, status: str, *, error: Optional[str] = None, code: Optional[str] = None,
    media_reason: Optional[str] = None, url: Optional[str] = None, platform_id: Optional[str] = None,
    at: Optional[datetime] = None,
) -> None:
    """The end of a delivery, reported as this copy's own publisher reports one. Commits."""
    from app.services.media import refresh_media_retention_after_publish
    from app.services.task_redis import clear_publish_task, set_publish_result
    from app.tasks.publisher import outcomes
    from app.tasks.publisher.settlement import record_publish_task_outcome

    if isinstance(row, PublishTask):
        task_id, platform, user_id = row.celery_task_id, row.platform, str(row.user_id)
        record_publish_task_outcome(
            x.db, row.id, "success" if status == "published" else "failed", error, permalink=url,
            platform_post_id=platform_id, failure_code=code, media_reason=media_reason,
        )
        if task_id:
            result = {"status": "completed", "permalink": url, "platform_post_id": platform_id} \
                if status == "published" else {"status": "failed", "error": error, "failure_code": code}
            try:
                set_publish_result(task_id, {**result, "platform": platform})
                clear_publish_task(user_id, task_id)
            except Exception:  # noqa: BLE001 - the row holds the outcome
                logger.error("Redis publish bookkeeping failed", exc_info=True)
        if status != "published":
            _tell(x, row, error, code, media_reason)
        return
    row.status, row.last_error, row.failure_code, row.media_reason = status, error, code, media_reason
    row.next_retry_at = row.next_part_at = row.continuation_claimed_at = None
    if status == "published":
        row.platform_post_url, row.platform_post_id, row.published_at = url, platform_id, at
        refresh_media_retention_after_publish(x.db, row.post_id, at)
    outcomes.commit_scheduled_outcome(x.db, row, success=status == "published")
    if status == "published":
        return
    connection = x.db.get(SocialConnection, row.social_connection_id)
    outcomes.notify_scheduled_failure(
        x.db, row, connection, error=error or "", duration_ms=0, media_reason=media_reason)


def _tell(x: Exchange, row: PublishTask, error, code, media_reason) -> None:
    from app.services.publish_failure_alert import notify_publish_failure

    notify_publish_failure(
        x.db, user_id=row.user_id, post_id=row.post_id,
        connection=x.db.get(SocialConnection, row.social_connection_id), platform=row.platform, failure_code=code,
        dedup_key=f"publish_task:{row.id}", media_reason=media_reason, delivery=row,
    )


def _moment(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


def _follow(x: Exchange, row, there: dict) -> None:
    """Write the cloud's word on a delivery into its row here. Commits."""
    status, was_live = there["status"], is_live(row)
    if there["parts_out"] or there["platform_ids"]:
        row.published_part_count, row.platform_post_ids = there["parts_out"], there["platform_ids"]
    ended = status in ("published", "failed")
    if ended and _status(row) != status:
        say = dict(error=there["error"], code=_code(there["code"]), media_reason=there["media_reason"], url=there["url"],
                   platform_id=there["platform_id"], at=_moment(there["published_at"]))
        if was_live or status == "published":
            _outcome(x, row, status, **say)
            return
    if isinstance(row, PublishTask):
        if status in ("cancelled", "skipped") and was_live:
            _outcome(x, row, "failed", error=there["error"] or "This post was cancelled in Postory Cloud.", code=failure_codes.CANCELLED)
        else:
            x.db.commit()
        return
    row.status, row.scheduled_at = status, _moment(there["at"]) or row.scheduled_at
    row.last_error, row.failure_code, row.media_reason = there["error"], _code(there["code"]), there["media_reason"]
    row.platform_post_url, row.platform_post_id = there["url"], there["platform_id"]
    row.published_at = _moment(there["published_at"]) or row.published_at
    if status not in IN_FLIGHT:
        row.cancel_requested_at = None
    if there["confirmed"] is None and row.parts_confirmed_at is not None and status == "pending":
        row.parts_confirmed_at = row.resolved_parts = row.confirmed_settings = None
    x.db.commit()


def _add(x: Exchange, post_id: UUID, there: dict) -> None:
    confirmed = there["confirmed"]
    if confirmed:
        confirmed = _named_there(confirmed, x.ids_here)
    x.db.add(ScheduledPost(
        id=UUID(there["id"]), post_id=post_id, user_id=x.user.id, social_connection_id=UUID(there["account"]),
        scheduled_at=_moment(there["at"]), status=there["status"], mode="auto", created_via=VIA,
        last_error=there["error"], failure_code=_code(there["code"]), media_reason=there["media_reason"],
        platform_post_url=there["url"], platform_post_id=there["platform_id"], platform_post_ids=there["platform_ids"],
        published_part_count=there["parts_out"], published_at=_moment(there["published_at"]),
        resolved_parts=confirmed["parts"] if confirmed else None,
        confirmed_settings=confirmed["settings"] if confirmed else None,
        parts_confirmed_at=datetime.now(timezone.utc) if confirmed else None,
    ))


def settle(x: Exchange, post_id: UUID, doc: dict, agreed: dict) -> dict:
    """The cloud's word on the deliveries this copy has. What is agreed now, by id. Commits.

    A delivery changed here since the last exchange keeps its change unless the network already has it.
    """
    there = {d["id"]: d for d in doc["deliveries"] if d["account"] in x.mirrored}
    now = {}
    for row_id, row in rows(x, post_id).items():
        before, mine = agreed.get(row_id), state(x, row)
        theirs = there.get(row_id)
        if theirs is None:
            if before is None:
                continue  # not handed over yet
            if mine["status"] == LIVE and mine != before:
                now[row_id] = before
                continue
            if isinstance(row, PublishTask):
                if is_live(row):
                    _outcome(x, row, "failed", error="This post was cancelled in Postory Cloud.", code=failure_codes.CANCELLED)
            elif not (row.status in ("published", "skipped") or row.published_part_count):
                x.db.delete(row)
                x.db.commit()
                continue
            now[row_id] = state(x, row)
            continue
        # Out, or on its way and nobody here asked to stop it: that is so whatever this copy planned.
        out = theirs["status"] == "published" or (theirs["status"] == "publishing" and mine["status"] != CANCELLING)
        if mine != before and not out:
            if before is not None:
                now[row_id] = before
            continue
        if _differs(row, theirs):
            _follow(x, row, theirs)
        now[row_id] = state(x, row)
    return now


def _differs(row, theirs: dict) -> bool:
    return (
        _status(row) != theirs["status"] or _time(row) != theirs["at"] or row.platform_post_url != theirs["url"]
        or (row.published_part_count or 0) != theirs["parts_out"] or row.last_error != theirs["error"]
    )


def add_missing(x: Exchange, post_id: UUID, doc: dict, agreed: dict) -> dict:
    """The cloud's deliveries this copy has not met, as rows of the post. Commits."""
    known = rows(x, post_id)
    now = dict(agreed)
    for there in doc["deliveries"]:
        if there["id"] in known or there["id"] in agreed or there["account"] not in x.mirrored:
            continue
        if there["status"] in ("cancelled", "skipped") and not there["parts_out"]:
            continue
        if x.db.query(ScheduledPost.id).filter(ScheduledPost.id == UUID(there["id"])).first():
            continue
        _add(x, post_id, there)
        x.db.flush()
        now[there["id"]] = state(x, x.db.get(ScheduledPost, UUID(there["id"])))
    x.db.commit()
    return now


def settle_post(x: Exchange, post_id: UUID, doc: dict) -> None:
    """The post's own status after its deliveries: queued, sent, or a draft again. Commits."""
    from app.services.post_status import has_active_delivery, reconcile_post_scheduled_status

    post = x.db.get(Post, post_id, populate_existing=True)
    if post is None:
        return
    mine = rows(x, post_id).values()
    sent = any(_status(row) == "published" for row in mine)
    if has_active_delivery(x.db, post_id, x.user.id):
        post.status = "scheduled"
    elif doc["status"] == "archived" and sent:
        post.status = "archived"
    elif doc["status"] == "draft" and post.status == "scheduled" and not sent \
            and not any(is_live(row) or row.status == "skipped" for row in mine):
        for row in mine:
            if isinstance(row, ScheduledPost) and not row.published_part_count:
                x.db.delete(row)
        post.status = "draft"
    x.db.commit()
    reconcile_post_scheduled_status(x.db, post_id, lock=True)


def refuse(x: Exchange, post_id: UUID, refusals: dict[str, dict]) -> set[str]:
    """Tell this copy which deliveries the cloud would not queue. The ids to ask for again."""
    again = set()
    for row_id, why in refusals.items():
        row = rows(x, post_id).get(row_id)
        if why["code"] in TRANSIENT:
            again.add(row_id)
        elif row is None or not is_live(row) or why["code"] == ALREADY_OUT:
            continue  # what the cloud holds is in its answer
        elif why["code"] == GONE and isinstance(row, ScheduledPost):
            row.status, row.last_error = "cancelled", why["message"]
            x.db.commit()
        else:
            fail(x, row, why["code"], why["message"])
    return again


def waiting(x: Exchange, within: timedelta) -> dict[UUID, list]:
    """Deliveries on the cloud's accounts due ``within`` and still in flight here, by post."""
    mirrored = [UUID(value) for value in x.mirrored]
    if not mirrored:
        return {}
    now = datetime.now(timezone.utc)
    found: dict[UUID, list] = {}
    for row in [
        *x.db.query(ScheduledPost).options(lazyload("*")).filter(
            ScheduledPost.user_id == x.user.id, ScheduledPost.social_connection_id.in_(mirrored),
            ScheduledPost.mode == "auto", ScheduledPost.status.in_(IN_FLIGHT), ScheduledPost.scheduled_at <= now + within,
        ).order_by(ScheduledPost.scheduled_at),
        *x.db.query(PublishTask).filter(
            PublishTask.user_id == x.user.id, PublishTask.social_connection_id.in_(mirrored),
            PublishTask.status.in_(IN_FLIGHT),
        ).order_by(PublishTask.created_at),
    ]:
        found.setdefault(row.post_id, []).append(row)
    return found


def stop_denied(x: Exchange, post_id) -> None:
    """End what an AI app queued and may not deliver any more, before its time: the cloud does not know
    this copy's apps. Commits."""
    from app.services.publish.mcp_authorization import mcp_delivery_denial
    from app.tasks.publisher.scheduled import skip_denied

    for row in rows(x, post_id).values():
        if isinstance(row, PublishTask) or row.status != "pending" or row.cancel_requested_at is not None:
            continue
        denial = mcp_delivery_denial(x.db, row)
        if denial:
            skip_denied(x.db, row, x.db.get(SocialConnection, row.social_connection_id), denial)


def overdue(row) -> bool:
    """Its time passed so long ago that its user is told."""
    return datetime.fromisoformat(_time(row)) < datetime.now(timezone.utc) - PATIENCE


def give_up(x: Exchange, code: str, why: str) -> None:
    """The cloud has not answered: a post whose time passed without reaching it fails here."""
    for post_id, due in waiting(x, timedelta(0)).items():
        row_of = x.alias(POST, post_id)
        agreed = (row_of.deliveries if row_of else None) or {}
        for row in due:
            if overdue(row) and agreed.get(str(row.id)) != state(x, row):
                fail(x, row, code, why)


__all__ = ["add_missing", "asks", "fail", "give_up", "is_live", "overdue", "refuse", "rows", "settle", "settle_post", "state", "stop_denied", "taken_back", "waiting"]
