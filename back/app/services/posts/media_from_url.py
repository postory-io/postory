"""Attach an image or a video to a draft part from a public URL.

The web uploads media in two round-trips — presign, then PUT from the browser,
then confirm. An agent has no browser, so this path does the PUT itself. What it
must NOT do is invent a second way to create a ``PostMedia`` row: every
ownership, status, MIME, count and quota rule lives in ``media.request_upload``,
and a parallel insert here would be a second set of rules to keep in sync. The
web does no server-side video processing either, so a video is exactly like an
image here: one ``post_media`` row, ``status="uploaded"``, one R2 object.

So the flow is the web's flow with the browser's step done server-side, and it
is **one row and one object per request**:

1. resolve ``part`` to a ``segment_id`` and read what that part already holds —
   on an UNLOCKED read (see below);
2. refuse BEFORE the fetch when the draft's platform would accept nothing more
   on that part (on X a video, a GIF or its full count of images already there) — no egress
   spent;
3. fetch (``mcp/media_fetch.py``): the first bytes are sniffed, the platform's
   rule is re-run with the sniffed type (``admit`` — on X a video cannot join
   images, a GIF cannot join anything) and only then is the body read — an
   image into memory, a video to a temp file under ``min(plan video cap, the
   platform's video cap)``;
4. re-take the draft's locks (the caller's ``relock``) and re-read the part
   under them: the fetch ran unlocked, so the part may have filled up and the
   segment the attachment was going to may be gone;
5. ``media.request_upload`` once, with the sniffed MIME and the real byte size,
   so its caps and ``media_quota.check_upload_quota`` all judge true values —
   throw the presigned URL away, and COMMIT;
6. put the object to **that row's** ``r2_key`` — ``upload_bytes`` for an image,
   a streamed multipart ``upload_fileobj`` for a video;
7. ``media.confirm_upload`` on the same ``media_id``.

Between 4 and 5, the same bytes already on that part (``media_dedupe``, by the
sha256 of what was fetched) return the existing row as a duplicate instead of
storing a second copy; Redis down only skips that check.

Steps 5-7 are ``media_claim.py``: on any failure after the row commit the
object is deleted and the pending row removed, and a storage outage is
``storage_unavailable`` (retryable, nothing attached) on every path.

**Nothing is locked across the network.** The whole attach used to run inside
the caller's ``get_post(for_update=True)``: the post, its segments and its media
were held FOR UPDATE for the length of the remote download (up to
``media_fetch.TOTAL_DEADLINE_S``, 18 s), and then — because ``claim_row``
flushes ``segment_id`` without committing — the session sat idle-in-transaction
holding that row's UPDATE lock for the length of the R2 PUT as well. The lock
was introduced for a compare-and-mutate, not for the fetch. So the
rules now run twice: once unlocked before the download, to refuse cheaply, and
once under the lock after it, on values re-read under that lock — which is the
check that decides. ``claim_row`` commits before the PUT for the same reason.
The COPY path takes the lock straight away and keeps it: it makes no outbound
request, so there is nothing to wait for.

**The copy shortcut.** A URL that is already one of this user's own R2 objects
— image or video — is server-side copied instead of downloaded: no egress, no
fetch, and it is how an agent reuses one file across drafts. It is still a real
``request_upload``, so it still counts against the quota and the per-post cap.

Callers, not this module, decide whether the post may be touched at all — the
draft-only status rule and the in-flight-delivery refusal are the MCP surface's
(``mcp/media_ops.py``), because the web's own media routes allow a wider set of
statuses.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Callable, NamedTuple, Optional
from urllib.parse import unquote, urlparse
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.mcp.errors import McpFailure
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.media_asset import MediaAsset
from app.models.user import User
from app.services import plan_limits, r2_storage
from app.services.media_quota import check_upload_quota
from app.services.posts import media_dedupe
from app.services.posts.media_claim import (
    DeadlineReader,
    claim_row,
    compensate,
    store_and_confirm,
)
from app.services.posts.media_url_rules import (
    _Candidate,
    _check_x_rule,
    _refuse_if_part_full,
    rule_targets,
)
from app.services.posts.media_video_caps import _audio_limit, _too_large_for, _video_caps, _video_limit
from app.services.publish_media_preflight import (
    media_by_part,
    uploaded_post_media,
)

logger = logging.getLogger(__name__)

#: Stored ``post_media.file_name`` ceiling. The column is String(255); the tool
#: caps the parameter at 120 and this is the same number, so a name that came
#: from a URL path cannot be longer than one the agent chose.
FILE_NAME_CAP = 120

#: Wall clock for a video's download AND its R2 upload, from the start of the
#: attach. The fetch spends at most ``media_fetch.TOTAL_DEADLINE_S`` of it; the
#: upload gets the rest and refuses past it (``media_claim.DeadlineReader``),
#: leaving ~4 s of the MEDIA tool's 30 s for the confirm and the reply, so an
#: agent gets a refusal it can act on, not a ``timeout`` while the worker
#: thread goes on to attach the video anyway.
VIDEO_BUDGET_S = 26.0

#: Everything else is stripped out of a file name. A name reaches the UI and the
#: R2 key's extension is derived from it, so path separators, quotes and control
#: characters have no business in it.
_NAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class Attached(NamedTuple):
    """What an attach produced: the row, and whether it was already there."""

    row: PostMedia
    duplicate: bool


def _extension_of(file_name: str) -> str:
    """The extension of an existing stored name, for the copy path."""
    stem, _, ext = (file_name or "").rpartition(".")
    return (ext or "bin").lower() if stem else "bin"


def _segments(post: Post) -> list:
    return sorted(getattr(post, "segments", None) or [], key=lambda s: s.position)


def _resolve_part(post: Post, part: int) -> Optional[UUID]:
    """``part`` (1-based) to a ``segment_id``. Part 1 is the parent post."""
    segments = _segments(post)
    if not isinstance(part, int) or isinstance(part, bool) or part < 1:
        raise McpFailure(
            "part is the 1-based thread part to attach to; part 1 is the first "
            "post.",
            code="part_out_of_range",
        )
    if part == 1:
        return None
    if part - 1 > len(segments):
        raise McpFailure(
            f"This draft has {len(segments) + 1} part(s), so there is no part "
            f"{part}.",
            code="part_out_of_range",
            hint="update_draft adds parts; attach media after they exist.",
            hint_id="add_parts_first",
        )
    return segments[part - 2].id


def _existing_part_media(db: Session, post: Post, part: int) -> list[PostMedia]:
    """What that part already holds, in the order the publisher sends it."""
    groups = media_by_part(post, uploaded_post_media(db, post))
    return groups[part - 1] if part - 1 < len(groups) else []


def _safe_file_name(
    raw: Optional[str], url: str, ext: str, fallback: str = "image"
) -> str:
    """A bounded file name ending in the SNIFFED extension.

    The extension is re-derived from the bytes because ``media.request_upload``
    builds the R2 key from the file name — a ``.jpg`` URL serving PNG bytes must
    be stored as ``.png``, or the object's key lies about what is in it.
    """
    base = raw
    if not base:
        path = urlparse(url).path or ""
        base = unquote(path.rsplit("/", 1)[-1])
    stem = _NAME_SAFE.sub("-", base or "").strip("-.")
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    stem = stem[: FILE_NAME_CAP - len(ext) - 1] or fallback
    return f"{stem}.{ext}"


def _own_r2_source(db: Session, user: User, url: str) -> Optional[PostMedia | MediaAsset]:
    """The caller's own ``PostMedia`` row this URL points at, if any.

    Matched on ``r2_key`` under ``settings.r2_public_url`` and scoped to the
    user, so a URL naming somebody else's object is not a copy source — it falls
    through and gets fetched over the public internet like any other URL, where
    the bucket's own public-read policy decides.
    """
    base = (settings.r2_public_url or "").rstrip("/")
    if not base or not url.startswith(base + "/"):
        return None
    # ``r2_public_url`` may itself carry a path prefix, so the key is what
    # follows the configured base — not ``urlparse().path``, which would keep
    # that prefix and match nothing.
    key = unquote(url[len(base) + 1:].split("?", 1)[0].split("#", 1)[0])
    if not key:
        return None
    asset = db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.r2_key == key,
                                         MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded").first()
    if asset:
        return asset
    return (
        db.query(PostMedia)
        .filter(
            PostMedia.r2_key == key,
            PostMedia.user_id == user.id,
            PostMedia.status == "uploaded",
        )
        .first()
    )


def attach_media_from_url(
    db: Session,
    user: User,
    post: Post,
    *,
    url: str,
    part: int = 1,
    file_name: Optional[str] = None,
    fetch: Optional[Callable[..., object]] = None,
    relock: Optional[Callable[[], Post]] = None,
    source: str = "api",
) -> "Attached":
    """Attach the image or video at ``url`` to ``part`` of ``post``. Commits.

    ``source``: the library origin of the stored file (``media_library.Source``):
    "api" for MCP and /api/v1, "chat" for the Home chat.

    Returns :class:`Attached` — the row, and ``duplicate`` when these exact
    bytes were already on this part and that row is returned instead of a new
    one (``media_dedupe``; download path only, the copy path has no hash).

    ``fetch`` is the downloader, injected so the operation layer can see what
    came back (the audit row carries the bytes' sha256) and so a test can run
    the whole path without egress. It is called as
    ``fetch(url, video_max_bytes=..., admit=...)`` and defaults to
    ``mcp.media_fetch.fetch_media``, read at call time.

    ``relock`` is how this module takes the draft's row locks WITHOUT holding
    them across the download (module docstring): the caller hands in a callable
    that re-runs its own status rules under ``get_post(for_update=True)`` and
    returns the post. Without one the whole attach runs in whatever transaction
    the caller opened, which is the pre-2026-09 behaviour and is what the web
    would get if it ever called this.

    The status and in-flight rules are the CALLER's — see the module docstring.
    """
    started = time.monotonic()
    # One platform, or each account of a draft with several.
    platform = rule_targets(db, post)
    segment_id = _resolve_part(post, part)
    part_media = _existing_part_media(db, post, part)
    suffix = "" if part == 1 else f" (part {part})"

    own = _own_r2_source(db, user, url)
    if own is not None:
        # No outbound request on this path, so there is nothing to hold a lock
        # across: take it now and keep it, exactly as every attach used to.
        if relock is not None:
            post, segment_id, part_media = _relock(db, relock, part)
            platform = rule_targets(db, post)
        row = _attach_copy(db, user, post, own, part_media, suffix, part,
                           url=url, file_name=file_name, segment_id=segment_id,
                           platform=platform, origin=source)
    else:
        row, duplicate = _attach_download(
            db, user, post, part_media, suffix, part, started,
            url=url, file_name=file_name, segment_id=segment_id,
            fetch=fetch, relock=relock, platform=platform, origin=source,
        )
        if duplicate:
            # Nothing new was stored, so there is nothing new to meter.
            db.refresh(row)
            return Attached(row, True)

    db.refresh(row)
    return Attached(row, False)


def _attach_copy(db, user, post, source, part_media, suffix, part, *,
                 url, file_name, segment_id, platform="x", origin="api") -> PostMedia:
    """No fetch at all: the bytes are already ours, in the same bucket."""
    from app.mcp.media_bodies import video_too_large

    _check_x_rule([*part_media, source], suffix, part, platform, post_id=post.id)
    if source.media_type == "video":
        # A web upload may be up to the plan's cap; each network takes its
        # provider's. The plan cap itself is ``request_upload``'s, below.
        limit = _video_limit(platform)
        if source.file_size > limit:
            raise _too_large_for(video_too_large(limit, source.file_size), platform)
    if isinstance(source, MediaAsset):
        from app.services.media_library_attach import attach_from_library
        return attach_from_library(db, user, post.id, source.id, part=part)
    row = claim_row(
        db,
        user,
        post,
        file_name=_safe_file_name(
            file_name or source.file_name,
            url,
            _extension_of(source.file_name),
            fallback=source.media_type,
        ),
        mime_type=source.mime_type,
        file_size=source.file_size,
        segment_id=segment_id,
    )
    source_key = source.r2_key
    dims = (source.width, source.height) if source.media_type == "image" else (None, None)
    store_and_confirm(
        db,
        user,
        row,
        lambda: r2_storage.copy_object(source_key, row.r2_key),
        "copy",
        source=origin,
        duration_seconds=source.duration_seconds if source.media_type == "audio" else None,
    )
    if dims[0]:
        # The same bytes, so the same size (the download path's note below).
        row.width, row.height = dims
        db.commit()
    return row


def _relock(db, relock: Callable[[], Post], part: int) -> tuple:
    """Take the draft's locks back and re-read the part UNDER them.

    ``(post, segment_id, part_media)``. Both re-reads matter: the segment the
    attachment was headed for can have been deleted while the bytes were in
    flight (``claim_row`` would then fail on the FK), and the part can have
    filled up, which is what the rule check that follows is for.
    """
    post = relock()
    return post, _resolve_part(post, part), _existing_part_media(db, post, part)


def _attach_download(db, user, post, part_media, suffix, part, started, *,
                     url, file_name, segment_id, fetch, relock=None,
                     platform="x", origin="api") -> tuple[PostMedia, bool]:
    """Fetch, sniff, rule-check at the sniff, then store the body.

    With a ``relock`` the download runs outside any transaction of ours and the
    rules are re-run under the lock afterwards; the module docstring says why.
    ``(row, duplicate)``: the same bytes already on this part return that row
    (``media_dedupe``), checked under the lock before any rule or store.
    """
    from app.mcp import media_fetch
    from app.mcp.media_bodies import MediaTooLarge

    # Nothing the platform accepts can join this part: refused, no egress spent.
    _refuse_if_part_full(part_media, suffix, part, platform, post_id=post.id)
    video_cap, plan_cap = _video_caps(user, platform)
    audio_cap = _audio_limit(platform)

    # What the part holds, as plain values. After the rollback below every one
    # of those rows is expired, and reading one mid-fetch would open a
    # transaction on the connection we just gave back.
    held = [_Candidate(m.media_type, m.mime_type, m.file_size) for m in part_media]
    post_id = post.id
    if relock is not None:
        db.rollback()

    def admit(media_type: str, mime: str, declared: Optional[int]) -> None:
        # After the sniff, before the body: a video onto a part holding images
        # is refused after ~64 bytes, not after the download.
        _check_x_rule([*held, _Candidate(media_type, mime)], suffix, part, platform, post_id=post_id)
        cap = audio_cap if media_type == "audio" else video_cap
        if media_type in ("video", "audio") and declared is not None and declared <= cap:
            # The rolling byte quota ``request_upload`` would refuse AFTER a
            # download of this size; the declared length lets it refuse first.
            try:
                check_upload_quota(db, user, declared)
            finally:
                # That SELECT opened a transaction on a connection that is about
                # to go idle for the rest of the download.
                if relock is not None:
                    db.rollback()

    if fetch is None:
        fetch = media_fetch.fetch_media
    try:
        fetched = fetch(url, video_max_bytes=video_cap, admit=admit, audio_max_bytes=audio_cap)
    except MediaTooLarge as exc:
        if plan_cap is not None and exc.kind == "video":
            # The plan's own cap was the binding one: its structured limit,
            # exactly what the web's ``request_upload`` raises.
            plan_limits.check_video_size(user, exc.seen)
        raise _too_large_for(exc, platform)

    try:
        if relock is not None:
            # The bytes are here; now take the locks and judge on what the draft
            # holds NOW, not on what it held before the download.
            post, segment_id, part_media = _relock(db, relock, part)
            platform = rule_targets(db, post)
            held = [_Candidate(m.media_type, m.mime_type, m.file_size) for m in part_media]
        same = media_dedupe.existing(post.id, part, fetched.sha256, part_media)
        if same is not None:
            return same, True
        # Re-run with the real type and size: ``admit`` is the fetcher's to
        # call, and an injected fetcher may not.
        _check_x_rule(
            [*held, _Candidate(fetched.media_type, fetched.mime, fetched.size)],
            suffix, part, platform, post_id=post_id,
        )
        import hashlib
        from app.services.media_library import find_duplicate
        from app.services.media_library_attach import attach_from_library

        if fetched.media_type in ("video", "audio"):
            digest = hashlib.file_digest(fetched.file, "md5").hexdigest()
            fetched.file.seek(0)
        else:
            digest = hashlib.md5(fetched.data, usedforsecurity=False).hexdigest()
        name = _safe_file_name(file_name, url, fetched.ext, fallback=fetched.media_type)
        twin = find_duplicate(db, user.id, digest, fetched.size)
        if twin:
            # The library file's own facts (a video's frame rate, length, size).
            _check_x_rule([*held, twin], suffix, part, platform, post_id=post_id)
            row = attach_from_library(db, user, post.id, twin.id, part=part, file_name=name)
            media_dedupe.remember(post.id, part, fetched.sha256, row.id)
            return row, False
        row = claim_row(
            db,
            user,
            post,
            file_name=name,
            mime_type=fetched.mime,
            file_size=fetched.size,
            segment_id=segment_id,
            # Do not let the PUT run holding this row's UPDATE lock.
            commit=relock is not None,
        )
        # Read the key BEFORE the PUT and close the read that fetched it: a
        # ``row.r2_key`` inside the ``store`` closure would open a transaction
        # and leave it open for the whole upload, which is the thing this path
        # exists to stop (``_attach_copy`` reads ``source_key`` the same way).
        r2_key = row.r2_key
        row_id = row.id
        if relock is not None:
            db.rollback()
        if fetched.media_type in ("video", "audio"):
            reader = DeadlineReader(fetched.file, started + VIDEO_BUDGET_S)
            store = lambda: r2_storage.upload_fileobj(  # noqa: E731
                r2_key, reader, fetched.mime
            )
        else:
            store = lambda: r2_storage.upload_bytes(  # noqa: E731
                r2_key, fetched.data, fetched.mime
            )
        store_and_confirm(db, user, row, store, "upload", source=origin,
                          duration_seconds=getattr(fetched, "duration_seconds", None))
        if fetched.media_type == "image" and getattr(fetched, "width", None):
            # The fetcher read them off the header (`media_bodies._dimensions`);
            # the library copy `register_media` makes next takes them from here.
            row.width, row.height = fetched.width, fetched.height
            asset = db.get(MediaAsset, row.asset_id) if row.asset_id else None
            if asset and not asset.width:
                asset.width, asset.height = row.width, row.height
            db.commit()
        # A video's frame rate, length and size are read only at the confirm
        # (``media_video``): judged on the stored row, as /api/v1's attach
        # does, and undone when the network refuses the file.
        try:
            _check_x_rule([*held, row], suffix, part, platform, post_id=post_id)
        except McpFailure:
            compensate(db, row)
            raise
        media_dedupe.remember(post_id, part, fetched.sha256, row_id)
        return row, False
    finally:
        # Deletes a video's temp file; nothing for an image.
        close = getattr(fetched, "close", None)
        if close is not None:
            close()
