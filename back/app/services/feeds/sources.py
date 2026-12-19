"""A user's feeds: preview, add, change, remove, check now, and the items list.

The operations of the web (``api/routes/feeds.py``), MCP and ``/api/v1``
(``mcp/feed_ops.py``) over the owner's rows only —
another user's feed is ``not_found``. A refusal is a :class:`FeedError` with a
fixed ``code`` each caller maps to a status and its words:
``not_found``, ``conflict`` (the URL is already a feed; ``feed_id`` names it),
``limit``, ``invalid_argument`` (no account, unknown mode),
``app_disconnected`` (the grant arming it stopped meanwhile), and the fetch and
parse codes (``fetch.FETCH_ERROR_CODES``, ``not_a_feed``).

**A grant's feed.** An auto-publish feed an AI app or API key created, or whose
publishing it armed (mode, accounts, turning it on), remembers that grant
(``FeedSource.mcp_grant_id``, ``grant_id`` here): the deliveries it queues are
the grant's (``drafts._auto_schedule``), and the grant's revoke or publish-scope
removal turns it off and keeps whose it is (:func:`stop_grant_feeds`, from
``publish/mcp_cancel.cancel_grant_deliveries``). The user arming it in the web
app (``grant_id`` None) makes it theirs again; a draft or queue feed is always
the user's. :func:`after_update` and :func:`after_check` start the worker the
same way for every caller.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional, Sequence
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.feed import FEED_MODES, FeedEntry, FeedSource
from app.models.user import User
from app.services.feeds import drafts, ingest
from app.services.feeds.fetch import FeedFetchError, check_url, fetch_feed
from app.services.feeds.parse import FeedParseError, parse_feed
from app.services.plan_limits import plan_features

#: Feeds one user may follow.
MAX_SOURCES = 10
#: Accounts one feed writes for.
MAX_ACCOUNTS = 5
PREVIEW_ENTRIES = 3
ENTRIES_PAGE = 50


class FeedError(Exception):
    def __init__(self, code: str, **fields: Any) -> None:
        super().__init__(code)
        self.code = code
        self.fields = fields


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def status_of(source: FeedSource) -> str:
    """``active`` | ``off`` (the user's switch) | ``paused_credits`` | ``paused_failing`` | ``paused_plan``."""
    if not source.is_active:
        return "off"
    if source.paused_reason:
        return f"paused_{source.paused_reason}"
    return "active"


def source_row(
    source: FeedSource, counts: Optional[dict[str, int]] = None, wait: Optional[drafts.WaitState] = None,
) -> dict:
    wait = wait or drafts.WaitState()
    return {
        "id": str(source.id),
        "url": source.url,
        "title": source.title,
        "site_url": source.site_url,
        "connection_ids": [str(c) for c in source.connection_ids or []],
        "mode": source.mode,
        "is_active": bool(source.is_active),
        "status": status_of(source),
        "paused_reason": source.paused_reason,
        "last_error": source.last_error,
        "failure_count": source.failure_count or 0,
        "last_polled_at": _iso(source.last_polled_at),
        "next_poll_at": _iso(source.next_poll_at),
        "created_at": _iso(source.created_at),
        "drafted_count": (counts or {}).get("drafted", 0),
        "waiting_count": (counts or {}).get("new", 0) + (counts or {}).get("drafting", 0),
        "wait_reason": wait.reason,
        "wait_until": _iso(wait.until),
    }


def entry_row(entry: FeedEntry, wait: Optional[drafts.WaitState] = None) -> dict:
    # Only a waiting item has a reason; one being written or done has none.
    wait = wait if wait is not None and entry.status == "new" else drafts.WaitState()
    return {
        "id": str(entry.id),
        "title": entry.title,
        "url": entry.url,
        "published_at": _iso(entry.published_at),
        "status": entry.status,
        "error": entry.error,
        "post_id": str(entry.post_id) if entry.post_id else None,
        "session_id": entry.session_id,
        "created_at": _iso(entry.created_at),
        "wait_reason": wait.reason,
        "wait_until": _iso(wait.until),
    }


def _owned(db: Session, user_id, source_id) -> FeedSource:
    try:
        sid = UUID(str(source_id))
    except ValueError:
        raise FeedError("not_found")
    source = db.query(FeedSource).filter(FeedSource.id == sid, FeedSource.user_id == user_id).first()
    if source is None:
        raise FeedError("not_found")
    return source


def _accounts(db: Session, user_id, connection_ids: Sequence[str]) -> list[str]:
    owned = drafts.owned_connection_ids(db, user_id, connection_ids)
    if not owned or len(owned) != len(set(connection_ids)) or len(owned) > MAX_ACCOUNTS:
        raise FeedError("invalid_argument", field="connection_ids")
    return [str(c) for c in owned]


def _mode(mode: str) -> str:
    if mode not in FEED_MODES:
        raise FeedError("invalid_argument", field="mode")
    return mode


AUTO_PUBLISH = "auto_publish"


def arms_publishing(changes: dict) -> bool:
    """A change that arms or changes what an auto-publish feed publishes: its
    mode, its accounts, or turning it on (which also lifts a pause)."""
    return (
        changes.get("mode") is not None
        or changes.get("connection_ids") is not None
        or bool(changes.get("is_active"))
    )


def _claim_grant(db: Session, user_id, grant_id) -> None:
    """Share-lock the grant before the feed row is written (a revoke's own order:
    the grant, then its feeds) and refuse when it was revoked or lost its publish
    scope since the call was verified: a feed is never made a stopped grant's,
    where nothing would turn it off. Its stop waits for this transaction
    otherwise, then turns the feed off (``mcp_authorization.hold_grant``)."""
    from app.services.publish.mcp_authorization import grant_stopped, hold_grant

    hold_grant(db, user_id=user_id, grant_id=grant_id)
    if grant_stopped(db, user_id=user_id, grant_id=grant_id):
        db.rollback()
        raise FeedError("app_disconnected")


def stop_grant_feeds(db: Session, user_id, grant_id) -> int:
    """Turn off every feed ``grant_id`` armed (its revoke or publish-scope
    removal): no new item is drafted or scheduled; its drafts and settings stay,
    and the rows it queued are cancelled with the grant's other deliveries. No
    commit.

    The feed stays the grant's: an item whose turn was already running when
    this landed meets the stopped grant at its schedule (``GrantRefused``) and
    is left a plain draft (``drafts.APP_DISCONNECTED``), never queued as the
    user's. Clearing the owner here made that item the user's own, auto
    scheduled. The user arming it in the web app makes it theirs.

    One ``UPDATE … WHERE mcp_grant_id = grant``: a feed the user took over
    meanwhile (their web save clears the grant) is re-checked at write time and
    kept."""
    return (
        db.query(FeedSource)
        .filter(FeedSource.user_id == user_id, FeedSource.mcp_grant_id == grant_id)
        .update({FeedSource.is_active: False}, synchronize_session=False)
    )


def enqueue_poll(feed_id: str) -> None:
    """A check in the worker, which then drafts what waits (``tasks/feeds.poll_feed``)."""
    from app.tasks.feeds import poll_feed

    poll_feed.delay(feed_id)


def enqueue_drafting(feed_id: str) -> None:
    from app.tasks.feeds import draft_feed

    draft_feed.delay(feed_id)


def after_update(row: dict, changes: dict) -> None:
    """Turning a feed on reads it now — items since it went off and the ones
    waiting — not at the next hourly poll."""
    if changes.get("is_active"):
        enqueue_poll(row["id"])


def after_check(row: dict, result: ingest.PollResult) -> None:
    """A check that read the feed starts drafting its new items, or ones waiting since a pause."""
    if result.status != "failed":
        enqueue_drafting(row["id"])


def preview(url: str) -> dict:
    """Fetch and parse ``url``: the feed's title and its newest items."""
    try:
        url = check_url(url)
        fetched = fetch_feed(url)
        parsed = parse_feed(fetched.body, base_url=url)
    except (FeedFetchError, FeedParseError) as exc:
        raise FeedError(exc.code, status=getattr(exc, "status", None))
    return {
        "url": url,
        "title": parsed.title,
        "site_url": parsed.site_url,
        "entry_count": len(parsed.entries),
        "entries": [
            {"title": e.title, "url": e.url, "published_at": _iso(e.published_at)}
            for e in parsed.entries[:PREVIEW_ENTRIES]
        ],
    }


def _counts(db: Session, source_ids) -> dict[UUID, dict[str, int]]:
    out: dict[UUID, dict[str, int]] = {}
    if not source_ids:
        return out
    rows = (
        db.query(FeedEntry.source_id, FeedEntry.status, func.count(FeedEntry.id))
        .filter(FeedEntry.source_id.in_(source_ids))
        .group_by(FeedEntry.source_id, FeedEntry.status)
        .all()
    )
    for source_id, status, count in rows:
        out.setdefault(source_id, {})[status] = int(count)
    return out


def _wait(db: Session, source: FeedSource, counts: Optional[dict[str, int]], user: Optional[User]) -> drafts.WaitState:
    """Why the source's ``new`` items wait; nothing to read when none does."""
    if not (counts or {}).get("new"):
        return drafts.WaitState()
    return drafts.wait_state(db, source, user)


def list_sources(db: Session, user_id) -> list[dict]:
    sources = (
        db.query(FeedSource).filter(FeedSource.user_id == user_id).order_by(FeedSource.created_at.desc()).all()
    )
    counts = _counts(db, [s.id for s in sources])
    user = db.get(User, user_id) if sources else None
    return [source_row(s, counts.get(s.id), _wait(db, s, counts.get(s.id), user)) for s in sources]


def get_source(db: Session, user_id, source_id) -> dict:
    source = _owned(db, user_id, source_id)
    counts = _counts(db, [source.id]).get(source.id)
    return source_row(source, counts, _wait(db, source, counts, db.get(User, user_id)))


def create_source(
    db: Session, user_id, *, url: str, connection_ids: Sequence[str], mode: str = "draft", grant_id=None,
) -> tuple[dict, ingest.PollResult]:
    """Add a feed and run its first poll, which seeds the items it shows now.
    ``grant_id``: the AI app or API key adding it (module docstring); an
    auto-publish feed becomes that grant's."""
    try:
        url = check_url(url)
    except FeedFetchError as exc:
        raise FeedError(exc.code)
    accounts = _accounts(db, user_id, connection_ids)
    mode = _mode(mode)
    existing = db.query(FeedSource.id).filter(FeedSource.user_id == user_id, FeedSource.url == url).first()
    if existing:
        raise FeedError("conflict", feed_id=str(existing[0]))
    held = db.query(func.count(FeedSource.id)).filter(FeedSource.user_id == user_id).scalar() or 0
    if held >= MAX_SOURCES:
        raise FeedError("limit", max=MAX_SOURCES)
    plan_features.require_up_to(db.get(User, user_id), "feeds", held + 1, used=held)
    # Read once before the row exists: a URL that is no feed is refused, not saved.
    db.commit()  # no transaction across the fetch
    try:
        fetched = fetch_feed(url)
        parsed = parse_feed(fetched.body, base_url=url)
    except (FeedFetchError, FeedParseError) as exc:
        raise FeedError(exc.code, status=getattr(exc, "status", None))
    # Counted again under the account's lock: the read above let go of the first count, and requests sent
    # together each passed it.
    db.query(User.id).filter(User.id == user_id).with_for_update().first()
    held = db.query(func.count(FeedSource.id)).filter(FeedSource.user_id == user_id).scalar() or 0
    if held >= MAX_SOURCES:
        raise FeedError("limit", max=MAX_SOURCES)
    plan_features.require_up_to(db.get(User, user_id), "feeds", held + 1, used=held)
    owner = grant_id if mode == AUTO_PUBLISH else None
    if owner is not None:
        _claim_grant(db, user_id, owner)
    now = datetime.now(timezone.utc)
    source = FeedSource(
        user_id=user_id, url=url, title=parsed.title, site_url=parsed.site_url,
        connection_ids=accounts, mode=mode, mcp_grant_id=owner,
        etag=(fetched.etag or "")[:300] or None, last_modified=(fetched.last_modified or "")[:100] or None,
        last_polled_at=now, last_success_at=now, next_poll_at=now + ingest.POLL_INTERVAL,
    )
    db.add(source)
    try:
        db.flush()
    except IntegrityError:  # the same URL added by a request racing this one
        db.rollback()
        existing = db.query(FeedSource.id).filter(FeedSource.user_id == user_id, FeedSource.url == url).first()
        raise FeedError("conflict", feed_id=str(existing[0]) if existing else None) from None
    seeded = ingest.store_entries(db, source.id, parsed, seed=True)
    db.commit()
    return get_source(db, user_id, source.id), ingest.PollResult(status="ok", seeded=seeded)


def update_source(db: Session, user_id, source_id, changes: dict, *, grant_id=None) -> dict:
    """Change accounts, mode, title or the switch. Turning a feed on clears a pause.

    A change that arms its publishing (:func:`arms_publishing`) makes an
    auto-publish feed ``grant_id``'s (None: the user's own, the web app); a feed
    left in draft or queue mode is the user's. Renaming or turning it off keeps
    whose it is."""
    source = _owned(db, user_id, source_id)
    if arms_publishing(changes):
        mode = _mode(changes["mode"]) if changes.get("mode") is not None else source.mode
        owner = grant_id if mode == AUTO_PUBLISH else None
        if owner is not None:
            _claim_grant(db, user_id, owner)
        source.mcp_grant_id = owner
    if "connection_ids" in changes and changes["connection_ids"] is not None:
        source.connection_ids = _accounts(db, user_id, changes["connection_ids"])
    if changes.get("mode") is not None:
        source.mode = _mode(changes["mode"])
    if "title" in changes and changes["title"] is not None:
        source.title = changes["title"].strip()[:300] or source.title
    if changes.get("is_active") is not None:
        turning_on = bool(changes["is_active"])
        source.is_active = turning_on
        if turning_on:
            source.paused_reason = None
            source.paused_at = None
            source.failure_count = 0
            source.next_poll_at = datetime.now(timezone.utc)
            user = db.get(User, user_id)
            if source.id in drafts.over_plan_ids(db, user):
                db.rollback()
                running = plan_features.cap(user, "feeds")
                plan_features.require_up_to(user, "feeds", running + 1, used=running)
    db.commit()
    return get_source(db, user_id, source.id)


def delete_source(db: Session, user_id, source_id) -> None:
    """Remove a feed and its items list; the drafts it made stay."""
    source = _owned(db, user_id, source_id)
    db.delete(source)
    db.commit()


def check_now(db: Session, user_id, source_id) -> tuple[dict, ingest.PollResult]:
    """Poll the feed now (an off or failing-paused feed too: the user asked).
    A credits pause the user's balance already covers is lifted here, so the
    answer says what the drafting it starts will do."""
    source = _owned(db, user_id, source_id)
    result = ingest.poll_source(db, source)
    if source.paused_reason == "credits":
        user = db.get(User, user_id)
        if user is not None:
            drafts.resume_after_credits(db, user)
    return get_source(db, user_id, source_id), result


def list_entries(db: Session, user_id, source_id, *, limit: int = ENTRIES_PAGE) -> list[dict]:
    source = _owned(db, user_id, source_id)
    rows = (
        db.query(FeedEntry)
        .filter(FeedEntry.source_id == source.id)
        .order_by(func.coalesce(FeedEntry.published_at, FeedEntry.created_at).desc(), FeedEntry.created_at.desc())
        .limit(max(1, min(limit, ENTRIES_PAGE)))
        .all()
    )
    waiting = any(e.status == "new" for e in rows)
    wait = drafts.wait_state(db, source, db.get(User, user_id)) if waiting else None
    return [entry_row(e, wait) for e in rows]
