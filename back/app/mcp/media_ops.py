"""What the media tools actually DO — the DB half of ``mcp/tools_media.py``.

Same seam as ``drafts_ops.py``: ``tools_media.py`` is the SURFACE (schema,
docstrings, parameter parsing) and everything here is the OPERATION, running on
a worker thread against its own ``SessionLocal``. Nothing here is registered as
a tool and nothing here reads a parameter off the wire.

**Two checks, not one.** Every media mutation states both:

* ``require_editable`` — the STATUS rule. Only a ``draft`` may be touched over
  MCP. The web's own media routes accept ``scheduled`` and ``archived`` posts
  too, and a drafts-scope client must not be able to change what a queued web
  schedule is about to deliver.
* ``refuse_if_mid_publish`` — the IN-FLIGHT rule, which the status rule cannot
  replace: a post with a ``pending`` direct publish is **still a draft**, and
  that is precisely the window in which the Celery publisher is about to read
  its media set. A queued *schedule* is already covered by the status rule (the
  post is ``scheduled``), and a ``publishing`` schedule row is refused here too.

Both are stated at each call site rather than folded into a helper, because the
day one of them is dropped the tool still works — it just does more than it
should, silently. ``attach`` states them TWICE: once unlocked to refuse before
any egress, once under the row locks after the download, which is the pair that
decides (``services/posts/media_from_url.py``'s module docstring).
"""

from __future__ import annotations

from app.mcp.drafts_ops import draft_body, require_editable
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer


def _media_body(row, part: int) -> dict:
    """What the agent is told about the attachment it just created."""
    return {
        "id": str(row.id),
        "part": part,
        "type": row.media_type,
        "mime_type": row.mime_type,
        "size_bytes": int(row.file_size or 0),
        "file_name": row.file_name,
        "url": row.public_url,
        "alt_text": row.alt_text,
    }


def attach(caller, params: dict) -> dict:
    """Fetch (or copy) one image or video onto a part of a draft — the URL tool.

    Returns the lean draft plus the new attachment, so the agent can see which
    part it landed on without a second call. ``content_sha`` rides along for the
    audit row and is popped off by the surface before the agent sees it — the
    trail records a hash of the bytes, never the bytes and never the URL.
    """
    from app.mcp.media_fetch import refuse_non_web_url

    # A chat-pasted image has no URL; a model that invents one (``sandbox:``,
    # ``file://``, a path) is told so before any DB work or egress.
    refuse_non_web_url(params["url"])
    return attach_one(
        caller,
        post_id=params["post_id"],
        part=params["part"],
        file_name=params["file_name"],
        url=params["url"],
        alt_text=params.get("alt_text"),
    )


def attach_one(
    caller, *, post_id, part: int, file_name, url: str, fetch=None, alt_text: str | None = None,
) -> dict:
    """The one attach every MCP media path runs: the URL tool, a chat file
    (``media_chat_ops``) and the upload card (``upload_card_ops``).

    ``fetch`` is the downloader ``media_from_url`` calls as
    ``fetch(url, video_max_bytes=..., admit=...)``; None means the guarded
    public-URL fetch (``media_fetch.fetch_media``, read at call time so a test
    patching it is seen). The upload card hands in one that yields the bytes it
    received; nothing else about the path changes.

    **Both checks run twice.** The pair below is the cheap pre-check, on an
    UNLOCKED read: it refuses a non-draft or a mid-publish post before any
    egress is spent. The ones that decide are the identical pair inside
    ``_relock``, which runs under ``for_update=True`` after the download —
    holding those locks across a remote fetch is what ``media_from_url``'s
    module docstring is about.
    """
    from app.database import SessionLocal
    from app.services import posts as posts_service
    from app.services.posts.media_from_url import attach_media_from_url

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        post, connection = posts_service.get_post(db, user, post_id)
        require_editable(post)
        posts_service.refuse_if_mid_publish(db, [post.id], user.id)

        def _relock():
            """The locked re-read, run by the service once the bytes are in."""
            locked, _conn = posts_service.get_post(db, user, post_id, for_update=True)
            require_editable(locked)
            posts_service.refuse_if_mid_publish(db, [locked.id], user.id)
            return locked

        # The downloader, wrapped so the operation can see what came back.
        captured: dict = {}

        def _fetch(target: str, **kwargs):
            from app.mcp import media_fetch

            fetched = (fetch or media_fetch.fetch_media)(target, **kwargs)
            captured["sha"] = fetched.sha256
            return fetched

        row, duplicate = attach_media_from_url(
            db,
            user,
            post,
            url=url,
            part=part,
            file_name=file_name,
            fetch=_fetch,
            relock=_relock,
        )
        _finish_attach(db, row, alt_text)
        body = draft_body(db, post, connection, lean=True)
        body["media"] = _media_body(row, part)
        if duplicate:
            # The same bytes were already on this part: that row, not a copy.
            body["media"]["duplicate"] = True
        # Absent on the copy path: nothing was downloaded, so there are no
        # bytes of ours to hash.
        body["content_sha"] = captured.get("sha")
        return body
    finally:
        db.close()


def _finish_attach(db, row, alt_text: str | None) -> None:
    """The attachment is final: its alt (when given), then a copy into the
    user's library (``services/media_library``; never fails the attach)."""
    from app.services import media_library

    if alt_text is not None:
        media_library.set_alt_text(db, row, alt_text)
        db.commit()
    media_library.register_media(db, row, source="api")
    db.refresh(row)


def set_alt(caller, params: dict) -> dict:
    """Set or clear one attachment's alt text on a draft."""
    from app.database import SessionLocal
    from app.models.post_media import PostMedia
    from app.services import media_library
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        media = (
            db.query(PostMedia)
            .filter(PostMedia.id == params["media_id"], PostMedia.user_id == user.id)
            .first()
        )
        if media is None or media.post_id != params["post_id"] or media.status != "uploaded":
            raise McpFailure("That attachment is not on this draft.", code="not_found")
        post, connection = posts_service.get_post(db, user, params["post_id"], for_update=True)
        require_editable(post)
        posts_service.refuse_if_mid_publish(db, [post.id], user.id)
        db.refresh(media)
        media_library.set_alt_text(db, media, params["alt_text"])
        db.commit()
        db.refresh(media)
        body = draft_body(db, post, connection, lean=True)
        body["media"] = {"id": str(media.id), "alt_text": media.alt_text}
        return body
    finally:
        db.close()


def remove(caller, params: dict) -> dict:
    """Delete one attachment from a draft, object and row."""
    from app.database import SessionLocal
    from app.models.post_media import PostMedia
    from app.services import media as media_service
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        media_id = params["media_id"]
        # Resolved by id and OWNER first, then required to be on the post the
        # caller named: ``delete_media`` checks ownership only, so without this
        # a mismatched pair would delete an attachment from a different post —
        # one whose status and in-flight state were never checked.
        media = (
            db.query(PostMedia)
            .filter(PostMedia.id == media_id, PostMedia.user_id == user.id)
            .first()
        )
        if media is None or media.post_id != params["post_id"]:
            raise McpFailure(
                "That attachment is not on this draft.", code="not_found"
            )

        post, connection = posts_service.get_post(db, user, params["post_id"], for_update=True)
        require_editable(post)
        posts_service.refuse_if_mid_publish(db, [post.id], user.id)

        media_service.delete_media(db, user.id, media_id)
        body = draft_body(db, post, connection, lean=True)
        body["removed"] = {"id": str(media_id)}
        return body
    finally:
        db.close()
