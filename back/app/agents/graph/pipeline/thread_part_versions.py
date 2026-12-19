"""A thread edit that only moves words between parts carries each network's adapted version with it.

A post for several accounts holds an adapted version per extra network (``versions.py``, ``parts_override``), and
every thread edit re-adapted them all from the shared thread (``edit_versions.refresh_edited_versions``): a writer
call and a charge per version, with the turn's request beside it — so "move part 2 to the end" was applied once to
the shared thread and again by each version writer to the moved text, and Threads and Facebook came back in the order
from before the move, charged. An edit that adds no wording of its own — a reorder, a removed part,
an added part with its text, a merge — now carries each stored adapted version through the same part mapping the
apply recorded (``thread_part_media.PART_ORIGIN_KEY``): a removed part leaves it, a moved part moves, a merged part
joins that version's parts, a new part takes the shared text. No writer, no charge. Where the mapping cannot apply
(the version's part count is not the thread's, a part reworded with no way to carry it) the adapted version is
dropped and the account takes the shared text. A part over a network's limit sends the post to today's re-adapt.
The user's own versions (``edit_versions.kept_versions``) stay as stored, as an edit of the shared text leaves them.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())


def _merged(old: list[str], source: int, removed: set[int], text: str) -> Optional[list[int]]:
    """The 1-based run of old parts (``source`` and parts this edit removed beside it, in order) whose words joined
    are ``text`` — a merge; None for any other edit."""
    want = _norm(text)
    for start in range(1, source + 1):
        for end in range(source, len(old) + 1):
            run = list(range(start, end + 1))
            if len(run) < 2 or any(i != source and i not in removed for i in run):
                continue
            if _norm(" ".join(old[i - 1] for i in run)) == want:
                return run
    return None


def carried_parts(old: list[str], new: list[str], origin: list[Optional[int]],
                  version: list[str]) -> Optional[list[str]]:
    """A version's parts after the thread went from ``old`` to ``new`` (``origin``: each new part's old 1-based
    part, None for an added one); None when the mapping cannot apply to it."""
    if len(version) != len(old) or len(origin) != len(new):
        return None
    removed = set(range(1, len(old) + 1)) - {o for o in origin if o}
    out: list[str] = []
    for text, source in zip(new, origin):
        if source is None:
            out.append(text)  # an added part: the shared text
        elif _norm(text) == _norm(old[source - 1]):
            out.append(version[source - 1])  # kept or moved as it was
        elif (run := _merged(old, source, removed, text)) is not None:
            out.append("\n\n".join(version[i - 1] for i in run))
        elif _norm(version[source - 1]) == _norm(old[source - 1]):
            out.append(text)  # this version held the shared part as it was: it takes the new one
        else:
            return None
    return out


def _carry(state: Any, post: dict, old: list[str], origin: list) -> Optional[tuple[dict, list[str]]]:
    """``(per_connection_settings, notes)`` for ``post`` with its adapted versions carried; None: re-adapt it."""
    from app.agents.graph.pipeline.edit_versions import kept_line, kept_versions, main_splits
    from app.agents.graph.pipeline.post_accounts import post_accounts
    from app.agents.graph.pipeline.versions import account_profile
    from app.agents.tools.post_core import current_parts
    from app.services.post_length import post_length
    from app.services.post_variants import PARTS_OVERRIDE_KEY, merge_parts_overrides, takes_parts
    from app.services.sessions.part_split import split_to_fit

    new = [str(p) for p in current_parts(post)]
    accounts = [a for i, a in enumerate(post_accounts(state, post)) if i == 0 or a[1]]
    settings = post.get("per_connection_settings") or {}
    if len(accounts) < 2:
        return dict(settings), []
    splits = main_splits(old, post, accounts)
    keep, kept = kept_versions(post, post, accounts, (), splits)
    overrides: dict[str, Optional[list[str]]] = {}
    for index, (account_id, platform, context) in enumerate(accounts):
        aid = str(account_id)
        if aid in splits and (profile := account_profile(platform, context)) is not None:
            overrides[aid] = split_to_fit(new, profile.limit, profile.platform)  # the shared text, split again
            continue
        if index == 0 or aid in keep:
            continue  # the user's own version stays as stored
        version = (settings.get(aid) or {}).get(PARTS_OVERRIDE_KEY)
        parts = carried_parts(old, new, origin, [str(p) for p in version]) if version else None
        profile = account_profile(platform, context)
        sent = (parts or new) if takes_parts(platform) else (parts or new)[:1]
        if profile is not None and any(post_length(platform, p) > profile.limit for p in sent):
            return None  # over that network's limit: written again for it
        if version:
            overrides[aid] = parts
    return merge_parts_overrides(settings, overrides, canonical_parts=new), [kept_line(state, kept)]


async def carry_versions(state: Any, before: dict[str, list[str]], rewrites: bool) -> tuple[set[str], list[str]]:
    """The posts whose versions this apply carried (module docstring) — ``refresh_edited_versions`` skips them — and
    the reply's notes. ``before``: each board post's parts before the apply; ``rewrites``: the plan rewords."""
    from app.agents.graph.pipeline.thread_kept_words import THEIR_PARTS_KEY
    from app.agents.graph.pipeline.thread_part_media import PART_ORIGIN_KEY

    origins = state.get(PART_ORIGIN_KEY)
    if rewrites or not isinstance(origins, dict) or not origins:
        return set(), []
    theirs = state.get(THEIR_PARTS_KEY) or {}
    jobs = [p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) in origins
            and str(p.get("id")) in before and not theirs.get(str(p.get("id")))]
    done: dict[str, dict] = {}
    notes: list[str] = []
    for post in jobs:
        pid = str(post.get("id"))
        try:
            result = await asyncio.to_thread(_carry, state, post, before[pid], list(origins[pid]))
        except Exception:
            logger.error("[GRAPH:versions] versions of %s not carried; re-adapted", pid, exc_info=True)
            continue
        if result is None:
            continue
        done[pid], lines = result
        notes += [line for line in lines if line]
    if done:
        state["posts"] = [{**p, "per_connection_settings": done[str(p.get("id"))]}
                          if isinstance(p, dict) and str(p.get("id")) in done else p for p in state.get("posts") or []]
    logger.info("[GRAPH:versions] thread edit carried the versions of %s (no writer, no charge)", sorted(done))
    return set(done), list(dict.fromkeys(notes))


__all__ = ["carried_parts", "carry_versions"]
