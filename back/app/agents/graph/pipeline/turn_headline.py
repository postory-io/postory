"""The one line a create or edit turn's reply opens with: what it did.

Replies said only "Created!" or "Updated!": the Translate chip appended a new post 5
and the user read "Created!". Now the line names it — "Added a Ukrainian version of
post 2 as post 5", "Updated post 2: shorter hook", "Wrote posts 4–6" — in English,
then ``localize_reply`` puts it in the user's language as every status line.

Built from structured facts only: the posts the turn staged
(``_pending_post:<id>`` / ``_pending_update:<id>``), their board numbers once merged
(``post_order.place_pending_posts``, the runner's own merge), a translation's
``translated_from`` / ``translation_language``, the thread ops that applied, and the
edit planner's ``change_note`` (its few words for the change it asked the writer
for). No entries → the old "Created!" / "Updated!".
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from app.agents.graph.pipeline.edit_length import asked_change
from app.agents.graph.pipeline.edit_shape import shape_change
from app.agents.graph.pipeline.last_created import (
    PENDING_CREATED_KEY, TURN_DONE_KEY, TURN_LOST_KEY, remember_acted,
)

#: A change note longer than this is cut (the planner was asked for a few words).
CHANGE_NOTE_CHARS = 60


def merged_board(state: Any) -> list[dict]:
    """The board as the runner will merge it: the posts, then this turn's staged
    new posts in its order (``agent_runner``: pending keys sorted, then placed)."""
    from app.agents.tools.post_order import place_pending_posts

    posts = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    # ADK's State is no Mapping: its merged view (value + this turn's delta) is to_dict().
    view = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    pending = [view[k] for k in sorted(view) if str(k).startswith("_pending_post:") and isinstance(view[k], dict)]
    return place_pending_posts(posts, pending) if pending else posts


def board_number(board: list[dict], post_id: Any) -> Optional[int]:
    """A post's 1-based number on ``board``, else None."""
    return next((n for n, p in enumerate(board, 1) if str(p.get("id")) == str(post_id)), None)


def _numbers(numbers: list[int]) -> str:
    """"post 4" · "posts 4–6" · "posts 2, 4 and 5"."""
    numbers = sorted(set(numbers))
    if len(numbers) == 1:
        return f"post {numbers[0]}"
    if numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"posts {numbers[0]}–{numbers[-1]}"
    return f"posts {', '.join(map(str, numbers[:-1]))} and {numbers[-1]}"


def _note(value: Any, limit: Optional[int] = CHANGE_NOTE_CHARS) -> str:
    text = " ".join(str(value or "").split()).rstrip(".")
    if limit is not None and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0]
    return text


def edited_posts(state: Any, results: list[dict]) -> list[Optional[dict]]:
    """The posts this turn's edit ops rewrote or created, as staged for the merge."""
    posts = []
    for result in results:
        if not result.get("success") or not result.get("post_id"):
            continue
        if result.get("kind") == "created":
            posts.append(state.get(f"_pending_post:{result['post_id']}"))
        elif result.get("kind") == "updated":
            posts.append(state.get(f"_pending_update:{result['post_id']}"))
    return posts


def create_headline(state: Any, summary: dict) -> str:
    """"Wrote post 4." / "Wrote posts 4–6." — the posts this create turn staged."""
    ids = list((state.get(PENDING_CREATED_KEY) or {}).get("post_ids") or [])
    board = merged_board(state)
    numbers = [n for n in (board_number(board, pid) for pid in ids) if n]
    if not numbers:
        return ""
    threads = sum(
        1 for pid in ids
        if isinstance(state.get(f"_pending_post:{pid}"), dict)
        and len(state[f"_pending_post:{pid}"].get("parts") or []) > 1
    )
    what = _numbers(numbers)
    if threads == len(numbers) == 1:
        what += " (a thread)"
    elif threads == len(numbers):
        what += " (threads)"  # several asked for at once
    if (state.get(PENDING_CREATED_KEY) or {}).get("options") and len(numbers) > 1 and not summary.get("archived"):
        # Takes on one request, never a set to post.
        line = f"Wrote {len(numbers)} options to choose from: {what}."
    else:
        line = f"Wrote a new version as {what}." if summary.get("archived") else f"Wrote {what}."
    return line


def edit_done(state: Any, ops: Iterable, results: list[dict]) -> list[dict]:
    """What each applied edit op did (``ops`` and ``results`` pair up, in order),
    kept in :data:`TURN_DONE_KEY` for :func:`edit_headline`; the posts it touched
    become the next turn's "it"."""
    done = []
    for op, result in zip(ops, results):
        if not result.get("success") or not result.get("post_id"):
            continue
        if result.get("kind") == "created":
            done.append({"kind": "translated", "post_id": result["post_id"], "source_id": op.post_id,
                         "language": str(getattr(op, "target_language", "") or "")})
        elif result.get("kind") == "updated":
            # The planner's note is written before the writer runs ("longer post" for a post that
            # went 268 -> 262): a length the user asked for is said as the real numbers.
            # A length ask is said in code's words alone, and a network's version is named.
            change = asked_change(result, _note(getattr(op, "change_note", "")))
            # A shape the user named that the text misses is said as it is, never claimed.
            change = shape_change(result, change)
            done.append({"kind": "updated", "post_id": op.post_id, "change": change})
    remember_acted(state, [entry["source_id"] if entry["kind"] == "translated" else entry["post_id"]
                           for entry in done])
    state[TURN_DONE_KEY] = done
    return done


def thread_done(state: Any, operations: Iterable, ok_by_post: dict, failed: int) -> list[dict]:
    """What a thread turn did, per thread: its ops' actions when every op applied
    (else only that it changed)."""
    from app.services.networks.base import duration_label

    ops = [op for op in operations if op.post_id in ok_by_post]
    done = []
    for post_id in ok_by_post:
        mine = [op for op in ops if op.post_id == post_id] if not failed else []
        parts = []
        added = sum(1 for op in mine if op.action == "add")
        edited = sorted({op.index for op in mine if op.action == "edit" and op.index > 0})
        removed = sum(1 for op in mine if op.action == "remove")
        if added:
            parts.append("added a part" if added == 1 else f"added {added} parts")
        if edited:
            parts.append(f"rewrote part {edited[0]}" if len(edited) == 1
                         else f"rewrote parts {', '.join(map(str, edited))}")
        for op in mine:
            if op.action == "add" and op.delay_seconds:
                parts.append(f"new part waits {duration_label(op.delay_seconds)} after the previous part")
            elif op.action == "delay":
                parts.append(f"part {op.index} waits {duration_label(op.delay_seconds)} after the previous part"
                             if op.delay_seconds else f"cleared part {op.index}'s wait")
        if removed:
            parts.append("removed a part" if removed == 1 else f"removed {removed} parts")
        if any(op.action == "reorder" for op in mine):
            parts.append("reordered the parts")
        done.append({"kind": "updated", "post_id": post_id, "change": ", ".join(parts)})
    remember_acted(state, list(ok_by_post))
    state[TURN_DONE_KEY] = done
    return done


def edit_headline(state: Any, done: Optional[list[dict]] = None) -> str:
    """One sentence per post changed: "Updated post 2: shorter hook." ·
    "Added a Ukrainian version of post 2 as post 5." ('' with no entry).
    ``done``: this turn's entries, else :data:`TURN_DONE_KEY`'s. A post whose edit lost to a
    save made elsewhere (:data:`TURN_LOST_KEY`) has no line: the reply's conflict note is its
    line."""
    done = done if done is not None else (state.get(TURN_DONE_KEY) or [])
    lost = {str(pid) for pid in state.get(TURN_LOST_KEY) or []}
    board = merged_board(state)
    lines = []
    for entry in done:
        n = board_number(board, entry.get("post_id"))
        if n is None or (entry.get("kind") != "translated" and str(entry.get("post_id")) in lost):
            continue
        if entry.get("kind") == "translated":
            source = board_number(board, entry.get("source_id"))
            language = str(entry.get("language") or "").strip()
            article = "an" if language[:1].lower() in "aeio" else "a"  # an English, a Ukrainian
            version = f"{article} {language} version" if language else "a translated version"
            of = f" of post {source}" if source else ""
            lines.append(f"Added {version}{of} as post {n}.")
        else:
            # Sized where it is written (edit_done cuts the planner's note, code's own words are
            # short): a second cut here ended "X, not the Y asked for" mid-phrase.
            change = _note(entry.get("change"), limit=None)
            lines.append(f"Updated post {n}: {change}." if change else f"Updated post {n}.")
    return " ".join(dict.fromkeys(lines))


def lost_all(state: Any) -> bool:
    """Whether every post this turn's edit updated lost it to a save made elsewhere (:data:`TURN_LOST_KEY`):
    the reply says no "Updated!", its conflict notes are the whole of it."""
    lost = {str(pid) for pid in state.get(TURN_LOST_KEY) or []}
    done = state.get(TURN_DONE_KEY) or []
    return bool(lost) and all(e.get("kind") != "translated" and str(e.get("post_id")) in lost for e in done)


__all__ = [
    "board_number",
    "create_headline",
    "edit_done",
    "edit_headline",
    "edited_posts",
    "lost_all",
    "merged_board",
    "thread_done",
]
