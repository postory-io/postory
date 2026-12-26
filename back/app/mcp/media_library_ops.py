"""What the media-library tools DO — the DB half of ``mcp/tools_media_library.py``.

The library itself is ``services/media_library.py`` (the web app's): this
module adds only what an MCP or ``/api/v1`` caller needs on top of it.

* ``list_page`` pages ``media_library.list_assets`` with an opaque offset
  cursor bound to the ``q``, folder, filters and sort it was issued for. The
  filters and sorts are the (``media_library_list``); an account is
  named by ``connection_id`` and resolved as every MCP call resolves one
  (``accounts._one_of``: another user's is ``not_found``).
* ``attach`` runs the checks every MCP media write runs (``media_ops``'s
  module docstring: ``require_editable`` AND ``refuse_if_mid_publish``, under
  the post's row locks) and the platform rules a copy of an own file runs
  (``media_from_url._attach_copy``), then ``media_library_attach.attach_from_library``
  for the attachment. The same library file already
  on that part is answered as a duplicate, never attached twice: an agent's
  retry must not double the attachment. ``replace_media_id``: it takes that
  attachment's part and position (``images.store.take_place``, the chat's
  Replace); a replayed replace, its attachment gone and the file
  on the draft, answers the same duplicate.
* ``save`` is ``media_library.save_to_library``: strict, any type, idempotent;
  with a ``folder`` the file is then moved there (``media_library_folders``).

Folders: ``folder`` names one of the user's library folders by id
or by name (case-insensitive; a name two folders share is refused with both),
or ``root`` for the files in none (:func:`resolve_folder`). The list filters by
it and names each file's folder; its first page lists the folders.

No delete here: MCP never deletes a library file; the
REST-only deletes and the folder, file and settings writes are
``media_manage_ops``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Optional

from fastapi import HTTPException

from app.mcp.cursors import bad_cursor, decode_cursor, encode_cursor, page_envelope
from app.mcp.drafts_ops import caller_user, draft_body, require_editable
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer
from app.mcp.common import iso
from app.mcp.media_ops import _media_body

#: The deepest offset a cursor may carry: far past any library (a library
#: holds at most ``plan_limits.LIBRARY_MAX_FILES`` files), far below Postgres's
#: bigint, so a pasted huge number is ``bad_cursor``, never an internal error.
MAX_OFFSET = 100_000


def _not_in_library() -> McpFailure:
    return McpFailure(
        "That id is not a file in this user's media library.",
        code="media_not_found",
        hint="list_media_library lists the library's files and their ids.",
        hint_id="library_file_ids",
    )


#: Folders listed on a library page's first page; a library holds few.
FOLDERS_LISTED = 100
#: ``folder`` naming the files in no folder.
ROOT = "root"


def _folders(db, user_id) -> list:
    from app.services.media_library_folders import list_folders

    return sorted(list_folders(db, user_id), key=lambda f: (f.name.lower(), str(f.id)))


def folder_item(folder) -> dict:
    item = {"id": str(folder.id), "name": folder.name}
    if folder.parent_id is not None:
        item["parent_id"] = str(folder.parent_id)
    return item


def resolve_folder(db, user_id, folder: Optional[str]):
    """``folder`` as one of the user's folders (an id, else a name), ``ROOT``,
    or None for none named; a refusal names the folders to choose from."""
    from uuid import UUID

    if folder is None or not folder.strip():
        return None
    wanted = folder.strip()
    if wanted.lower() == ROOT:
        # `root` is always General; a folder of that name is reached by its id.
        return ROOT
    folders = _folders(db, user_id)
    try:
        by_id = UUID(wanted)
    except ValueError:
        by_id = None
    matches = [f for f in folders if f.id == by_id] if by_id is not None else [
        f for f in folders if f.name.strip().lower() == wanted.lower()
    ]
    if len(matches) == 1:
        return matches[0]
    listed = [folder_item(f) for f in folders[:FOLDERS_LISTED]]
    if matches:
        raise McpFailure(
            "Two or more library folders have that name; name one by its id.",
            code="media_folder_ambiguous", folders=[folder_item(f) for f in matches],
        )
    raise McpFailure(
        "No media-library folder of this user has that id or name.",
        code="media_folder_not_found", folders=listed,
        hint=(
            "Name one of folders by id or name, or root for files in no folder." if folders else
            "This user has no folders yet: leave folder out and the file goes to the library."
        ),
    )


def asset_item(asset, used_in_posts: int, folders: Optional[dict] = None, auto_delete_at=None) -> dict:
    """One library file as an agent reads it; an unknown size, length or alt
    is left out rather than sent as null. ``folder`` ``{id, name}`` when it is in
    one (absent = the library root); ``folders`` maps the user's folder ids.
    ``keep_in_library`` false: it came with a post or chat and the cleanup may
    delete it; ``auto_delete_at`` (``media_retention.auto_delete_dates``) only
    when the cleanup will, absent while kept, held or retention is never."""
    item = {
        "id": str(asset.id),
        "file_name": asset.file_name,
        "type": asset.media_type,
        "mime_type": asset.mime_type,
        "size_bytes": int(asset.file_size or 0),
    }
    for key in ("width", "height", "duration_seconds", "alt_text"):
        value = getattr(asset, key)
        if value is not None:
            item[key] = value
    item.update(
        used_in_posts=used_in_posts, source=asset.source, url=asset.public_url, created_at=iso(asset.created_at),
    )
    item["keep_in_library"] = bool(asset.keep_in_library)
    if auto_delete_at is not None:
        item["auto_delete_at"] = iso(auto_delete_at)
    folder = (folders or {}).get(asset.folder_id) if asset.folder_id is not None else None
    if folder is not None:
        item["folder"] = {"id": str(folder.id), "name": folder.name}
    return item


def folders_by_id(db, user_id) -> dict:
    return {f.id: f for f in _folders(db, user_id)}


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #
def filters_mark(filters: Optional[dict]) -> str:
    """The filters and sort (``list_page``'s ``filters``) as one stable string:
    values deduplicated and sorted, so their order never changes a cursor;
    empty for none and the default sort."""
    filters = filters or {}
    parts = {}
    if filters.get("media_type"):
        parts["t"] = filters["media_type"]
    for key, short in (("used_in", "u"), ("account_ids", "a"), ("sources", "s")):
        values = sorted({str(v).lower() for v in filters.get(key) or []})
        if values:
            parts[short] = values
    if filters.get("sort") not in (None, "newest"):
        parts["o"] = filters["sort"]
    return json.dumps(parts, sort_keys=True, separators=(",", ":")) if parts else ""


def _query_mark(q: Optional[str], folder: Optional[str] = None, filters: Optional[dict] = None) -> str:
    """What binds a cursor to its search, folder, filters and sort: a cursor
    from one set paged with another would skip or repeat files silently. A
    listing with no filter and the default sort marks as it did before them,
    so a cursor issued then still pages."""
    needle = (q or "").strip()
    place = (folder or "").strip().lower()
    extra = filters_mark(filters)
    if extra:
        return hashlib.sha256(f"{needle}\0{place}\0{extra}".encode()).hexdigest()[:12]
    if not place:
        return hashlib.sha256(needle.encode()).hexdigest()[:12] if needle else ""
    return hashlib.sha256(f"{needle}\0{place}".encode()).hexdigest()[:12]


def offset_of(
    cursor: Optional[str], q: Optional[str], folder: Optional[str] = None, filters: Optional[dict] = None,
) -> int:
    """The offset ``cursor`` carries, or ``bad_cursor``; 0 for none."""
    payload = decode_cursor(cursor)
    if not payload:
        return 0
    offset = payload.get("o")
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 < offset <= MAX_OFFSET:
        raise bad_cursor()
    if payload.get("q", "") != _query_mark(q, folder, filters):
        raise bad_cursor()
    return offset


def _accounts(db, caller, account_ids: list) -> list:
    """The named accounts' ids, each the caller's own publishing account, or
    the refusal ``_one_of`` gives (``not_found``, ``unsupported_platform``).
    A filter, not an account the call acts as: no ``acting_as``."""
    from app.mcp import identity
    from app.mcp.accounts import _one_of, _require_connections, publish_platforms

    platforms = publish_platforms()
    connections = _require_connections(db, caller, platforms)
    ids = [_one_of(db, caller, connections, wanted, platforms).id for wanted in dict.fromkeys(account_ids)]
    identity.forget()
    return ids


def _just_added(db, caller, user_id) -> list[dict]:
    """The files the user added in this connection's upload cards within the hour (``upload_tokens.just_added``)."""
    from app.mcp.upload_tokens import just_added
    from app.models.media_asset import MediaAsset

    found = just_added(getattr(caller, "grant_id", None))
    if not found:
        return []
    rows = {str(a.id): a for a in db.query(MediaAsset).filter(
        MediaAsset.user_id == user_id, MediaAsset.id.in_([uuid.UUID(key) for key, _ in found]),
        MediaAsset.status == "uploaded")}
    return [{"asset_id": key, "type": rows[key].media_type, "added_as": name or rows[key].file_name}
            for key, name in found if key in rows]


def list_page(caller, params: dict) -> dict:
    from app.database import SessionLocal
    from app.services import media_library, media_retention

    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        q, limit, offset = params["q"], params["limit"], params["offset"]
        filters = params.get("filters") or {}
        chosen = resolve_folder(db, user.id, params.get("folder"))
        scope = None if chosen is None else ROOT if chosen == ROOT else chosen.id
        account_ids = _accounts(db, caller, filters["account_ids"]) if filters.get("account_ids") else None
        page = media_library.list_assets(
            db, user, q=q, limit=limit, offset=offset, folder=scope,
            media_type=filters.get("media_type"), used_in=filters.get("used_in"), account_ids=account_ids,
            sources=filters.get("sources"), sort=filters.get("sort") or "newest",
        )
        named = folders_by_id(db, user.id)
        deletes = media_retention.auto_delete_dates(db, user, [asset.id for asset, _ in page["items"]])
        items = [asset_item(asset, used, named, deletes.get(asset.id)) for asset, used in page["items"]]
        # An AI file: what made it, to make it again — the web preview's facts.
        from app.services import media_ai_inputs

        details = media_ai_inputs.ai_details(db, user.id, [a.id for a, _used in page["items"] if a.source == "ai"])
        for item, (asset, _used) in zip(items, page["items"]):
            made = media_ai_inputs.for_agents(details.get(asset.id))
            if made:
                item["ai"] = made
        has_more = offset + len(items) < page["total"]
        mark = _query_mark(q, params.get("folder"), filters)
        next_cursor = (
            encode_cursor({"o": offset + len(items), **({"q": mark} if mark else {})})
            if has_more else None
        )
        body = page_envelope(items, has_more=has_more, next_cursor=next_cursor, total=page["total"])
        body["usage"] = page["usage"]
        if offset == 0 and named:
            # The folders to file into or filter by, once per listing.
            body["folders"] = [folder_item(f) for f in list(named.values())[:FOLDERS_LISTED]]
        if offset == 0:
            # The default folder and the auto-delete periods (``update_media_settings``).
            from app.mcp.media_manage_ops import settings_body

            body["settings"] = settings_body(db, user)
            added = _just_added(db, caller, user.id)
            if added:
                body = {"just_added": added, **body}
        return body
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# attach
# --------------------------------------------------------------------------- #
def _replaced(db, user, post, asset_id, media_id):
    """``(the attachment to replace | None, its part, the file's own attachment when this replace already ran)``."""
    from app.models.post_media import PostMedia

    rows = db.query(PostMedia).filter(
        PostMedia.post_id == post.id, PostMedia.user_id == user.id, PostMedia.unplaced.is_(False),
        PostMedia.status.in_(("pending", "uploaded")),
    ).order_by(PostMedia.position).all()
    parts = {None: 1, **{s.id: i for i, s in enumerate(sorted(post.segments or [], key=lambda s: s.position), 2)}}
    old = next((m for m in rows if m.id == media_id and m.segment_id in parts), None)
    if old is not None:
        return old, parts[old.segment_id], None
    done = next((m for m in rows if m.asset_id == asset_id and m.segment_id in parts), None)
    if done is not None:
        return None, parts[done.segment_id], done
    raise McpFailure(
        "That replace_media_id is not an attachment of this draft.",
        code="media_not_found",
        hint="get_draft lists the draft's attachments (parts[n].media[].id).",
        hint_id="draft_media_ids",
    )


def attach(caller, params: dict) -> dict:
    """Copy one library file onto a part of a draft. Commits."""
    from app.database import SessionLocal
    from app.mcp.media_bodies import video_too_large
    from app.models.media_asset import MediaAsset
    from app.services import media_library_attach
    from app.services import posts as posts_service
    from app.services.images.store import take_place
    from app.services.posts.media_claim import STORAGE_ERRORS, storage_unavailable
    from app.services.posts.media_from_url import _existing_part_media, _resolve_part
    from app.services.posts.media_video_caps import _too_large_for, _video_limit
    from app.services.posts.media_url_rules import _check_x_rule, rule_targets

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        post, connection = posts_service.get_post(db, user, params["post_id"], for_update=True)
        require_editable(post)
        posts_service.refuse_if_mid_publish(db, [post.id], user.id)
        part = params["part"]
        _resolve_part(post, part)
        asset = (
            db.query(MediaAsset)
            .filter(
                MediaAsset.id == params["asset_id"],
                MediaAsset.user_id == user.id,
                MediaAsset.deleted_at.is_(None),
                MediaAsset.status == "uploaded",
            )
            .first()
        )
        if asset is None:
            raise _not_in_library()
        old, replacing = None, params.get("replace_media_id")
        if replacing is not None:
            old, part, done = _replaced(db, user, post, asset.id, replacing)
            if done is not None:
                body = draft_body(db, post, connection, lean=True)
                body["media"] = {**_media_body(done, part), "duplicate": True}
                return body
        part_media = [m for m in _existing_part_media(db, post, part) if old is None or m.id != old.id]
        if old is not None and old.asset_id == asset.id:
            part_media = [old, *part_media]  # its own file already: the duplicate below
        same = next((m for m in part_media if m.asset_id == asset.id), None)
        if same is not None:
            # Already there: that attachment, as `attach_media_from_url` answers
            # the same bytes twice. Nothing is copied or metered.
            body = draft_body(db, post, connection, lean=True)
            body["media"] = {**_media_body(same, part), "duplicate": True}
            return body

        # The platform's rules with this file on the part, before any copy
        # (`media_from_url._attach_copy`, the copy of an own file).
        platform = rule_targets(db, post)
        _check_x_rule([*part_media, asset], "" if part == 1 else f" (part {part})", part, platform, post_id=post.id)
        if asset.media_type == "video" and asset.file_size > _video_limit(platform):
            limit = _video_limit(platform)
            raise _too_large_for(video_too_large(limit, asset.file_size), platform)

        try:
            row = media_library_attach.attach_from_library(
                db, user, post.id, asset.id, part=part, alt_text=params.get("alt_text"),
            )
        except HTTPException as exc:
            db.rollback()
            if exc.status_code == 404:
                # Deleted in the web app between the read above and the lock.
                raise _not_in_library() from exc
            raise
        except STORAGE_ERRORS as exc:
            db.rollback()
            raise storage_unavailable("copy") from exc
        replaced = take_place(db, user, row, replacing) if old is not None else None
        db.refresh(row)
        db.refresh(post)
        body = draft_body(db, post, connection, lean=True)
        body["media"] = {**_media_body(row, part), **({} if replaced is None else {"replaced": replaced})}
        return body
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# save
# --------------------------------------------------------------------------- #
def save(caller, params: dict) -> dict:
    """Put one of the user's attachments in the library (strict form)."""
    from app.database import SessionLocal
    from app.services import media_library, media_retention

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        # The folder first: a wrong name is refused before anything is saved.
        target = resolve_folder(db, user.id, params.get("folder"))
        try:
            asset, duplicate = media_library.save_to_library(db, user, params["media_id"])
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            raise McpFailure(
                "No attachment of this user has that media_id.",
                code="media_not_found",
                hint="get_draft lists a draft's attachments: parts[n].media[].id.",
                hint_id="draft_media_ids",
            ) from exc
        if target is not None:
            from app.services.media_library_folders import move_assets

            folder_id = None if target == ROOT else target.id
            if asset.folder_id != folder_id:
                move_assets(db, user.id, [asset.id], folder_id)
                db.refresh(asset)
        used = media_library.usage_counts(db, [asset.id]).get(asset.id, 0)
        deletes = media_retention.auto_delete_dates(db, user, [asset.id]).get(asset.id)
        return {
            "asset": asset_item(asset, used, folders_by_id(db, user.id), deletes),
            "duplicate": duplicate,
            "usage": media_library.library_usage(db, user),
        }
    finally:
        db.close()
