"""A one-piece edit of the shared text, made in an adapted version of it too.

A keep edit (``edit_versions.KEEP_EDIT_KEY``) changed one word of the shared post and a writer adapted every adapted
version again from the shared text, the version it replaced unseen: an X thread of 2 parts came back one post. Such a
version now keeps its parts and every word the change does not touch:

1. :func:`spliced` — the changed spans, read by code from the post before and after (a diff of whole words, no reading
   of them), each found exactly once in the version, are replaced there by code: free, no writer. One word alone also
   needs a neighbour it has in the post, so a common word used elsewhere in the version is never taken for it.
2. :func:`edit_version` — else the writer gets the version itself with the change to make, charged as a version. One
   of another part count, or that lost more words than the change explains, is refused; the stored version then ships
   with a note. One past the network's limit is adapted again from the post, as before.
"""

from __future__ import annotations

import logging
import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Iterable, Mapping, Optional

from app.agents.graph.pipeline.kept_words import missing_words
from app.agents.shared.networks import network_name
from app.services.post_length import counting_note, post_length

if TYPE_CHECKING:
    from app.agents.graph.pipeline.versions import Target

logger = logging.getLogger(__name__)

_TOKEN = re.compile(r"\w+|[^\w\s]")
#: A change wider than this many words and marks is no piece: the writer makes it.
MAX_SPAN = 400
MAX_ATTEMPTS = 2

Span = tuple[int, int]
#: (the changed words as they stood, their neighbours before and after, the text in their place).
Change = tuple[list[str], Optional[str], Optional[str], str]


def _tokens(text: str) -> tuple[list[str], list[Span]]:
    found = list(_TOKEN.finditer(text))
    return [m.group() for m in found], [m.span() for m in found]


def changes(before: str, after: str) -> Optional[list[Change]]:
    """The spans an edit changed, each with its neighbours; a pure insert or delete is taken with both neighbours
    (an insert at the post's edge has one: None). None when it is too wide, or no words changed."""
    old, _ = _tokens(before)
    new, at = _tokens(after)
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    mid_old, mid_new = old[head:len(old) - tail], new[head:len(new) - tail]
    if not (mid_old or mid_new) or max(len(mid_old), len(mid_new)) > MAX_SPAN:
        return None
    out: list[Change] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, mid_old, mid_new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        i1, i2, j1, j2 = i1 + head, i2 + head, j1 + head, j2 + head
        if tag != "replace":
            if i1 == 0 or j1 == 0 or i2 == len(old) or j2 == len(new):
                return None
            i1, i2, j1, j2 = i1 - 1, i2 + 1, j1 - 1, j2 + 1
        out.append((old[i1:i2], old[i1 - 1] if i1 else None, old[i2] if i2 < len(old) else None,
                    after[at[j1][0]:at[j2 - 1][1]]))
    return out


def _runs(tokens: list[str], run: list[str]) -> list[int]:
    return [i for i in range(len(tokens) - len(run) + 1) if tokens[i:i + len(run)] == run]


def spliced(before: str, after: str, version: list[str]) -> Optional[list[str]]:
    """``version``'s parts with the edit's change made by code (module docstring); None when code cannot place it."""
    edits = changes(before, after)
    if edits is None:
        return None
    parts = [(text, *_tokens(text)) for text in version]
    places: list[tuple[int, int, int, str]] = []
    for old, left, right, text in edits:
        found = [(n, i) for n, (_t, tokens, _s) in enumerate(parts) for i in _runs(tokens, old)]
        if len(found) != 1 or len(_runs(_tokens(before)[0], old)) != 1:
            return None
        n, i = found[0]
        _text, tokens, spans = parts[n]
        end = i + len(old)
        if len(old) == 1 and not ((i and tokens[i - 1] == left) or (end < len(tokens) and tokens[end] == right)):
            return None
        places.append((n, spans[i][0], spans[end - 1][1], text))
    out = list(version)
    last: dict[int, int] = {}
    for n, start, end, text in sorted(places, reverse=True):
        if end > last.get(n, len(out[n])):
            return None  # two changes meet there
        last[n] = start
        out[n] = out[n][:start] + text + out[n][end:]
    return out


def edit_brief(target: "Target", version: list[str], before: str, after: str, language: Optional[str]) -> str:
    """The writer's brief: the version itself, and the change made to the post it was adapted from."""
    label, limit = network_name(target.profile.platform), _limit(target)
    shape = (f"Return its {len(version)} parts in `parts`, in order: exactly {len(version)}, never joined, split, "
             "dropped or added." if len(version) > 1 else "One post: return `parts` null.")
    numbered = "\n\n".join(f"[Part {n}] {p}" for n, p in enumerate(version, 1)) if len(version) > 1 else version[0]
    return "\n".join([
        f"Below is the {label} version of a post. One piece of the post changed: make the same change in this version.",
        "", f"## The {label} version — the text to change", numbered,
        "", "## The post before the change", before,
        "", "## The post after it", after,
        "", "## Rules",
        "- Change only what carries that piece here. Every other word, line break, link, hashtag and mention of the "
        f"{label} version stays exactly as it is, even where the post says it otherwise: never adapt, shorten, polish or "
        "reorder it.",
        f"- {shape}",
        f"- Each part at most {limit} characters. {counting_note(target.profile.platform)}",
        *([f"- Write it in {language}."] if language else []),
        "- Where this version holds nothing the change touches, return it unchanged.",
    ])


def _limit(target: "Target") -> int:
    return min(target.profile.limit, target.format_limit or target.profile.limit)


def fits(target: "Target", parts: Iterable[str]) -> bool:
    return all(post_length(target.profile.platform, p) <= _limit(target) for p in parts)


async def edit_version(
    target: "Target", version: list[str], before: str, after: str, language: Optional[str],
    write: Callable[[str, str, Any], Awaitable[Any]], run_id: str, parts_of: Callable[[Any], list[str]],
) -> tuple[Optional[list[str]], Optional[str], bool]:
    """(parts, note, adapted) with the change made in ``version`` by the writer; parts None: past the network's
    limit (the caller adapts the post again). A refused or unchanged result ships ``version``, free, said."""
    brief = edit_brief(target, version, before, after, language)
    # The change's own words may go, and a few around them (an agreement, an article): no more.
    allowed = 2 * len(missing_words(before, [after])) + 5
    feedback, over = "", False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            parts = parts_of(await write(brief + feedback, f"{run_id}-try{attempt}", target))
        except Exception:
            # Provider error strings never reach the chat: logged only.
            logger.exception("[GRAPH:versions] %s piece edit failed (attempt %d)", target.profile.platform, attempt)
            parts = []
        over = False
        if len(parts) != len(version):
            feedback = f"Return exactly {len(version)} part(s); you returned {len(parts)}."
        elif len(missing_words("\n".join(version), parts)) > allowed:
            feedback = "You changed words the change does not touch. Copy every other word of the version exactly."
        elif not fits(target, parts):
            over, feedback = True, f"Too long: each part must be at most {_limit(target)} characters."
        elif [p.split() for p in parts] == [p.split() for p in version]:
            break  # it holds nothing the change touches
        else:
            return parts, None, True
        feedback = f"\n\n## PREVIOUS ATTEMPT REJECTED\n{feedback}"
    if over:
        return None, None, False
    logger.info("[GRAPH:versions] %s version kept as stored: the change was not made there", target.profile.platform)
    return version, f"The {network_name(target.profile.platform)} version stays as it was: I didn't make this change in it.", False


def piece_versions(before: Mapping[str, Any], edited: Mapping[str, Any], accounts: list, skip: Iterable[str],
                   format_limit: Optional[int] = None) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """After a keep edit, ``({account id: its adapted version with the change made by code}, {account id: the adapted
    version the writer changes})`` for the extra accounts not in ``skip`` (kept, or following the shared text). One
    over its network's limit (or the post format's) once changed is in neither: it is adapted again."""
    from app.agents.graph.pipeline.network_edit import _own, _shared
    from app.agents.graph.pipeline.versions import account_profile

    old, new, skipped = _shared(dict(before)), _shared(dict(edited)), {str(i) for i in skip}
    made: dict[str, list[str]] = {}
    stored: dict[str, list[str]] = {}
    if len(old) != 1 or len(new) != 1:
        return made, stored
    main = account_profile(accounts[0][1], accounts[0][2])
    for account_id, platform, context in accounts[1:]:
        aid, profile = str(account_id), account_profile(platform, context)
        own = _own(dict(edited), aid)
        if aid in skipped or profile is None or profile == main or not own or own != _own(dict(before), aid):
            continue
        parts = spliced(old[0], new[0], own)
        if parts is None:
            stored[aid] = own
        elif all(post_length(profile.platform, p) <= min(profile.limit, format_limit or profile.limit) for p in parts):
            made[aid] = parts
    return made, stored


__all__ = ["changes", "edit_brief", "edit_version", "fits", "piece_versions", "spliced"]
