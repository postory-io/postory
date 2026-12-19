"""What the RSS feed operations DO: the web's
Settings → Feeds through its own service, ``services/feeds/sources.py`` — no
second engine. ``tools_feeds.py`` is the MCP surface; ``/api/v1/feeds``
(``api/routes/v1/feeds.py``) runs the same tools' bodies.

* Reads (``postory:read``): ``list_feeds``, ``get_feed`` (the feed and its newest
  items with what became of each — never an item's summary), ``preview_feed``
  (fetches the URL, saves nothing).
* Writes (``postory:drafts``, the writer gates): ``create_feed``, ``update_feed``,
  ``check_feed``, ``delete_feed`` (the feed and its items list; its drafts stay,
  so no delete).
* Publishing: whatever arms or runs automatic publishing also needs
  ``postory:publish`` and the publish switch (:func:`_publisher`): adding a feed
  in ``auto_publish`` mode, a change that leaves it ``auto_publish`` and sends
  its mode, accounts or ``is_active: true`` (``sources.arms_publishing``), and
  checking an ``auto_publish`` feed. Such a feed becomes the caller's grant's
  (``sources`` module docstring): the grant's revoke turns it off.
* Bounds: the web's per-hour limits, per user (``ratelimit.take_hourly``):
  p, add 20, check 30 — each fetches an arbitrary URL (SSRF safety is
  the service's ``url_safety``).

The same side effects as the web routes: turning a feed on enqueues its poll,
a check enqueues drafting (``sources.after_update`` / ``after_check``). No
confirmation: nothing here publishes at once.
"""

from __future__ import annotations

from app.mcp import ratelimit
from app.mcp.errors import Denied, McpFailure
from app.mcp.gates import publisher_for, require_writer
from app.plans import turn_total
from app.edition_text import sold

#: The web's per-user hourly limits (``api/routes/feeds.py``).
PREVIEW_PER_HOUR = 30
CREATE_PER_HOUR = 20
CHECK_PER_HOUR = 30
#: The newest items ``get_feed`` shows.
ITEMS_SHOWN = 20

#: Every refusal code the operations raise beyond the shared ones.
FEED_UNREADABLE = "feed_unreadable"
FEED_EXISTS = "feed_exists"
FEED_LIMIT = "feed_limit"

#: What an item's ``get_feed`` row carries (``sources.entry_row`` less the session).
_ITEM_KEYS = ("id", "title", "url", "published_at", "status", "error", "post_id", "wait_reason", "wait_until")


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _service():
    from app.services.feeds import sources

    return sources


def _refusal(exc) -> McpFailure:
    """A ``sources.FeedError`` in the operations' words (its ``code``, never text)."""
    svc = _service()
    code, fields = exc.code, {k: v for k, v in exc.fields.items() if v is not None}
    if code == "not_found":
        return McpFailure(
            "No feed with this id in this Postory account.",
            code="not_found", field="feed_id",
        )
    if code == "conflict":
        return McpFailure(
            "The user already follows this feed; feed_id names it.", code=FEED_EXISTS, **fields,
        )
    if code == "limit":
        return McpFailure(
            f"The user follows {svc.MAX_SOURCES} feeds, the most allowed. Remove one to add another.",
            code=FEED_LIMIT, max=svc.MAX_SOURCES,
        )
    if code == "invalid_argument" and fields.get("field") == "connection_ids":
        return McpFailure(
            f"connection_ids must be 1 to {svc.MAX_ACCOUNTS} of the user's connected accounts.",
            code="invalid_argument", field="connection_ids", max=svc.MAX_ACCOUNTS,
        )
    if code == "invalid_argument":
        return McpFailure("A value is not valid.", code="invalid_argument", **fields)
    if code == "app_disconnected":
        return Denied(
            "This app or API key was disconnected or lost its publish permission while the call ran; nothing "
            "was set.",
            code="app_disconnected",
        )
    # A fetch or parse code (`fetch.FETCH_ERROR_CODES`, `not_a_feed`): our own
    # call did not time out, the feed's site did (`reason` timeout).
    status = fields.get("status")
    return McpFailure(
        f"Postory could not read that URL as an RSS or Atom feed ({code}"
        + (f", HTTP {status}" if status else "") + "). Nothing was saved.",
        code=FEED_UNREADABLE, reason=code, **({"http_status": status} if status else {}),
    )


def _run(work):
    """``work(db)`` in a session of its own; a ``FeedError`` as an MCP refusal."""
    svc = _service()
    db = _session()
    try:
        return work(db)
    except svc.FeedError as exc:
        db.rollback()
        raise _refusal(exc) from None
    finally:
        db.close()


def _publisher(db, caller):
    """The publish scope and switch, then the writer gates (``drafts_batch_ops.run``'s order). Postory's own
    chat (``caller.in_app``) takes the user's own gate: the AI-app publish switch governs apps."""
    from app.mcp.registry import SCOPE_PUBLISH, require_scope

    require_scope(caller, SCOPE_PUBLISH)
    return publisher_for(db, caller)


def _poll(result) -> dict:
    return {"status": result.status, "new_items": result.new_entries, "seeded": result.seeded, "error": result.error}


def _caps(db, user_id) -> dict:
    from app.models.user import User
    from app.services.plan_limits import plan_features

    svc = _service()
    return {"max_feeds": plan_features.cap(db.get(User, user_id), "feeds"), "max_accounts": svc.MAX_ACCOUNTS}


# --------------------------------------------------------------------------- #
# reads
# --------------------------------------------------------------------------- #
def list_feeds(caller) -> dict:
    svc = _service()
    return _run(lambda db: {"feeds": svc.list_sources(db, caller.user_id), **_caps(db, caller.user_id)})


def get_feed(caller, feed_id: str) -> dict:
    svc = _service()

    def work(db):
        feed = svc.get_source(db, caller.user_id, feed_id)
        items = svc.list_entries(db, caller.user_id, feed_id, limit=ITEMS_SHOWN)
        return {"feed": feed, "items": [{k: row.get(k) for k in _ITEM_KEYS} for row in items]}

    return _run(work)


def preview_feed(caller, url: str) -> dict:
    svc = _service()
    ratelimit.take_hourly(caller.user_id, "preview_feed", PREVIEW_PER_HOUR, "feed previews")
    try:
        return {"preview": svc.preview(url)}
    except svc.FeedError as exc:
        raise _refusal(exc) from None


# --------------------------------------------------------------------------- #
# writes
# --------------------------------------------------------------------------- #
def create_feed(caller, url: str, connection_ids: list[str], mode: str) -> dict:
    from app.services.feeds.studio import ITEM_PARTS

    svc = _service()

    def work(db):
        user = _publisher(db, caller) if mode == svc.AUTO_PUBLISH else require_writer(db, caller)
        ratelimit.take_hourly(user.id, "create_feed", CREATE_PER_HOUR, "new feeds")
        row, result = svc.create_source(
            db, user.id, url=url, connection_ids=connection_ids, mode=mode, grant_id=caller.grant_id,
        )
        return {
            "feed": row, "poll": _poll(result),
            "message": f"Feed added. Its {result.seeded} current items are marked seen; each newer one becomes a "
            f"draft{sold(f', {turn_total(ITEM_PARTS):g} credits each (a post and its link read)')}.",
        }

    return _run(work)


def update_feed(caller, feed_id: str, changes: dict) -> dict:
    svc = _service()
    changes = {k: v for k, v in changes.items() if v is not None}
    if not changes:
        raise McpFailure(
            "Send at least one of connection_ids, mode, title or is_active.", code="invalid_argument",
        )

    def work(db):
        user = require_writer(db, caller)
        current = svc.get_source(db, user.id, feed_id)
        mode = changes.get("mode") or current["mode"]
        if mode == svc.AUTO_PUBLISH and svc.arms_publishing(changes):
            user = _publisher(db, caller)
        row = svc.update_source(db, user.id, feed_id, changes, grant_id=caller.grant_id)
        svc.after_update(row, changes)
        return {"feed": row}

    return _run(work)


def check_feed(caller, feed_id: str) -> dict:
    svc = _service()

    def work(db):
        user = require_writer(db, caller)
        current = svc.get_source(db, user.id, feed_id)
        if current["mode"] == svc.AUTO_PUBLISH:
            user = _publisher(db, caller)
        ratelimit.take_hourly(user.id, "check_feed", CHECK_PER_HOUR, "feed checks")
        row, result = svc.check_now(db, user.id, feed_id)
        svc.after_check(row, result)
        return {"feed": row, "poll": _poll(result)}

    return _run(work)


def delete_feed(caller, feed_id: str) -> dict:
    svc = _service()

    def work(db):
        user = require_writer(db, caller)
        svc.delete_source(db, user.id, feed_id)
        return {"deleted": True, "feed_id": str(feed_id), "message": "Feed removed; the drafts it made stay."}

    return _run(work)
