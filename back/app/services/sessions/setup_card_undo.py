"""A ``setup_change`` card's own Undo: exactly the change that card shows, never the chat's last change.

The chat's typed "undo" takes back the last change (``post_undo``), and a hand edit on any card is
one: Undo on post 2's receipt after a hand edit of post 3 took back post 3's edit.
So each receipt keeps its own record (``setup_receipt.UNDO_RECORD_KEY``: the setup entry the undo
restores and the post's setup fields as the turn left them), keyed by its ``offer_id``, and its
Undo restores that entry through the undo's own write path (``setup_restore``: the sent-account
check, the card validators, the cancelled deliveries queued again) — with no model and no turn.

It refuses, with a code and the reason, rather than take back anything else:

* ``undone`` — the card's Undo already ran; ``no_record`` — a card from before this record;
* ``gone`` — its post is no longer on the board;
* ``changed`` — the post's accounts, text versions or network settings changed since (a hand edit,
  a later turn): restoring would lose that change too;
* the restore's own refusals (``setup_restore``: already sent, publishing, an account gone, …).

The undo is a change itself: the chat's last change becomes it (``post_undo.change_delta``), so a
typed "undo" next redoes it, as after the chat's own undo; the card reads undone.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional


class SetupUndoRefused(Exception):
    """A card Undo that cannot run: ``code`` for the client, ``message`` for the user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _card(log: Any, change_id: str) -> Optional[dict]:
    from app.agents.graph.pipeline.setup_receipt import SETUP_CARD_KIND

    for entry in log or []:
        for card in (entry.get("cards") or []) if isinstance(entry, dict) else []:
            if isinstance(card, dict) and card.get("kind") == SETUP_CARD_KIND and card.get("offer_id") == change_id:
                return card
    return None


def _marked(log: list, change_id: str, note: Optional[str]) -> list:
    """The log with the card ``change_id`` marked undone (its note: what did not come back)."""
    out = []
    for entry in log:
        if not isinstance(entry, dict):
            out.append(entry)
            continue
        cards = [{**card, "undone": True, **({"undo_note": note} if note else {})}
                 if isinstance(card, dict) and card.get("offer_id") == change_id else card
                 for card in entry.get("cards") or []]
        out.append({**entry, "cards": cards})
    return out


async def undo_setup_card(state: Mapping[str, Any], user_id: str, change_id: str) -> Optional[dict]:
    """The session state delta of the card ``change_id``'s Undo (module docstring); None when the chat
    holds no such card. Raises :class:`SetupUndoRefused`."""
    from app.agents.graph.pipeline.manage_undo import _posts, _refusal_note, _undo_setup
    from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY
    from app.agents.graph.pipeline.schedule_ops import drafts_only
    from app.agents.graph.pipeline.setup_receipt import UNDO_RECORD_KEY, post_changes
    from app.agents.graph.pipeline.setup_restore import check_sent
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.agents.tools.post_undo import change_delta

    log = list(state.get(ACTION_CARDS_LOG_KEY) or [])
    card = _card(log, change_id)
    if card is None:
        return None
    if card.get("undone"):
        raise SetupUndoRefused("undone", "That change is already undone.")
    record = card.get(UNDO_RECORD_KEY)
    if not isinstance(record, Mapping) or not isinstance(record.get("after"), Mapping):
        raise SetupUndoRefused("no_record", "This change can't be undone from its card. Change the post on its card.")
    board = [str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, Mapping)]
    post_id = str(record.get("post_id"))
    if post_id not in board:
        raise SetupUndoRefused("gone", "That post isn't on the board anymore, so there's nothing to undo.")
    post = next(p for p in state.get("posts") or [] if isinstance(p, Mapping) and str(p.get("id")) == post_id)
    which = _posts([board.index(post_id) + 1])
    if post_changes(state, post, {"before": record["after"]}):
        raise SetupUndoRefused(
            "changed",
            f"{which[:1].upper()}{which[1:]} changed since, so undoing this would also undo that. Change it on its card.",
        )
    work = dict(state)
    work["_user_id"] = str(user_id)
    entry = {"post_id": post_id, "before": dict(record.get("before") or {}),
             "cancelled": [dict(c) for c in record.get("cancelled") or [] if isinstance(c, Mapping)]}
    if drafts_only(work) and entry["cancelled"]:
        raise SetupUndoRefused("drafts_only", (f"An AI app started this chat, so I can't undo that here: it would queue "
                                               f"{which} again, and this chat only saves drafts. Undo it from the calendar."))
    refused, baselines = await check_sent(work, [entry])
    if refused:
        raise SetupUndoRefused(refused[0].get("code") or "refused", _refusal_note(work, refused[0], board))
    lines, notes = await _undo_setup(work, [entry], [], baselines)
    if not lines:
        raise SetupUndoRefused("refused", " ".join(notes) or "I couldn't undo that — the post changed since.")
    if isinstance(record.get("media"), Mapping):  # the media its setup change took off
        from app.agents.graph.pipeline.media_undo import restore_media

        _done, media_notes = await restore_media(work, [dict(record["media"])])
        notes = [*notes, *media_notes]
    delta: dict[str, Any] = {"posts": work.get("posts") or [], "archived_posts": work.get("archived_posts") or [],
                             TURN_SETUP_UNDO_KEY: None,
                             # the log as the undo left it: a re-queued account's receipts name its new delivery
                             ACTION_CARDS_LOG_KEY: _marked(list(work.get(ACTION_CARDS_LOG_KEY) or []), change_id,
                                                           " ".join(notes) or None)}
    delta.update(change_delta(state, delta["posts"], delta["archived_posts"],
                              setup=work.get(TURN_SETUP_UNDO_KEY) or [], media=work.get(TURN_MEDIA_UNDO_KEY) or []))
    if work.get(TURN_MEDIA_UNDO_KEY):
        delta[TURN_MEDIA_UNDO_KEY] = None  # folded into the last change
    return delta


__all__ = ["SetupUndoRefused", "undo_setup_card"]
