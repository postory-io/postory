"""One part of a post as the assistant's whole job: ``edit_part`` (the composer's part picker).

The user picks what the assistant works on: every part, or one of them — a thread's
post, a comment under the post. With one picked, every guard, cap and reply of
``assistant_parts`` runs on that part alone (``input_parts``); the rest reach the model
as context only. Code, not the model, puts the answer back between its neighbours
(:func:`whole_copy`), so a part the user did not pick is never changed.

A parts answer also says which earlier part each new one comes from
(:func:`part_sources`): the composer keeps a part's media, wait and id by it. Matched by
position alone, a split post handed its comment's wait to its own second piece.
"""

from __future__ import annotations

from app.schemas.assistant import MAX_PARTS, AssistantEditRequest

SCOPE_SYSTEM = (
    "When the user works on one part only, `parts` holds that part's new text alone: the "
    "other parts are context, never return or change them."
)


def scope_block(req: AssistantEditRequest) -> str:
    """The whole post as context, and the one part the edit is about."""
    n, parts = req.edit_part, req.parts or []
    others = "\n".join(
        f'<context n="{i}">\n{text}\n</context>' for i, text in enumerate(parts, 1) if i != n
    )
    return (
        f"The post has {len(parts)} parts: part 1 is the post, each later one goes out after it as "
        "the thread's next post or as a comment under it. The user works on part "
        f"{n} only. The other parts, for context:\n{others}\n\n"
        f'Part {n}, the one to edit:\n<part n="{n}">\n{parts[n - 1]}\n</part>'
    )


def clean_result(req: AssistantEditRequest, result: object) -> object:
    """The model's answer for the picked part alone: a context part it handed back is
    dropped, and a one-tap command other than Make a thread answers in one part."""
    if req.edit_part is None or not isinstance(result, dict) or not isinstance(result.get("parts"), list):
        return result
    parts = [p.strip() for p in result["parts"] if isinstance(p, str) and p.strip()]
    if len(parts) > 1:
        context = {p.strip() for i, p in enumerate(req.parts or [], 1) if i != req.edit_part}
        parts = [p for p in parts if p not in context]
    if len(parts) > 1 and req.action != "thread" and not req.instruction_typed:
        parts = ["\n\n".join(parts)]
    return {**result, "parts": parts}


def keep_blank_places(new_parts: list[str] | None, before: list[str]) -> list[str] | None:
    """A part with no text (a picture alone) keeps its place: the model returns the
    written parts, and without it every later text moved onto the part before it."""
    written = [bool(p.strip()) for p in before]
    if new_parts is None or all(written) or len(new_parts) != sum(written):
        return new_parts
    texts = iter(new_parts)
    return [next(texts) if has_text else "" for has_text in written]


def part_sources(before: list[str], after: list[str]) -> list[int | None]:
    """For each part of ``after``, the 1-based part of ``before`` it comes from: the one
    with the same text, else the next one left; None for a part that is new."""
    old = [p.strip() for p in before]
    left = list(range(len(old)))
    sources: list[int | None] = [None] * len(after)
    for i, text in enumerate(p.strip() for p in after):
        same = [k for k in left if old[k] == text]
        if same:
            match = i if i in same else same[0]
            sources[i] = match + 1
            left.remove(match)
    for i, source in enumerate(sources):
        if source is None and left:
            sources[i] = left.pop(0) + 1
    return sources


def fitted_sources(before: list[str], new_parts: list[str], pieces: list[int]) -> list[int | None]:
    """:func:`part_sources` of ``new_parts`` once each was split to fit into ``pieces[i]``
    parts: the first piece is the part, the rest are new."""
    out: list[int | None] = []
    for source, count in zip(part_sources(before, new_parts), pieces):
        out += [source, *[None] * (count - 1)]
    return out


def has_room(req: AssistantEditRequest, new_parts: list[str]) -> bool:
    """Whether the copy stays within the part maximum with the picked part answered so."""
    return req.edit_part is None or len(req.parts or []) - 1 + len(new_parts) <= MAX_PARTS


def whole_copy(
    req: AssistantEditRequest, new_parts: list[str], over: list[int], sources: list[int | None],
) -> tuple[list[str], list[int], list[int | None]]:
    """``(parts, over, sources)`` of the whole copy: the picked part's answer between its
    neighbours, each as the user wrote it. Unchanged when no part was picked."""
    if req.edit_part is None:
        return new_parts, over, sources
    at, parts = req.edit_part - 1, req.parts or []
    return (
        [*parts[:at], *new_parts, *parts[at + 1:]],
        [at + i for i in over],
        [*range(1, at + 1), *[None if s is None else at + 1 for s in sources],
         *range(at + 2, len(parts) + 1)],
    )
