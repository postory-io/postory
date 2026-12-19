"""The chat's live read of ONE post's comments.

A user who names a post ("answer the comments under this one", or its link
pasted) knows a comment is there. The channel's data is refreshed as a whole at
most once an hour (``refresh.CACHE_TTL``), and the refresh's walk trusts the
network's reply count, which lags (Bluesky's author feed read 0 for a comment
85 s old) — so the chat answered "no comments" for up to an hour, every retry.
Here the named post's thread is read live before the store is read: the same
conversation fetch a refresh's walk makes for that post
(``received_platform.fetch_conversation``: Bluesky ``getPostThread`` on the
public AppView, one call; Threads ``/{id}/conversation``, Instagram and Facebook
Page comments with the user's token, 100 a page, at most ``MAX_PAGES`` (5)
calls), on every network but X — X's per-post fetch is paid provider pages, so
an X post is read from the store. No credit, no run; the whole-channel refresh
keeps its 1-credit rule. ``calls`` says how many requests the read made.

The comments land through the walk's own classification
(``received_platform.classify``) and writers (``received_store.upsert_received``
and ``mark_answered``, ``run_id`` None: the connection lock, no run). The post
must be the user's own — one Postory holds as theirs
(``received_read.owned_tweet_ids``), or a Bluesky AT-URI under the account's own
DID (a post newer than the last refresh). No anchor is written: the next
refresh's ``credit_stored`` counts what landed here. A new comment pages the
user's ``reply.received`` webhook in the store's commit, as a refresh's does.

Codes only, never a provider's words: ``checked`` (the whole conversation read:
``new`` rows stored, ``found`` comments seen), ``partial`` (only part of it — the
page budget spent, or the network failed after the first page: what was read is
stored, ``stop`` says why; Threads reads oldest first, so the newest comments are
the ones missed — never proof that none is waiting), ``failed`` (``stop``: the
fetch's code), ``skipped`` (``reason``: not a network read live, another
network's link, not found, not the user's post).

:func:`owning_connections` answers, from the store alone and free, which of the
user's channels hold a post as theirs — the chat reads and refreshes only that
channel for a named post (review).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional
from uuid import UUID

import httpx

from .classify import RECEIVED_PLATFORMS

logger = logging.getLogger(__name__)

#: Networks whose one post's comments are read live: every comment network but X.
LIVE_PLATFORMS = frozenset(RECEIVED_PLATFORMS) - {"x"}
#: Stops that leave a read with no conversation although the call answered.
_NO_READ = ("reply_permission_missing", "token_expired")
_BSKY_POST = "/app.bsky.feed.post/"


def _skip(reason: str) -> dict:
    return {"status": "skipped", "reason": reason}


def _owned(db, connection, post_id: str) -> bool:
    from . import received_read

    if received_read.owned_tweet_ids(db, connection.id, [post_id]):
        return True
    did = str(connection.platform_user_id or "")
    return connection.platform == "bluesky" and bool(did) and post_id.startswith(f"at://{did}{_BSKY_POST}")


def _resolve(db, connection, post: str) -> tuple[Optional[str], Optional[str]]:
    """``(post id, None)`` when ``post`` is this connection's own post, else
    ``(None, skip reason)``. The store and the link alone: no network call."""
    from app.mcp import post_refs
    from app.mcp.errors import McpFailure

    named = post_refs.named_platform(post)
    if named and named != connection.platform:
        return None, "other_network"
    try:
        post_id = post_refs.resolve(db, connection, post, "post")
    except McpFailure as exc:
        return None, exc.code or "not_found"
    if not _owned(db, connection, post_id):
        return None, "not_your_post"
    return post_id, None


async def _fetch(db, connection, post_id: str):
    from .received_platform import fetch_conversation

    async with httpx.AsyncClient(timeout=20.0) as client:
        return await fetch_conversation(client, db, connection, post_id)


def _store(db, connection, post_id: str, conv) -> dict:
    from . import received_store
    from .received_platform import _anchor_node, _archived_mine, classify

    out = {"status": "checked" if conv.status == "complete" else "partial", "post_id": post_id,
           "new": 0, "found": 0, "calls": conv.calls}
    if out["status"] == "partial":
        out["stop"] = conv.stop
    if not conv.nodes:
        return out
    rendered = {n.id for n in conv.nodes} | {post_id}
    unknown = {n.parent_id for n in conv.nodes if n.parent_id and n.parent_id not in rendered}
    parts = classify(
        conv.nodes, _anchor_node(db, connection, post_id),
        archived_mine=_archived_mine(db, connection, unknown),
    )
    inserted = received_store.upsert_received(db, connection, None, parts.received)
    received_store.mark_answered(db, connection, None, parts.answers)
    return {**out, "new": len(inserted), "found": len(parts.received)}


def owning_connections(user_id: str, connection_ids: list[str], post: str) -> list[str]:
    """Which of ``connection_ids`` (the user's) hold ``post`` as the user's own.

    Free: the store and the link (:func:`_resolve`), never a network call — on
    X too, where Postory's archive or a reply under the post is the evidence.
    Before any paid refresh, so a named post refreshes only its own channel.
    """
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    if not (post or "").strip():
        return []
    try:
        ids = [UUID(str(c)) for c in connection_ids]
        owner = UUID(str(user_id))
    except (TypeError, ValueError):
        return []
    db = SessionLocal()
    try:
        rows = db.query(SocialConnection).filter(
            SocialConnection.id.in_(ids), SocialConnection.user_id == owner,
        ).all()
        return [str(c.id) for c in rows if _resolve(db, c, post.strip())[0] is not None]
    finally:
        db.close()


def read_post(user_id: str, connection_id: str, post: str) -> dict:
    """Read one post's comments live and store them (module docstring).

    Synchronous, for a worker thread (``asyncio.to_thread``): its own session,
    its own event loop for the one fetch.
    """
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    if not (post or "").strip():
        return _skip("no_post")
    db = SessionLocal()
    try:
        try:
            connection = db.query(SocialConnection).filter(
                SocialConnection.id == UUID(str(connection_id)),
                SocialConnection.user_id == UUID(str(user_id)),
            ).first()
        except (TypeError, ValueError):
            connection = None
        if connection is None or connection.platform not in LIVE_PLATFORMS:
            return _skip("not_live")
        post_id, reason = _resolve(db, connection, post.strip())
        if post_id is None:
            return _skip(reason or "not_found")
        conv = asyncio.run(_fetch(db, connection, post_id))
        if conv.status == "failed" or conv.stop in _NO_READ:
            logger.info("[received_live] %s %s not read: %s", connection.platform, post_id, conv.stop)
            return {"status": "failed", "post_id": post_id, "stop": conv.stop, "calls": conv.calls}
        return _store(db, connection, post_id, conv)
    except Exception:
        # The store still answers: a failed live read is a fact, never a broken turn.
        logger.exception("[received_live] live read failed", extra={"failure_kind": "received_live"})
        db.rollback()
        return {"status": "failed", "stop": "error"}
    finally:
        db.close()


__all__ = ["LIVE_PLATFORMS", "owning_connections", "read_post"]
