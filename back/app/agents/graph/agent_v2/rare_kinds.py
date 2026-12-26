"""``apply_actions``' rare kinds, their fields on demand.

Every chat_agent call carries the batch's schema, and a new chat's first call had grown to 22k tokens. So the kinds
few chats use are listed by name and one line (:data:`RARE`), and ``manage`` by its post ops alone; a chat gets a
kind's whole schema once it needs it: by the settings read the prompt asks for before such a change
(:data:`PART_KINDS`), or by naming the kind in a call, which runs nothing and answers that its fields are there now
(``apply_tool``). Loaded, it stays for the chat (:data:`LOADED_KEY`), as a connector does.

The fields come as the tool's own declaration, never as text in a result: the model fills a declared field far more
surely. Nothing here decides by words: a kind and an op are the batch's own fields.
"""

from __future__ import annotations

import copy
import logging
from functools import lru_cache
from typing import Any, Iterable

from app.agents.graph.agent_v2.actions import MANAGE_POSTS, batch_schema
from app.agents.graph.agent_v2.edition_kinds import NOT_OFFERED

logger = logging.getLogger(__name__)

#: The kinds loaded in this chat (session state).
LOADED_KEY = "_v2_loaded_kinds"

#: kind -> when it is the one to take; what its fields are is ``actions.py``'s, once loaded.
RARE: dict[str, str] = {
    "posting_times": "an account's weekly posting times, on/off, its finisher (a closing part after every thread)",
    "repeat": "a scheduled post repeated, or its repeat stopped",
    "auto_plug": "a reply or repost under a post once it gets enough likes",
    "choice": "a new choice of an account's own setting made on its network (a new board)",
    "library": "their media library: folders, files moved or described, auto-delete days, chat photos or a "
               "connector's files saved to it",
    "share": "a post's preview or client approval link and its status; this chat public or private",
    "published": "a post that went out: a comment added under it now or later (or stopped), its text edited, or deleted",
    "feed": "an RSS feed followed, changed, checked or dropped",
    "label": "a post label made, renamed, recoloured or deleted",
    "set": "a Set (saved accounts and setup) made, changed, saved from a post or deleted",
    "notifications": "their Postory emails and Telegram alerts",
    "renewal": "a plan or storage renewal cancelled or resumed",
    "support": "a message to the Postory team",
    "audio": "a song or other audio of Media taken into this chat as it is, or edited: trimmed, a part cut out, "
             "joined, repeated to a length, faded, made an MP3 (laid on a video: video edit_parts)",
    "backdrop": "a photo or screenshot put as it is on a background (their brand one, a ready-made or a new one) with "
                "margins, rounded corners and a shadow; those changed, or the background taken off",
    "data": "an account's data (X, Threads, Bluesky): its latest posts and numbers fetched or the fetch stopped, its "
            "writing profile rebuilt, automatic updates on or off",
}
RARE = {kind: said for kind, said in RARE.items() if kind not in NOT_OFFERED}
#: ``manage``'s ops on posts, listed always; every other op but these waits for its fields.
MANAGE = "manage"
MANAGE_OPEN_OPS = frozenset({"save_draft", "archive", "restore", "open", "undo", "delete_forever", "disconnect",
                              "set_default_model"})
_MANAGE_OPEN_FIELDS = ("kind", "op", "targets", "model_kind", "model")
_MANAGE_MORE = (" disconnect: only the user disconnects an account: the code answers with the link. The other ops "
                "change their own settings: send the op alone first, its fields come back for your next call.")
_NOTE = ("Kinds whose fields are not listed yet. Send the kind alone: nothing runs, its fields come back, then call "
         "again with every action of the turn. ")

#: ``get_my_settings``' parts read for a change -> the kinds they load. Not ``elements`` and ``media``: mostly read to
#: put a saved image on a post or in a picture; nor ``renewals``: the read behind every question on the plan and its
#: credits, and a load makes the call after it cache nothing (usually no change is asked).
PART_KINDS: dict[str, str] = {
    "": MANAGE, "account": MANAGE, "posting_times": "posting_times", "feeds": "feed", "labels": "label",
    "sets": "set", "notifications": "notifications",
}
PART_KINDS = {part: kind for part, kind in PART_KINDS.items() if kind not in NOT_OFFERED}


def loaded_kinds(state: Any) -> frozenset[str]:
    kept = state.get(LOADED_KEY) if state is not None else None
    return frozenset(k for k in kept if k == MANAGE or k in RARE) if isinstance(kept, (list, tuple)) else frozenset()


def load_kinds(state: Any, kinds: Iterable[str]) -> list[str]:
    """``kinds`` loaded for the chat; the ones that were not yet, in order."""
    have = loaded_kinds(state)
    new = [k for k in dict.fromkeys(kinds) if k not in have]
    if new:
        state[LOADED_KEY] = sorted({*have, *new})
        logger.info("[TOOL:apply_actions] fields loaded: %s", new)
    return new


def needed_kinds(actions: Any) -> list[str]:
    """The kinds a raw batch names whose fields are on demand."""
    out = []
    for action in actions if isinstance(actions, list) else []:
        kind = action.get("kind") if isinstance(action, dict) else None
        if kind in RARE or (kind == MANAGE and action.get("op") not in MANAGE_OPEN_OPS):
            out.append(kind)
    return out


def _kind(option: dict) -> str:
    return option["properties"]["kind"]["enum"][0]


@lru_cache(maxsize=64)
def _schema(loaded: frozenset[str]) -> dict:
    full = batch_schema()
    options = {_kind(o): o for o in full["items"]["anyOf"]}
    manage = options.pop(MANAGE)
    if MANAGE not in loaded:
        manage = {**manage, "description": MANAGE_POSTS + _MANAGE_MORE,
                  "properties": {k: v for k, v in manage["properties"].items() if k in _MANAGE_OPEN_FIELDS}}
    # What a load adds goes last: the declarations before it stay the prefix the provider has cached.
    listed = [o for k, o in options.items() if k not in RARE] + [manage] + [options[k] for k in RARE if k in loaded]
    left = [k for k in RARE if k not in loaded]
    if left:
        listed.append({"type": "object", "description": _NOTE + "; ".join(f"{k}: {RARE[k]}" for k in left) + ".",
                       "properties": {"kind": {"type": "string", "enum": left}}, "required": ["kind"]})
    return {**full, "items": {**full["items"], "anyOf": listed}}


def schema_for(loaded: frozenset[str] = frozenset()) -> dict:
    """``actions``' schema as a chat with ``loaded`` kinds gets it."""
    return copy.deepcopy(_schema(loaded))


__all__ = ["LOADED_KEY", "MANAGE", "MANAGE_OPEN_OPS", "PART_KINDS", "RARE", "load_kinds", "loaded_kinds",
           "needed_kinds", "schema_for"]
