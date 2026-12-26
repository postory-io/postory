"""What actually goes out: the ordered ``(text, media_ids)`` parts of one delivery.

Both paths answer the same two questions here — which copy is authoritative (the
row's frozen snapshot, or the user's current version), and where a resumed chain
restarts — and they answer them differently on purpose, because a scheduled row
and a direct PublishTask checkpoint differently. Keeping both in one module is
what makes the difference readable.
"""

from app.services.post_plan import (
    PlannedPart,
    effective_delivery_plan,
    plan_from_snapshot,
)
from app.services.publish import added_comment

from .constants import get_logger

logger = get_logger()


def resolve_scheduled_parts(
    db, sp, *, is_ghost: bool, scheduled_post_id
) -> tuple[list[PlannedPart], bool, int]:
    """``(parts, resumed_tail_from_current, start)`` for a scheduled delivery.

    Already-posted parts are frozen; the tail is not. The snapshot exists so a
    resumed chain can't re-post part 1 or renumber the chain — but the WHOLE plan
    used to be frozen with it, so a thread that died on part 2 re-sent the same
    rejected part 2 forever, however many times the user fixed it after being
    told to "fix it and republish". Keep the snapshot as the record of what went
    out, and publish the remaining parts from the user's current version.

    **Unless the user confirmed this exact copy before the row was queued.**
    ``parts_confirmed_at`` is set only by the MCP handshake, where the snapshot
    is the content shown in the preview and agreed with the confirmation token
    — the same rule ``resolve_direct_parts`` already applies to a direct MCP
    publish. There the whole snapshot is authoritative, tail included: the draft
    stays editable while the schedule is pending, and sending an edit nobody
    confirmed is exactly what the handshake exists to prevent. The resume cursor
    still applies, so a partially published chain never re-posts a part.

    ``start`` is the resume cursor the caller's publish loop begins at.

    Parts are ``post_plan.PlannedPart``s: the current version is the whole
    delivery plan (delays, the finisher, the first comment) and a snapshot
    item carries the same keys, so a web row's tail — its delays and comment
    included — follows the draft, and a confirmed row's does not.
    """
    start = sp.published_part_count or 0
    snapshot = plan_from_snapshot(sp.resolved_parts)
    # A comment added to the live post is on the row alone (``publish/added_comment``).
    confirmed = getattr(sp, "parts_confirmed_at", None) is not None or added_comment.pinned(sp)
    current_parts = effective_delivery_plan(
        db, sp.post, sp.social_connection, is_ghost=is_ghost
    )
    resumed_tail_from_current = False
    if confirmed and snapshot and len(snapshot) >= start:
        parts = snapshot
    elif start > 0 and len(snapshot) >= start:
        parts = snapshot[:start] + current_parts[start:]
        resumed_tail_from_current = len(current_parts) > start
    elif start > 0 and snapshot:
        # Cursor past the snapshot (only reachable from inconsistent legacy
        # data): don't guess which parts went out — keep the old behaviour.
        parts = snapshot
    else:
        parts = current_parts
    # Ghost posts are single-part by contract; defensively truncate so a
    # mis-saved thread can't publish extra parts as a ghost.
    if is_ghost and len(parts) > 1:
        logger.warning(
            "Ghost post %s had %d parts; forcing single-part",
            scheduled_post_id, len(parts),
        )
        parts = parts[:1]
    return parts, resumed_tail_from_current, start


def resolve_direct_parts(
    db,
    *,
    db_post,
    publish_task_row,
    connection_id: str,
    text: str,
    parts: list[str] | None,
    is_ghost: bool,
) -> list[PlannedPart]:
    """The ordered parts of a direct ("Publish now") delivery.

    **The row's snapshot is authoritative from part 1**. Whatever
    ``resolved_parts`` holds is what goes out: it is what the dispatch resolved,
    what an MCP ``preflight_publish`` fingerprinted and what the user was shown
    in the preview, so re-reading the mutable draft here would let the content
    move between the preview and the send. It cannot strand a stale copy on a
    retry either, because the only writer of a re-armed row
    (``create_publish_batch``'s retry branch) re-resolves the snapshot from the
    current post whenever nothing of that row has published yet — deciding
    once, where the user's intent is known, instead of twice.

    Without a snapshot: the DB thread (which carries each part's own media via
    segment_id); else caller-supplied parts (session posts with no persisted
    thread, text only); else a single post (media_ids None → the connector loads
    the post's media by post_id, preserving single-post behaviour).
    """
    snapshot_wins = bool(publish_task_row and publish_task_row.resolved_parts)
    if snapshot_wins:
        resolved_parts = plan_from_snapshot(publish_task_row.resolved_parts)
    elif db_post is not None:
        from uuid import UUID

        from app.models.social_connection import SocialConnection

        conn = db.get(SocialConnection, UUID(str(connection_id)))
        if conn is not None:
            resolved_parts = effective_delivery_plan(db, db_post, conn, is_ghost=is_ghost)
        else:
            from app.services.threads_util import get_effective_parts_media

            resolved_parts = [
                PlannedPart(part_text, media_ids)
                for part_text, media_ids in get_effective_parts_media(db, db_post, connection_id)
            ]
    elif parts:
        cleaned = [p for p in parts if p and p.strip()]
        resolved_parts = [PlannedPart(p, None) for p in cleaned] or [PlannedPart(text, None)]
    else:
        resolved_parts = [PlannedPart(text, None)]

    # Ghost posts are single-part by contract — drop any extra parts.
    if is_ghost:
        resolved_parts = resolved_parts[:1]
    return resolved_parts
