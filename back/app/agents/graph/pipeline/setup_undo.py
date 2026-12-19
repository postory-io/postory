"""The turn's setup undo record: what each setup op of this turn changed, to undo.

A setup change (accounts, which text an account uses, network settings) writes no History copy, so
``post_undo.turn_change`` cannot find it. Each successful setup op records the post's setup fields
as they were before this turn's first setup change of it, and the deliveries it cancelled::

    state["_turn_setup_undo"] = [
        {"post_id": <board post id>,
         "before": {"social_connection_id", "accounts_cleared", "accounts_set", "per_connection_settings",
                    and, when the post has them, "own_versions" and the main account's legacy settings},
         "cancelled": [{"connection_id": <id>, "scheduled_at": <iso or None>, "mode": "auto" | "reminder",
                        "scheduled_post_id": <the cancelled delivery's id>}],
         "chat": True},   # a record from before: moved by the chat's old account set, no receipt card
    ]

One entry per board post, its ``before`` the earliest of the turn (a second op on the post keeps it;
its cancels add on). The runner folds it into ``_last_change`` at the turn's end
(``post_undo.change_delta``) and clears it; ``manage_undo`` restores it (``setup_restore``); this module
only records. :func:`start_turn` clears it (called where the turn's setup ops start:
``schedule_ops.run_plan``, and the undo's own restore). Writers: ``schedule_setup_ops``, the settings op (S3).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable, Mapping

TURN_SETUP_UNDO_KEY = "_turn_setup_undo"
#: The board post's setup fields, as the undo restores them whole.
SETUP_FIELDS = ("social_connection_id", "accounts_cleared", "accounts_set", "per_connection_settings")
#: Setup fields recorded only when the post has them (absent: the undo takes them off again):
#: the accounts holding the user's own version (``post_updates.OWN_VERSIONS_KEY``)
#: and the main account's settings the card also keeps on the post itself (``card_edit``).
OPTIONAL_SETUP_FIELDS = ("own_versions", "topic_tag", "community_id", "share_with_followers", "is_ghost")


def start_turn(state: Any) -> None:
    """A new turn records from nothing."""
    state[TURN_SETUP_UNDO_KEY] = []


def setup_before(post: Mapping[str, Any]) -> dict:
    """The setup fields of ``post`` (a board post dict), copied; a missing field as None, an optional
    one (:data:`OPTIONAL_SETUP_FIELDS`) only when the post has it."""
    return {**{key: deepcopy(post.get(key)) for key in SETUP_FIELDS},
            **{key: deepcopy(post[key]) for key in OPTIONAL_SETUP_FIELDS if key in post}}


def record_setup_undo(state: Any, post_id: str, before_post: Mapping[str, Any],
                      cancelled: Iterable[Mapping[str, Any]] = (), *, chat: bool = False) -> None:
    """Record one successful setup change of board post ``post_id``: ``before_post`` is the post as
    it was before it (``card_change.CardChange.before``), ``cancelled`` the deliveries it cancelled
    (``{"connection_id", "scheduled_at", "mode", "scheduled_post_id"}``: the undo re-arms each in its own mode
    a record written before has none and is re-armed ``auto``, as it was then — and puts the new
    delivery on the receipts that named the cancelled one, ``setup_restore.rebind_receipts``; a record from
    before has no ``scheduled_post_id`` and rebinds none). ``chat``: the undo of a record from before
    whose post the chat's old account set moved keeps that mark; a change of the post alone clears it."""
    rows = [dict(r) for r in state.get(TURN_SETUP_UNDO_KEY) or [] if isinstance(r, Mapping)]
    gone = [{"connection_id": str(c.get("connection_id")), "scheduled_at": c.get("scheduled_at"),
             "mode": c.get("mode") or "auto",
             **({"scheduled_post_id": str(c["scheduled_post_id"])} if c.get("scheduled_post_id") else {})}
            for c in cancelled if c.get("connection_id")]
    entry = next((r for r in rows if str(r.get("post_id")) == str(post_id)), None)
    if entry is None:
        rows.append({"post_id": str(post_id), "before": setup_before(before_post), "cancelled": gone,
                     **({"chat": True} if chat else {})})
    else:
        entry["cancelled"] = [*(entry.get("cancelled") or []), *gone]
        if not chat:
            entry.pop("chat", None)
    state[TURN_SETUP_UNDO_KEY] = rows


__all__ = ["OPTIONAL_SETUP_FIELDS", "SETUP_FIELDS", "TURN_SETUP_UNDO_KEY", "record_setup_undo",
           "setup_before", "start_turn"]
