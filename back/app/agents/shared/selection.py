"""Which board posts of a chat the user selected.

Stored as two state keys, one of them always empty: one post selected is ``selected_post_id`` (every reader of
a single selection keeps working), two or more are ``selected_post_ids`` with ``selected_post_id`` None — "the
first of two" is never taken: code would narrow an act to one post silently, and a Recreate of no single post
replaces the whole board (``pipeline.authorization.wipe_authorized``). Every write goes through
:func:`selection_delta`, which clears the other key.

* :func:`selected_ids` — the selected posts still live on the board, in board order.
* :func:`drop_from_selection` — posts that left the board leave the selection.
* :func:`growth_reset_delta` — a one-post board's selection (hidden: such a board shows no checkbox) goes when
  the board grows to several, unless the post selected is one the change itself brought (a post the chat's
  words opened onto the board: the user named it).
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

SELECTED_ID_KEY = "selected_post_id"
SELECTED_IDS_KEY = "selected_post_ids"
#: Set when the one selected post was archived during a turn: a single replacement takes its place
#: (``agent_runner``'s merge, ``agent_v2.executor.barrier``, ``agent_run_rescue``).
REPLACE_PENDING_KEY = "_selection_replace_pending"


def stored_ids(state: Any) -> list[str]:
    """The selection as stored, live or not, without repeats. A set ``selected_post_id`` is the selection
    whatever the list holds: a writer that names one post (a chat's first post, a post opened by the chat's
    words) selects that post alone."""
    one = state.get(SELECTED_ID_KEY)
    if one:
        return [str(one)]
    many = state.get(SELECTED_IDS_KEY) or []
    out: list[str] = []
    for raw in many if isinstance(many, (list, tuple)) else []:
        value = str(raw or "")
        if value and value not in out:
            out.append(value)
    return out


def board_ids(posts: Any) -> list[str]:
    return [str(p.get("id")) for p in posts or [] if isinstance(p, dict) and p.get("id")]


def selected_ids(state: Any, posts: Any = None) -> list[str]:
    """The selected posts on the board (``posts``, else the state's), in board order."""
    stored = set(stored_ids(state))
    if not stored:
        return []
    return [i for i in board_ids(state.get("posts") if posts is None else posts) if i in stored]


def selection_delta(ids: Iterable[Any]) -> dict:
    """The state write for selecting ``ids``: one id the single key, several the list, none clears both."""
    wanted = list(dict.fromkeys(str(i) for i in ids if i))
    if len(wanted) == 1:
        return {SELECTED_ID_KEY: wanted[0], SELECTED_IDS_KEY: []}
    return {SELECTED_ID_KEY: None, SELECTED_IDS_KEY: wanted}


def set_selection(state: Any, ids: Iterable[Any]) -> None:
    for key, value in selection_delta(ids).items():
        state[key] = value


def without_delta(state: Any, gone: Iterable[Any]) -> Optional[dict]:
    """The selection write once ``gone`` left the board (one left: the single key again), None when no selected
    post went."""
    gone_ids = {str(i) for i in gone if i}
    stored = stored_ids(state)
    if not gone_ids & set(stored):
        return None
    return selection_delta(i for i in stored if i not in gone_ids)


def drop_from_selection(state: Any, gone: Iterable[Any], *, replace: bool = True) -> bool:
    """Take ``gone`` out of the selection on ``state``; whether a selected post went. With ``replace``, the one
    selected post going marks :data:`REPLACE_PENDING_KEY` (its single replacement this turn takes its place);
    one of several never does: a replacement of several is new posts, none selected."""
    single = bool(state.get(SELECTED_ID_KEY)) and not state.get(SELECTED_IDS_KEY)
    delta = without_delta(state, gone)
    if delta is None:
        return False
    for key, value in delta.items():
        state[key] = value
    if replace and single and not delta[SELECTED_ID_KEY]:
        state[REPLACE_PENDING_KEY] = True
    return True


def growth_reset_delta(state: Any, before_posts: Any, after_posts: Any, selection: Optional[list[str]] = None) -> dict:
    """The write clearing a hidden selection when the board grew from at most one post to several; {} otherwise.
    ``selection``: the selection as the change leaves it (default: ``state``'s). A selected post that was not on
    the board before (one the chat's words opened, or a single replacement) is the user's pick and stays."""
    before, after = board_ids(before_posts), board_ids(after_posts)
    if not (len(before) <= 1 < len(after)):
        return {}
    chosen = stored_ids(state) if selection is None else [str(i) for i in selection if i]
    if not chosen or any(i not in before for i in chosen):
        return {}
    return selection_delta([])


__all__ = [
    "REPLACE_PENDING_KEY", "SELECTED_IDS_KEY", "SELECTED_ID_KEY", "board_ids", "drop_from_selection",
    "growth_reset_delta", "selected_ids", "selection_delta", "set_selection", "stored_ids", "without_delta",
]
