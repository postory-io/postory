"""Meta's media links expire; this keeps the archive's ones alive.

Meta signs every Threads, Instagram and Facebook media link (cdninstagram,
fbcdn) with an ``oe=<hex unix time>`` expiry, about five days out. X's and
Bluesky's links are permanent and never carry one, so everything here keys on
that parameter and leaves them alone.

Three parts:

* **write** — :func:`rewrite_stored_media`: every provider batch on such a
  connection (import, update, metrics refresh) rewrites the stored rows' media
  from the fresh API answer. The archive upsert never rewrites an authoritative
  row (``ingest_upsert``), so without this a row kept its first, dying link.
* **read** — :func:`live_urls`: the shared serialisers drop an expired link
  instead of handing a dead image to the Posts tab, the MCP lists and widgets.
  A link that is expired or close to it also asks for a refresh
  (:func:`request_refresh`, debounced), so the next read has fresh links.
* **refresh** — :func:`refresh_media`: one ``GET /{media-id}`` per stale row
  (Meta's APIs are free to Postory), the new links written back. Run by the
  ``refresh_threads_media_task`` worker and inline by ``get_post_media``.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import bindparam, func, update
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

#: A link expiring within this is refreshed on read, before it dies.
REFRESH_MARGIN = timedelta(hours=24)
#: Rows one refresh call fetches; the next read asks again for the rest.
REFRESH_LIMIT = 200
#: One queued refresh per connection per window (Redis ``SET NX``).
REFRESH_DEBOUNCE_SECONDS = 600
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
_TERMINAL_OAUTH = (102, 190)
#: Connection ids this process queued a refresh for, with when — spares Redis a
#: round-trip per serialised row on a page full of expired links.
_asked: dict[str, float] = {}


def has_expiring_media(connection) -> bool:
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(getattr(connection, "platform", None))
    return bool(provider and provider.archive_media_expires)


def expires_at(url) -> Optional[datetime]:
    """When a signed Meta CDN link dies, or None for a link that does not."""
    if not isinstance(url, str):
        return None
    try:
        if "#postory-tiktok-expiry=" in url:
            raw = urlsplit(url).fragment.removeprefix("postory-tiktok-expiry=")
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
        if "oe=" not in url:
            return None
        raw = parse_qs(urlsplit(url).query).get("oe", [None])[0]
        return datetime.fromtimestamp(int(raw, 16), tz=timezone.utc) if raw else None
    except (ValueError, OverflowError, OSError):
        return None


def is_expired(url, *, now: Optional[datetime] = None, margin: timedelta = timedelta(0)) -> bool:
    stamp = expires_at(url)
    if stamp is None:
        return False
    if "#postory-tiktok-expiry=" in url:
        margin = min(margin, timedelta(minutes=20))
    return stamp <= (now or datetime.now(timezone.utc)) + margin


def live_urls(urls, connection_id=None) -> list:
    """``urls`` without the expired ones; asks for a refresh when one is stale."""
    out = list(urls or [])
    if not any(expires_at(u) for u in out):
        return out
    if connection_id is not None and any(is_expired(u, margin=REFRESH_MARGIN) for u in out):
        request_refresh(connection_id)
    return [u for u in out if not is_expired(u)]


def request_refresh(connection_id) -> None:
    """Queue ``refresh_threads_media_task`` once per window. Never raises."""
    key = str(connection_id)
    now = time.monotonic()
    if now - _asked.get(key, -REFRESH_DEBOUNCE_SECONDS) < REFRESH_DEBOUNCE_SECONDS:
        return
    _asked[key] = now
    try:
        from app.services.task_redis import get_redis

        if not get_redis().set(
            f"threads_media_refresh:{key}", "1", nx=True, ex=REFRESH_DEBOUNCE_SECONDS
        ):
            return
        from app.tasks.x_import import refresh_threads_media_task

        refresh_threads_media_task.delay(key)
    except Exception:
        logger.warning("threads_media: could not queue a refresh for %s", key, exc_info=True)


def rewrite_stored_media(db: Session, connection, model, batch: list[dict]) -> None:
    """Write a Threads batch's fresh media links over the stored rows'.

    Only the two link columns: the rest of an authoritative row stays the
    upsert's business. Rows not stored yet match nothing.
    """
    if not has_expiring_media(connection):
        return
    params = [
        {
            "_pid": row["platform_post_id"],
            "_media": row.get("media_urls") or None,
            "_video": row.get("video_urls") or None,
        }
        for row in batch
        if "media_urls" in row
    ]
    if not params:
        return
    table = model.__table__
    stmt = (
        update(table)
        .where(
            table.c.social_connection_id == connection.id,
            table.c.platform_post_id == bindparam("_pid"),
        )
        .values(
            media_urls=bindparam("_media", type_=table.c.media_urls.type),
            video_urls=bindparam("_video", type_=table.c.video_urls.type),
        )
    )
    db.execute(stmt, params)
    db.commit()


def _stale(row) -> bool:
    urls = list(row.media_urls or []) + list(getattr(row, "video_urls", None) or [])
    return any(is_expired(u, margin=REFRESH_MARGIN) for u in urls)


def stale_rows(db: Session, connection, *, limit: int = REFRESH_LIMIT) -> list:
    """This connection's archive rows whose links are expired or about to be."""
    from app.models.x_import import XImportedPost, XImportedReply
    from app.models.x_received_reply import XReceivedReply

    out: list = []
    for model in (XImportedPost, XImportedReply, XReceivedReply):
        rows = (
            db.query(model)
            .filter(
                model.social_connection_id == connection.id,
                func.jsonb_typeof(model.media_urls) == "array",
            )
            .all()
        )
        out.extend(row for row in rows if _stale(row))
        if len(out) >= limit:
            break
    return out[:limit]


def _reader(connection) -> Optional[tuple]:
    """``(API base, media fields, parser)`` of a network whose links are re-read post by post."""
    platform = getattr(connection, "platform", None)
    if platform == "threads":
        from app.services.connectors.errors import THREADS_API_BASE

        from .pages_threads import _MEDIA, _media

        return THREADS_API_BASE, _MEDIA, _media
    if platform == "instagram":
        from app.services.connectors.instagram_graph import graph_base

        from .pages_instagram import MEDIA_FIELDS, _media

        return graph_base(connection), MEDIA_FIELDS, _media
    if platform == "facebook":
        from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

        from .pages_facebook import MEDIA_FIELDS, _media

        return FACEBOOK_GRAPH, MEDIA_FIELDS, _media
    return None


def _fetch(client: httpx.Client, base: str, fields: str, token: str, media_id: str) -> Optional[dict]:
    response = client.get(f"{base}/{media_id}", params={"fields": fields, "access_token": token})
    if response.status_code == 200:
        body = response.json()
        return body if isinstance(body, dict) else None
    from app.services.connectors.errors import _threads_oauth_error_code

    if _threads_oauth_error_code(response) in _TERMINAL_OAUTH:
        raise PermissionError("token refused")
    return None


def refresh_media(db: Session, connection, rows: Optional[Iterable] = None) -> int:
    """Re-read stale rows' media from their network and store it. Returns rows fixed.

    ``rows`` defaults to :func:`stale_rows`. Best-effort: a failed fetch leaves
    its row as it was (the readers already hide the dead link); a refused
    token stops the pass.
    """
    if getattr(connection, "platform", None) == "tiktok":
        from .pages_tiktok import refresh_covers
        from app.services.token_refresh_tiktok import ensure_tiktok_token_fresh_sync

        if not ensure_tiktok_token_fresh_sync(connection, db):
            return 0
        return refresh_covers(db, connection, rows if rows is not None else stale_rows(db, connection))
    reader = _reader(connection)
    if reader is None or not connection.access_token:
        return 0
    base, fields, parse = reader
    targets = list(rows) if rows is not None else stale_rows(db, connection)
    fixed = 0
    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            for row in targets:
                try:
                    raw = _fetch(client, base, fields, connection.access_token, row.platform_post_id)
                except httpx.HTTPError:
                    continue
                if raw is None:
                    continue
                _, images, videos = parse(raw)
                if not images and not videos:
                    continue
                row.media_urls = images or None
                if hasattr(row, "video_urls"):
                    row.video_urls = videos or None
                fixed += 1
    except PermissionError:
        logger.info("threads_media: token refused for connection %s", connection.id)
    if fixed:
        db.commit()
    return fixed


__all__ = [
    "expires_at",
    "is_expired",
    "live_urls",
    "refresh_media",
    "request_refresh",
    "rewrite_stored_media",
    "stale_rows",
]
