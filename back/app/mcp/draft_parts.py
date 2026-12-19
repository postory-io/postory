"""What an incoming ``parts`` payload means against the draft already stored.

Split out of ``drafts_ops.py``, when the lean write response
(``draft_body(lean=True)``) pushed that module past the 500-line cap.
The seam is the one ``drafts_ops``' own docstring draws
one step further along: ``tools_drafts.py`` parses the wire, this module turns
the parsed parts into what the draft will hold, and ``drafts_ops.py`` runs the
session that writes it.

Both functions are pure — no session, no ``post`` write, no I/O — which is why
they sit here rather than beside the queries they feed. ``resolve_part_media``
only mutates the ``parts`` list it is handed; ``refuse_empty_parts`` only
raises. Nothing has been written when either one runs.
"""

from __future__ import annotations

from app.mcp.errors import McpFailure


def resolve_part_media(post, parts: list, kept: list[int]) -> list:
    """Decide what each part of an ``update_draft`` payload ends up holding.

    Two rules, and neither one deletes a file — ``remove_media`` is the only
    tool that does, and the docstrings promise exactly that:

    * **omitted** (``media_ids is None``; ``kept`` is those indexes) — the part
      keeps what it holds today. ``update_draft``'s ``parts`` REPLACE the thread
      and ``apply_thread_parts`` re-homes exactly what each part lists, so a
      part that says nothing about its attachments is a part with no media — and
      if it has no text either, ``resolve_thread_parts`` drops it, taking the
      segment, its PostMedia rows and its stored files with it. That is what the
      documented round trip (read a draft, change some text, send the parts
      back) did, silently.
    * **a list** — it is the whole truth about that part. What it leaves out is
      DETACHED, never destroyed: it goes back to the post-level pool, where the
      user can re-attach it. An explicit ``[]`` is "this part keeps nothing",
      which on a media-only part used to mean "drop the part and delete its
      files" (``[]`` never reached ``kept``, the part resolved to no text and no
      media, and the cascade took the R2 objects).

    The pool is ``segment_id IS NULL``, which in this data model IS part 1's
    media — so detached media lands on part 1, and a list on part 1 that omits
    its own media leaves that media exactly where it is. There is nothing below
    part 1 to fall to; ``remove_media`` is how an attachment goes away.

    Part 1's media is the post's own; parts 2..N are matched by the ``id`` the
    caller kept, and a NEW part has nothing to preserve.

    A row that is not ``uploaded`` (a file the retention sweep removed, an
    upload still pending) is no attachment the caller can see — the agent reads
    list uploaded files only (``serialize.agent_media``) — so its
    absence from a list says nothing about it: the sweep leaves it unlisted,
    and ``apply_thread_parts`` leaves an unlisted row on its own segment.
    """
    part1 = [m.id for m in sorted(post.media or [], key=lambda m: m.position)]
    by_segment = {
        seg.id: [m.id for m in sorted(seg.media or [], key=lambda m: m.position)]
        for seg in post.segments
    }
    unseen = {
        m.id
        for rows in [post.media or [], *(seg.media or [] for seg in post.segments)]
        for m in rows
        if m.status != "uploaded"
    }

    def held(index: int, part) -> list:
        """What this part holds in the database right now."""
        if part.id is not None:
            # At index 0 too: an id there is a segment being PROMOTED to part 1,
            # so what it holds is that segment's media. Reading part 1's list
            # for it handed the promoted segment's attachments to the cascade.
            return by_segment.get(part.id, [])
        return part1 if index == 0 else []

    kept_set = set(kept)
    for index, part in enumerate(parts):
        if index in kept_set:
            part.media_ids = list(held(index, part))

    # Whatever no part lists any more returns to the pool, instead of staying
    # silently attached (a partial list) or being destroyed (an explicit []).
    # A part the caller dropped entirely is NOT in this sweep: leaving a part's
    # id out deletes it with its attachments, and that is documented.
    listed = {m_id for part in parts for m_id in part.media_ids}
    pool = list(parts[0].media_ids)
    survivors = list(part1)
    for index, part in enumerate(parts):
        survivors.extend(held(index, part))
    for m_id in survivors:
        if m_id not in listed and m_id not in pool and m_id not in unseen:
            pool.append(m_id)
    parts[0].media_ids = pool
    return parts


def refuse_empty_parts(parts: list) -> None:
    """Refuse a part that would end up with neither text nor media.

    ``resolve_thread_parts`` DROPS such a part, which is how a media-only part
    lost its files. An agent that means to delete a part deletes it by leaving
    its ``id`` out of ``parts``; anything else is a mistake, and a mistake is
    named rather than guessed at. Nothing has been written when this raises.

    A lone part is the exception: the shared path does not drop it (it falls
    back to part 1 carrying the text), and emptying a one-part draft is what
    ``create_draft`` already allows — an invalid draft saves, carrying its
    issues.
    """
    if len(parts) < 2:
        return
    empty = [
        str(index + 1)
        for index, part in enumerate(parts)
        if not (part.content or "").strip() and not part.media_ids
    ]
    if not empty:
        return
    which = (
        f"Part {empty[0]} would"
        if len(empty) == 1
        else "Parts " + ", ".join(empty) + " would"
    )
    raise McpFailure(
        f"{which} have no text and no media, and an empty part cannot be saved.",
        code="invalid_argument",
        hint=(
            "Give the part text, or leave it out of `parts` to delete it (that "
            "deletes its attachments too). `media_ids: []` only detaches media "
            "from the part — it never deletes a file; `remove_media` does."
        ),
        hint_id="empty_part",
    )


__all__ = ["refuse_empty_parts", "resolve_part_media"]
