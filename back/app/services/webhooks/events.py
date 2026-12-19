"""The webhook events: what each one carries, who may receive it, and
:func:`emit` — the transactional outbox every emit point writes through.

``emit(db, …)`` inserts the event and one delivery per matching endpoint into
the CALLER's session, so they commit (or roll back) with the change they
report, and enqueues each delivery only after the OUTERMOST commit — never at
a SAVEPOINT's release, never after a rollback took the rows (a missed enqueue
is caught by the 60 s sweep: the row is due from the start). A user with no
enabled endpoint costs one ``EXISTS`` query and nothing else. ``emit_now``
opens its own session, for a call site already past its commit. The emitters at the bottom never raise into their caller: a
webhook must never turn a publish, a schedule or an import into a failure.

Every body is ``{"id", "type", "timestamp", "data"}`` (Standard Webhooks);
``id`` is also the ``webhook-id`` header. The ``data`` shapes are the pydantic
models below, which the public OpenAPI document publishes under ``webhooks``
(``api/routes/v1/webhooks.py``) and ``/docs/api`` renders.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional, Union

from pydantic import BaseModel
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.mcp.scopes import SCOPE_DATA, SCOPE_READ
from app.models.webhook import WebhookDelivery, WebhookEndpoint, WebhookEvent
from app.services.webhooks.outbox import enqueue_after_commit
from app.services.webhooks.payloads import (
    ImportCompletedData,
    PostFailedData,
    PostPublishedData,
    PostScheduledData,
    ReplyReceivedData,
    WebhookAccount,
    WebhookTestData,
)

logger = logging.getLogger(__name__)

POST_PUBLISHED = "post.published"
POST_FAILED = "post.failed"
POST_SCHEDULED = "post.scheduled"
REPLY_RECEIVED = "reply.received"
IMPORT_COMPLETED = "import.completed"
#: Sent by "Send test" to one endpoint; never subscribed to.
WEBHOOK_TEST = "webhook.test"

#: The events an endpoint can subscribe to, and the scope an API key needs to
#: subscribe to each (a web session may subscribe to all).
EVENT_SCOPES: dict[str, str] = {
    POST_PUBLISHED: SCOPE_READ,
    POST_FAILED: SCOPE_READ,
    POST_SCHEDULED: SCOPE_READ,
    REPLY_RECEIVED: SCOPE_DATA,
    IMPORT_COMPLETED: SCOPE_DATA,
}
EVENT_TYPES: tuple[str, ...] = tuple(EVENT_SCOPES)

#: A received reply older than this is history, not news: an update import that
#: reaches back further does not page the endpoint for it.
REPLY_FRESHNESS = timedelta(hours=48)


EVENT_DATA_MODELS: dict[str, type[BaseModel]] = {
    POST_PUBLISHED: PostPublishedData,
    POST_FAILED: PostFailedData,
    POST_SCHEDULED: PostScheduledData,
    REPLY_RECEIVED: ReplyReceivedData,
    IMPORT_COMPLETED: ImportCompletedData,
    WEBHOOK_TEST: WebhookTestData,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def envelope(event_id: uuid.UUID, type_: str, data: dict) -> dict:
    return {"id": str(event_id), "type": type_, "timestamp": _iso(_now()), "data": data}


def has_endpoints(db: Session, user_id) -> bool:
    return bool(db.execute(select(exists().where(
        WebhookEndpoint.user_id == user_id, WebhookEndpoint.is_enabled.is_(True),
    ))).scalar())


def past_plan(db: Session, user_id) -> set:
    """The enabled webhooks past what the user's plan has: they get nothing and read as
    off (``disabled_reason`` ``plan``). The oldest keep working; nothing is stored, so a
    bigger plan or one turned off brings the next back by itself."""
    from app.models.user import User
    from app.services.plan_limits import plan_features

    ids = list(db.execute(
        select(WebhookEndpoint.id)
        .where(WebhookEndpoint.user_id == user_id, WebhookEndpoint.is_enabled.is_(True))
        .order_by(WebhookEndpoint.created_at, WebhookEndpoint.id)
    ).scalars())
    if len(ids) < 2:
        return set()
    return set(ids[plan_features.cap(db.get(User, user_id), "webhooks"):])


def live_grants(db: Session, grant_ids: Iterable, need: str) -> set:
    """The grants among ``grant_ids`` that may still receive an event needing
    ``need``: not revoked, holding the scope, current with the user's
    ``token_version`` (a password reset or sign-out everywhere stops the key),
    neither the key nor the account's AI access paused, the user not blocked —
    what ``api_keys.verify`` and the guard ask of a call."""
    grant_ids = set(grant_ids)
    if not grant_ids:
        return set()
    from app.models.mcp_oauth import McpOAuthGrant
    from app.models.user import BLOCKED_STATUSES, User

    rows = db.execute(
        select(
            McpOAuthGrant.id, McpOAuthGrant.scopes, McpOAuthGrant.revoked_at, McpOAuthGrant.paused_at,
            McpOAuthGrant.token_version, User.token_version, User.status, User.mcp_access_paused_at,
        )
        .join(User, User.id == McpOAuthGrant.user_id)
        .where(McpOAuthGrant.id.in_(grant_ids))
    )
    return {
        gid for gid, scopes, revoked, paused, grant_version, user_version, status, access_paused in rows
        if revoked is None and paused is None and access_paused is None
        and (grant_version or 0) == (user_version or 0) and status not in BLOCKED_STATUSES
        and need in (scopes or [])
    }


def _granted(db: Session, endpoints: list[WebhookEndpoint], type_: str) -> list[WebhookEndpoint]:
    """Drop endpoints whose creating key may no longer receive the event."""
    need = EVENT_SCOPES.get(type_)
    grant_ids = {ep.mcp_grant_id for ep in endpoints if ep.mcp_grant_id is not None}
    if need is None or not grant_ids:
        return endpoints
    live = live_grants(db, grant_ids, need)
    return [ep for ep in endpoints if ep.mcp_grant_id is None or ep.mcp_grant_id in live]


def emit(
    db: Session,
    *,
    user_id,
    type: str,  # noqa: A002 — the event's own field name
    data: Union[dict, Callable[[], dict]],
    dedupe_key: str,
    connection_id=None,
    endpoint: Optional[WebhookEndpoint] = None,
    enqueue: bool = True,
) -> list:
    """Write one event and its deliveries into ``db`` (not committed); return
    the delivery ids. ``data`` may be a callable, built only when an endpoint
    wants the event. ``endpoint`` sends to that one endpoint (the test send),
    whatever it subscribes to. A ``dedupe_key`` already used writes nothing."""
    if endpoint is not None:
        targets = [endpoint]
    else:
        if not has_endpoints(db, user_id):
            return []
        conn = str(connection_id) if connection_id is not None else None
        targets = [
            ep for ep in db.execute(
                select(WebhookEndpoint).where(
                    WebhookEndpoint.user_id == user_id, WebhookEndpoint.is_enabled.is_(True),
                )
            ).scalars()
            if type in (ep.events or [])
            and (ep.connection_ids is None or conn is None or conn in ep.connection_ids)
        ]
        if targets:
            over = past_plan(db, user_id)
            targets = [ep for ep in targets if ep.id not in over]
        targets = _granted(db, targets, type)
    if not targets:
        return []
    event_id = uuid.uuid4()
    body = envelope(event_id, type, data() if callable(data) else data)
    inserted = db.execute(
        pg_insert(WebhookEvent)
        .values(id=event_id, user_id=user_id, type=type, dedupe_key=dedupe_key[:200], payload=body)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(WebhookEvent.id)
    ).first()
    if inserted is None:
        return []
    now = _now()
    ids = []
    for ep in targets:
        delivery = WebhookDelivery(
            id=uuid.uuid4(), event_id=event_id, endpoint_id=ep.id, status="pending", next_attempt_at=now,
        )
        db.add(delivery)
        ids.append(delivery.id)
    db.flush()
    if enqueue:
        enqueue_after_commit(db, ids)
    return ids


def emit_now(**kwargs) -> list:
    """:func:`emit` in its own session, committed. Never raises."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        ids = emit(db, **kwargs)
        db.commit()
        return ids
    except Exception:  # noqa: BLE001 — a webhook never fails its caller
        db.rollback()
        logger.error("Webhook emit failed (%s)", kwargs.get("type"), exc_info=True)
        return []
    finally:
        db.close()


def drop_connection_events(db: Session, user_id, connection_id) -> int:
    """Delete ``user_id``'s events about ``connection_id`` (``data.account.connection_id``)
    with their deliveries (FK cascade), in ``db``'s transaction: a YouTube Disconnect
    keeps no copy of the channel handle or a video link (privacy §14k). An attempt
    already in flight records nothing (``deliver._record``)."""
    account_id = WebhookEvent.payload["data"]["account"]["connection_id"].astext
    return int(db.execute(
        delete(WebhookEvent)
        .where(WebhookEvent.user_id == user_id, account_id == str(connection_id))
        .execution_options(synchronize_session=False)
    ).rowcount or 0)


# --------------------------------------------------------------------------- #
# The emit points' adapters (each never raises)
# --------------------------------------------------------------------------- #
def _account(db: Session, connection_id, platform: Optional[str] = None) -> Optional[dict]:
    """The account an event is about; a limited-use network's (YouTube: privacy
    §14k, Google's Limited Use) carries only Postory's ids, never its handle."""
    if connection_id is None:
        return None
    from app.models.social_connection import SocialConnection
    from app.services.networks.registry import limited_use

    conn = db.get(SocialConnection, connection_id)
    platform = (conn.platform if conn is not None else platform) or "unknown"
    return WebhookAccount(
        connection_id=str(connection_id), platform=platform,
        handle=conn.platform_username if conn is not None and not limited_use(platform) else None,
    ).model_dump()


#: How much of the post's text an event carries: enough to know which post it is.
POST_TEXT_CAP = 280


def _post_facts(db: Session, post_id, connection_id, sent_parts: Optional[list] = None) -> dict:
    """``post_text`` and ``post_url``. The text is what the delivery sent or sends
    (its snapshot), else the account's own version of the post."""
    from app.config import settings
    from app.models.post import Post
    from app.models.social_connection import SocialConnection
    from app.services.post_variants import effective_post_parts
    from app.utils.posts_list_url import posts_list_post_path

    if isinstance(sent_parts, list) and sent_parts:
        first = sent_parts[0].get("text") if isinstance(sent_parts[0], dict) else None
    else:
        post = db.get(Post, post_id)
        connection = db.get(SocialConnection, connection_id) if connection_id is not None else None
        parts = effective_post_parts(post, connection or connection_id) if post is not None else []
        first = parts[0] if parts else None
    return {
        "post_text": (first or "")[:POST_TEXT_CAP] or None,
        "post_url": f"{settings.frontend_url.rstrip('/')}{posts_list_post_path(post_id)}",
    }


def post_outcome(
    db: Session, *, user_id, post_id, connection_id, platform: Optional[str], delivery_id, kind: str,
    success: bool, permalink: Optional[str] = None, failure_code: Optional[str] = None,
    published_parts: int = 0, attempt_key: str = "", sent_parts: Optional[list] = None,
    failure_message: Optional[str] = None,
) -> None:
    """``post.published`` / ``post.failed`` for one delivery's terminal outcome,
    written into ``db``'s transaction — the caller calls it BEFORE the commit
    of the terminal status, so the event exists exactly when that status does
    (a worker lost between two commits lost the outcome). In a SAVEPOINT: a
    failed event write never rolls back the status."""
    type_ = POST_PUBLISHED if success else POST_FAILED

    def build() -> dict:
        from app.services.networks.registry import limited_use

        account = _account(db, connection_id, platform)
        base = {
            "post_id": str(post_id),
            "delivery": {"id": str(delivery_id), "kind": kind},
            "account": account,
            "published_parts": int(published_parts or 0),
            **_post_facts(db, post_id, connection_id, sent_parts),
        }
        if success:
            link = None if account and limited_use(account["platform"]) else permalink
            return PostPublishedData(**base, permalink=link).model_dump()
        return PostFailedData(**base, failure_code=failure_code, failure_message=failure_message).model_dump()

    def run() -> None:
        emit(
            db, user_id=user_id, type=type_, data=build, connection_id=connection_id,
            dedupe_key=f"{type_}:{kind}:{delivery_id}:{attempt_key}",
        )

    _guarded(db, type_, run)


def _failure_message(row) -> Optional[str]:
    """The public words for the row's failure, as the API's delivery answers say them."""
    from app.services.publish.error_summary import public_delivery_error

    return public_delivery_error(row.failure_code, row.last_error, row.status, row.media_reason)


def post_outcome_for_scheduled(db: Session, sp, *, success: bool) -> None:
    """A ``ScheduledPost``'s terminal outcome, before the commit that writes it."""
    try:
        attempt_key = ""
        if not success:
            # A failed row can be re-armed and fail again: each terminal write
            # is its own, keyed by the write's own ``updated_at`` (flushed).
            db.flush()
            attempt_key = str(int((sp.updated_at or _now()).timestamp()))
        values = dict(
            user_id=sp.user_id, post_id=sp.post_id, connection_id=sp.social_connection_id,
            delivery_id=sp.id, permalink=sp.platform_post_url, failure_code=sp.failure_code,
            published_parts=sp.published_part_count, attempt_key=attempt_key, sent_parts=sp.resolved_parts,
            failure_message=_failure_message(sp),
        )
    except Exception:  # noqa: BLE001
        logger.error("Webhook outcome: could not read the scheduled row", exc_info=True)
        return
    post_outcome(db, platform=None, kind="scheduled", success=success, **values)


def post_outcome_for_task(db: Session, pt) -> None:
    """A Publish-now ``PublishTask``'s terminal outcome (``settlement``), before
    the commit that writes it."""
    try:
        values = dict(
            user_id=pt.user_id, post_id=pt.post_id, connection_id=pt.social_connection_id,
            platform=pt.platform, delivery_id=pt.id, permalink=pt.platform_post_url,
            failure_code=pt.failure_code, published_parts=pt.published_part_count, success=pt.status == "success",
            sent_parts=pt.resolved_parts, failure_message=_failure_message(pt),
        )
    except Exception:  # noqa: BLE001
        logger.error("Webhook outcome: could not read the publish task", exc_info=True)
        return
    post_outcome(db, kind="now", **values)


def _guarded(db: Session, what: str, fn: Callable[[], None]) -> None:
    """Run ``fn`` in a SAVEPOINT of the caller's transaction: a failure rolls
    back only the webhook rows, never the change being reported."""
    try:
        with db.begin_nested():
            fn()
    except Exception:  # noqa: BLE001 — never fails the caller
        logger.error("Webhook %s emit failed", what, exc_info=True)


def post_scheduled(db: Session, rows: Iterable) -> None:
    """``post.scheduled`` for new (or re-armed) delivery rows, in ``db``'s
    transaction — called before the writer's commit."""
    rows = list(rows)
    try:
        if not rows or not has_endpoints(db, rows[0].user_id):
            return
    except Exception:  # noqa: BLE001
        logger.error("Webhook post.scheduled check failed", exc_info=True)
        return

    def run() -> None:
        db.flush()
        for sp in rows:
            def build(sp=sp) -> dict:
                return PostScheduledData(
                    post_id=str(sp.post_id), delivery={"id": str(sp.id), "kind": "scheduled"},
                    account=_account(db, sp.social_connection_id), scheduled_at=_iso(sp.scheduled_at),
                    mode=sp.mode or "auto", created_via=sp.created_via,
                    **_post_facts(db, sp.post_id, sp.social_connection_id, sp.resolved_parts),
                ).model_dump()

            at = sp.scheduled_at
            emit(
                db, user_id=sp.user_id, type=POST_SCHEDULED, data=build, connection_id=sp.social_connection_id,
                dedupe_key=f"{POST_SCHEDULED}:{sp.id}:{int(at.timestamp()) if at else 0}",
            )

    _guarded(db, POST_SCHEDULED, run)


def _reply_time(value) -> Optional[datetime]:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value


#: Run kinds that read an account's comments — a landed one is the baseline a
#: later new comment is news against (``import`` / ``update`` / ``connect``:
#: rows from before).
_READ_KINDS = ("refresh", "import", "update", "connect")


def _has_baseline(db: Session, connection_id, run_id) -> bool:
    """Whether a run of this account other than ``run_id`` already landed."""
    from app.models.x_import import XImportRun

    where = [
        XImportRun.social_connection_id == connection_id,
        XImportRun.kind.in_(_READ_KINDS),
        XImportRun.status.in_(("completed", "partial")),
    ]
    if run_id is not None:
        where.append(XImportRun.id != run_id)
    return bool(db.execute(select(exists().where(*where))).scalar())


def _pages_replies(db: Session, connection, run_id) -> bool:
    """A refresh run (``kind="refresh"``, no mode) or the chat's
    live read of one post (``run_id`` None, ``received_live``) pages once the
    account has a landed read; the account's first read — the connect refresh
    pages nobody, as an initial import did. A pre- row pages on
    ``mode="update"`` alone; an initial import or a back-fill never."""
    from app.models.x_import import XImportRun

    if run_id is not None:
        row = db.execute(select(XImportRun.kind, XImportRun.mode).where(XImportRun.id == run_id)).first()
        if row is None:
            return False
        if row.mode == "update":
            return True
        if row.kind != "refresh":
            return False
    return _has_baseline(db, connection.id, run_id)


def replies_received(db: Session, connection, run_id, rows: list[dict]) -> None:
    """``reply.received`` per newly stored reply posted in the last 48 h — of a
    refresh walk or the chat's live read of one post (``_pages_replies``); the
    dedupe key is the reply, so a comment pages once whichever path saved it.
    A limited-use network's (YouTube) pages none: a reply is all its data."""
    from app.services.networks.registry import limited_use

    def run() -> None:
        if limited_use(connection.platform) or not _pages_replies(db, connection, run_id):
            return
        floor = _now() - REPLY_FRESHNESS
        account = None
        for row in rows:
            posted = _reply_time(row.get("posted_at"))
            if posted is None or posted < floor:
                continue
            account = account or _account(db, connection.id, connection.platform)
            data = ReplyReceivedData(
                account=account, reply_id=str(row["platform_post_id"]), text=row.get("text"),
                author={"username": row.get("author_username"), "display_name": row.get("author_display_name")},
                posted_at=_iso(posted), permalink=row.get("permalink"), parent_post_id=str(row.get("parent_post_id")),
            ).model_dump()
            emit(
                db, user_id=connection.user_id, type=REPLY_RECEIVED, data=data, connection_id=connection.id,
                dedupe_key=f"{REPLY_RECEIVED}:{connection.id}:{row['platform_post_id']}",
            )

    try:
        if not rows or not has_endpoints(db, connection.user_id):
            return
    except Exception:  # noqa: BLE001
        logger.error("Webhook reply.received check failed", exc_info=True)
        return
    _guarded(db, REPLY_RECEIVED, run)


def import_completed(db: Session, run_id) -> None:
    """``import.completed`` when a run lands (``run_state.finalize_run``), in
    its transaction — every run, a read's own 1-credit refresh too (
    was: the free ``mcp_auto`` refresh went unreported)."""
    def run() -> None:
        from app.models.x_import import XImportRun
        row = db.execute(select(
            XImportRun.user_id, XImportRun.social_connection_id, XImportRun.kind, XImportRun.mode,
            XImportRun.trigger, XImportRun.status, XImportRun.new_posts, XImportRun.new_replies,
            XImportRun.new_received_replies, XImportRun.error_code,
        ).where(XImportRun.id == run_id)).first()
        if row is None or not has_endpoints(db, row.user_id):
            return
        data = ImportCompletedData(
            run_id=str(run_id), account=_account(db, row.social_connection_id), kind=row.kind, mode=row.mode,
            status=row.status, new_posts=row.new_posts or 0, new_replies=row.new_replies or 0,
            new_received_replies=row.new_received_replies or 0, error_code=row.error_code,
        ).model_dump()
        emit(
            db, user_id=row.user_id, type=IMPORT_COMPLETED, data=data, connection_id=row.social_connection_id,
            dedupe_key=f"{IMPORT_COMPLETED}:{run_id}",
        )

    _guarded(db, IMPORT_COMPLETED, run)
