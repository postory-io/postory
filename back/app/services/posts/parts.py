"""Thread parts: the ragged client payload in, the canonical part list out.

Part 1 is always ``Post.content``; parts 2..N are ``post_segments`` rows. Every
write surface (web composer, chat session, duplicate, MCP ``update_draft``) goes
through ``resolve_thread_parts`` then ``apply_thread_parts``, so per-part media
re-homing has exactly one implementation.

Moved out of ``app/api/routes/posts.py``; the route keeps underscore
aliases so its importers and monkeypatchers are untouched. The one addition
since is ``delete_r2_objects_after_commit``: dropping a part deletes stored
files, and that must not happen for a save that never commits.
"""

import logging
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.services.media_types import is_library_key

if TYPE_CHECKING:
    from app.schemas.post import PartInput

logger = logging.getLogger(__name__)

#: Session-scoped list of R2 keys whose DB rows are gone but whose objects must
#: not disappear unless the transaction that dropped them commits.
_PENDING_R2 = "posts.parts.pending_r2_keys"
#: Set once per session, so the two listeners below are registered once.
_PENDING_R2_HOOKED = "posts.parts.pending_r2_hooked"


def _drop_pending_r2(session) -> list[str]:
    return session.info.pop(_PENDING_R2, [])


def _delete_pending_r2(session) -> None:
    keys = _drop_pending_r2(session)
    if keys:
        # Imported here so a test patching ``r2_storage.delete_objects`` is read
        # at call time, like every other storage call site.
        from app.services.r2_storage import delete_objects

        try:
            delete_objects(keys)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("Cleanup of detached media deferred to the storage sweep", exc_info=True)


def delete_r2_objects_after_commit(db: Session, keys: list[str]) -> None:
    """Queue an R2 delete that happens only if this transaction commits.

    A ``flush()`` can be rolled back; an R2 delete cannot. Deleting inline
    destroys the files of a save that
    then fails, leaving the rows back in place and the images gone for good.

    Nothing in this codebase ordered a storage delete AFTER a commit before
    (``services/media.py`` deletes first and commits after), so this is the
    smallest thing that does: the keys are parked on the session, and a pair of
    listeners registered once per session either fires them after the commit or
    drops them on a rollback. A session closed without committing drops them
    too — an orphaned object can still be reclaimed, a deleted one cannot.
    """
    if not keys:
        return
    from sqlalchemy.dialects.postgresql import insert
    from app.models.media_asset import MediaObjectRetirement

    db.execute(insert(MediaObjectRetirement).values([{"r2_key": key} for key in set(keys)]).on_conflict_do_nothing())
    if not db.info.get(_PENDING_R2_HOOKED):
        db.info[_PENDING_R2_HOOKED] = True
        event.listen(db, "after_commit", _delete_pending_r2)
        event.listen(
            db,
            "after_soft_rollback",
            lambda session, previous_transaction: _drop_pending_r2(session),
        )
    db.info.setdefault(_PENDING_R2, []).extend(keys)


def resolve_thread_parts(
    content: str | None, parts: "list[PartInput] | None"
) -> "list[PartInput]":
    """Return the ordered, meaningful parts for a post.

    Drops parts that have neither text nor media. Falls back to a single part
    carrying ``content`` so a normal post is just a thread with one part.
    """
    from app.schemas.post import PartInput

    if parts:
        cleaned = [
            PartInput(
                id=p.id,
                content=(p.content or "").rstrip(),
                media_ids=p.media_ids,
                # Only when the caller sent one: an omitted delay keeps the
                # part's stored one (``apply_thread_parts``).
                **({"delay_seconds": p.delay_seconds} if "delay_seconds" in p.model_fields_set else {}),
            )
            for p in parts
            if (p.content and p.content.strip()) or p.media_ids
        ]
        if cleaned:
            return cleaned
    return [PartInput(content=content or "")]


def strings_to_parts(parts: "list[str] | None", content: str | None, delays: "list[int | None] | None" = None) -> "list[PartInput]":
    """Adapter: build PartInputs from plain string parts (session paths). One part is the post's own text
    (``content``) where it has one: a one-entry list left under an edited text is the old text."""
    from app.schemas.post import PartInput

    if parts:
        cleaned = [PartInput(content=(p or "").rstrip(),
                             **({"delay_seconds": delays[i]} if delays is not None and 0 < i < len(delays) else {}))
                   for i, p in enumerate(parts) if p is not None and (p.strip() or delays is not None)]
        if len(cleaned) > 1 or (cleaned and not (content or "").strip()):
            return cleaned
    return [PartInput(content=content or "")]


def _clone_attachment(db: Session, media: PostMedia) -> PostMedia | None:
    """A new row of the same library file, for one more part (``None`` if it
    has none). Only a canonical library key is shared: the asset owns that
    object, so dropping either row never deletes it; a post-private key is not
    safe to share."""
    if media.status != "uploaded" or not media.asset_id or not is_library_key(media.r2_key):
        return None
    clone = PostMedia(id=uuid4(), **{
        col: getattr(media, col) for col in (
            "post_id", "user_id", "r2_key", "public_url", "media_type", "mime_type", "file_size",
            "file_name", "status", "position", "duration_seconds", "width", "height", "frame_rate",
            "uploaded_at", "expires_at", "alt_text", "asset_id",
        )
    })
    db.add(clone)
    return clone


def apply_thread_parts(
    db: Session, post: Post, parts: "list[PartInput]", user_id: UUID
) -> None:
    """Set part 1 + upsert ``post_segments`` for parts 2..N, re-homing media.

    Upsert (not replace-all): segments are matched by id so each part keeps its
    own media across edits/reorders. Each part's ``media_ids`` re-home those
    PostMedia rows onto the part (segment_id NULL for part 1), placing an
    ``unplaced`` row the composer uploaded for a part not saved yet. Segments whose id
    no longer appears are deleted, cascading their media — and their stored R2
    objects go with them, but only once the caller commits
    (``delete_r2_objects_after_commit``).

    A segment id at ``parts[0]`` is that segment being PROMOTED to part 1: the
    row goes, its media moves to post level, and nothing of it is deleted.
    """
    post.content = parts[0].content
    post.is_thread = len(parts) > 1

    # Only this post's own media may be assigned (cross-tenant/-post ids ignored).
    valid_media = {
        m.id: m
        for m in db.query(PostMedia)
        .filter(PostMedia.post_id == post.id, PostMedia.user_id == user_id)
        .all()
    }

    existing = {s.id: s for s in post.segments}
    incoming_ids = {p.id for p in parts[1:] if p.id is not None}
    incoming_media_ids = {m_id for p in parts for m_id in p.media_ids}

    # A segment id at parts[0] is a PROMOTION, not a vanished part: that part
    # becomes part 1, which is the post itself, so the segment row does go — but
    # its media goes to post level with it, never onto the cascade. Reading the
    # kept ids from ``parts[1:]`` alone put every attachment of a promoted
    # segment in the orphan list and then deleted the stored files, unless the
    # caller happened to re-list them (the web composer's ``movePart`` does; an
    # omitted ``media_ids`` does not).
    #
    # Re-homed from ``valid_media`` — the fresh query above — and not from
    # ``seg.media``: a caller that created the media row without going through
    # the collection holds an empty one, so the collection cannot see the row the
    # FK cascade is about to delete. Every loop below reads the same fresh query,
    # for the same reason.
    promoted = parts[0].id if parts[0].id in existing else None
    if promoted is not None:
        for row in valid_media.values():
            if row.segment_id == promoted:
                row.segment_id = None
                incoming_media_ids.add(row.id)
        db.flush()
        db.expire(existing[promoted], ["media"])

    # What each segment REALLY holds, read off the fresh query above rather than
    # off ``seg.media``. ``PostSegment.media`` is ``lazy="selectin"``, so the
    # collection is loaded the moment the segment is, and it is empty for every
    # row created with ``segment_id`` set outside it (``media_from_url`` does
    # exactly that). Nothing below could then see the attachment, so the detach
    # was a no-op and the FK cascade deleted the user's file — the same hazard
    # the promotion branch above closes, for every other case.
    # Built AFTER that branch so a promoted segment's rows already read NULL.
    media_by_segment: dict[UUID, list[PostMedia]] = {}
    for row in valid_media.values():
        if row.segment_id is not None:
            media_by_segment.setdefault(row.segment_id, []).append(row)

    # Detach any media being re-homed to a surviving part so the vanished-segment
    # cascade below doesn't delete media the caller actually kept.
    detached: set[UUID] = set()
    for sid in existing:
        if sid in incoming_ids:
            continue
        for m in media_by_segment.get(sid, ()):
            if m.id in incoming_media_ids:
                m.segment_id = None
                detached.add(sid)
    db.flush()
    # Assigning the FK does not touch the segment's already-loaded ``media``
    # collection and ``flush()`` expires nothing, so that collection still holds
    # the row we just re-homed: the delete below would cascade onto it and its
    # R2 key would go into the orphan list — the exact file the caller kept.
    # Expiring the collection makes the next read the database's answer.
    for sid in detached:
        db.expire(existing[sid], ["media"])

    # Delete vanished segments. Their remaining media DB rows cascade away
    # (delete-orphan + FK), but the R2 objects must be removed explicitly or
    # they orphan in storage (e.g. removing a thread part that has an image).
    orphan_keys: list[str] = []
    for sid, seg in list(existing.items()):
        if sid in incoming_ids:
            continue
        # Both sources, deduped by id: the collection can miss a row the fresh
        # query has (above), and the query is user-scoped so it could in
        # principle miss one the collection has. A key missing here leaks the
        # object in R2 after its DB row cascades away.
        doomed = {m.id: m for m in seg.media}
        doomed.update({m.id: m for m in media_by_segment.get(sid, ())})
        orphan_keys.extend(
            m.r2_key
            for m in doomed.values()
            # Second guard, because the delete is irreversible: a re-homed row
            # never belongs in this list, whatever the collection says.
            if m.r2_key and not is_library_key(m.r2_key) and m.id not in incoming_media_ids
        )
        db.delete(seg)
    db.flush()
    # After the commit, never after the flush: see the helper.
    delete_r2_objects_after_commit(db, orphan_keys)

    # Park surviving segments at temp negative positions so the final
    # reassignment can't trip the (post_id, position) unique constraint.
    survivors = [existing[sid] for sid in existing if sid in incoming_ids]
    for idx, seg in enumerate(survivors):
        seg.position = -(idx + 1)
    db.flush()

    # media_id -> (segment_id | None, position-within-part)
    assignment: dict[UUID, tuple[UUID | None, int]] = {}

    def assign(m_id: UUID, seg_id: UUID | None, pos: int) -> None:
        # One row is one attachment on one part. The same id listed again (the
        # same file on two parts, or twice on one) gets its own row of that
        # library file instead of moving the first: last-wins took the photo off
        # the earlier part.
        if m_id not in assignment:
            assignment[m_id] = (seg_id, pos)
            return
        # A caller that re-sends the shared id on every save reuses the copy an
        # earlier save made on this part, rather than stacking another.
        source = valid_media[m_id]
        clone = next((
            row for row in valid_media.values()
            if row.asset_id and row.asset_id == source.asset_id and row.segment_id == seg_id
            and not row.unplaced and row.r2_key == source.r2_key and row.status == "uploaded"
            and row.id not in incoming_media_ids and row.id not in assignment
        ), None) or _clone_attachment(db, source)
        if clone is None:
            logger.warning("media %s listed on two parts has no library file to share; kept on the first", m_id)
            return
        valid_media[clone.id] = clone
        assignment[clone.id] = (seg_id, pos)

    for pos, m_id in enumerate(parts[0].media_ids):
        if m_id in valid_media:
            assign(m_id, None, pos)

    for i, part in enumerate(parts[1:], start=1):
        # A part's wait before it goes out (``post_plan``): set only when the
        # caller sent it, so a surface that never edits delays (Studio's shadow
        # sync, MCP ``update_draft``) keeps each part's own across a save.
        sent_delay = "delay_seconds" in part.model_fields_set
        if part.id is not None and part.id in existing:
            seg = existing[part.id]
            seg.content = part.content
            seg.position = i
            if sent_delay:
                seg.delay_seconds = part.delay_seconds
        else:
            seg = PostSegment(
                id=uuid4(), post_id=post.id, user_id=user_id,
                position=i, content=part.content,
                delay_seconds=part.delay_seconds if sent_delay else None,
            )
            db.add(seg)
            db.flush()  # materialize seg.id for media assignment
        for pos, m_id in enumerate(part.media_ids):
            if m_id in valid_media:
                assign(m_id, seg.id, pos)

    db.flush()

    for m_id, (seg_id, pos) in assignment.items():
        media = valid_media[m_id]
        media.segment_id = seg_id
        media.position = pos
        # A file the composer put on a part the server did not have yet is on
        # that part from this save on; one no part lists stays
        # unplaced, read by nothing, until the sweep drops it.
        media.unplaced = False


def parts_by_origin(
    db: Session, post: Post, part_texts: "list[str]", user_id: UUID,
    origin: "list[int | None] | None" = None, merges: "dict | None" = None,
    delays: "list[int | None] | None" = None,
) -> "list[PartInput]":
    """New thread part *texts* as ``PartInput``s onto ``post``'s parts, each part's media with it.

    ``origin[i]`` is the 1-based part of ``post`` as it stands that new part ``i`` is (a chat thread edit's
    remove, add or move: ``thread_edits.PART_ORIGIN_KEY``), None a part new this edit; without it (or one that
    does not fit the texts) parts are matched BY ORDER, as before. A part that moves takes its segment id and its
    media; part 1 moved later takes its media onto a new segment, a segment moved first is promoted (its media to
    post level, ``apply_thread_parts``). The media of a part 1 the edit removed are left on no part (``unplaced``:
    read by nothing, swept), and so are a removed segment's (kept, not cascaded, so an undo puts them
    back; the sweep drops one no undo placed). ``merges``: ``{surviving part: [parts merged into it]}`` (1-based, as
    ``origin``'s; a chat ``merge`` op): their media go on the merged part after its own. Media are read fresh (a
    segment's collection can miss a row ``media_from_url`` made)."""
    from app.schemas.post import PartInput

    texts = [t for t in part_texts if t is not None]
    segments = sorted(post.segments or [], key=lambda s: s.position)
    rows = (
        db.query(PostMedia)
        .filter(PostMedia.post_id == post.id, PostMedia.user_id == user_id, PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position)
        .all()
    )
    held: dict = {}
    for row in rows:
        held.setdefault(row.segment_id, []).append(row.id)
    if not origin or len(origin) != len(texts) or any(
            o is not None and not 1 <= o <= len(segments) + 1 for o in origin):
        origin = [i if i <= len(segments) + 1 else None for i in range(1, len(texts) + 1)]
    merges = {int(k): [int(j) for j in v] for k, v in (merges or {}).items()}
    absorbed = {j for v in merges.values() for j in v if 1 <= j <= len(segments) + 1}

    def media_of(part: int) -> list:
        own = list(held.get(None if part == 1 else segments[part - 2].id) or [])
        return own + [m for j in merges.get(part, []) if j in absorbed for m in media_of(j)]

    parts: list[PartInput] = []
    for i, (text, was) in enumerate(zip(texts, origin)):
        if was is None:
            parts.append(PartInput(content=text))
        elif was == 1:
            parts.append(PartInput(content=text, media_ids=media_of(1)))
        else:
            seg = segments[was - 2]
            parts.append(PartInput(id=seg.id, content=text, media_ids=media_of(was)))
        if i > 0 and delays is not None and i < len(delays):
            parts[-1] = PartInput.model_validate({**parts[-1].model_dump(exclude_unset=True), "delay_seconds": delays[i]})
    gone = [j for j in range(1, len(segments) + 2) if j not in origin and j not in absorbed]
    if gone:
        listed = {m for p in parts for m in p.media_ids}
        for row in rows:
            part = 1 if row.segment_id is None else next(
                (j for j, seg in enumerate(segments, 2) if seg.id == row.segment_id), None)
            if part in gone and row.id not in listed:
                row.segment_id = None
                row.unplaced = True
        db.flush()  # before the save's locked re-read of the post's media
        for seg in segments:  # the delete's cascade reads each segment's collection: it holds them no more
            db.expire(seg, ["media"])
    return parts


def sync_shadow_thread_text(
    db: Session, shadow: Post, part_texts: "list[str]", user_id: UUID,
    origin: "list[int | None] | None" = None, merges: "dict | None" = None,
    delays: "list[int | None] | None" = None,
) -> None:
    """Apply new thread part *texts* onto a shadow post, preserving per-part media.

    Agent thread tools (edit/add/remove/reorder_thread_part) only mutate the
    session-state parts (plain strings); they never touch the shadow DB post that
    the schedule/publish/preview paths read via ``get_post``. This re-homes the
    new texts onto the shadow, matching session parts to existing segments BY
    ORDER so each surviving part keeps its segment id and its media — or by
    ``origin`` when the edit removed, added or moved parts (:func:`parts_by_origin`).
    """
    texts = [t for t in part_texts if t is not None]
    if not texts:
        return
    apply_thread_parts(db, shadow, parts_by_origin(db, shadow, texts, user_id, origin, merges, delays), user_id)
