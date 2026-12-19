"""Studio action cards on the reply that made them (``ChatMessage.cards``).

A SCHEDULE turn's finalize (``agents/graph/schedule_finalize.log_cards``) appends one
entry ``{"ts", "cards"}`` to ``state[ACTION_CARDS_LOG_KEY]``, stamped just before
its reply event. Each entry is bound here to the earliest agent message at or after
its stamp — that turn's reply — the way ``detail._attach_kb_sources`` binds web
sources, so every reply keeps its own receipts across later turns. A malformed card
is dropped, never the reply.

An ``outside`` entry — an image drawn on a board post outside a turn
(``images.chat_turn.late``) — is no reply's: it is a message of its own,
with its ``id``, in time order but never inside a turn (after the reply of the turn it
fell into).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from pydantic import ValidationError

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ActionCard, ChatMessage, MessageType

logger = logging.getLogger(__name__)


def _numbered(item: dict, state) -> dict:
    """A video card's reference clips and audio with the chat number of each chat file ("Follows
    Video 6", "Music: Audio 7"), read from the chat's registry now; any other card as it is."""
    from app.services.chat_attachments.registry import numbered

    video = item.get("video")
    if item.get("kind") not in ("video", "video_offer") or not isinstance(video, dict):
        return item
    return {**item, "video": {**video, "reference_videos": numbered(state, video.get("reference_videos") or []),
                              "reference_audios": numbered(state, video.get("reference_audios") or [])}}


def _cards(raw, state=None) -> list[ActionCard]:
    cards: list[ActionCard] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        try:
            cards.append(ActionCard.model_validate(_numbered(item, state)))
        except ValidationError as exc:  # a writer the schema has not caught up with hides the card: say so
            logger.warning("[ACTION_CARDS] dropped a %s card: %s", item.get("kind"), exc.errors()[:3])
            continue
    return cards


def attach_action_cards(messages: list[ChatMessage], state) -> list[ChatMessage]:
    """Each logged reply's cards on that reply; a new list, copies only."""
    log = (state or {}).get(ACTION_CARDS_LOG_KEY) or []
    if not log:
        return messages
    out = list(messages)
    bound: dict[int, list[ActionCard]] = {}
    for entry in log:
        ts = entry.get("ts") if isinstance(entry, dict) else None
        if ts is None or entry.get("outside"):
            continue
        target: Optional[int] = next(
            (i for i, m in enumerate(out)
             if m.type == MessageType.agent and m.timestamp.timestamp() >= ts),
            None,
        )
        cards = _cards(entry.get("cards"), state)
        if target is not None and cards:
            bound.setdefault(target, []).extend(cards)
    for index, cards in bound.items():
        out[index] = out[index].model_copy(update={"cards": cards})
    return _with_outside(out, log, state)


def _with_outside(messages: list[ChatMessage], log: list, state) -> list[ChatMessage]:
    """``messages`` with each ``outside`` entry's own message."""
    made: list[tuple[int, ChatMessage]] = []
    for entry in log:
        if not isinstance(entry, dict) or not entry.get("outside") or not entry.get("id") or not entry.get("ts"):
            continue
        cards = _cards(entry.get("cards"), state)
        if not cards:
            continue
        at = next((i for i, m in enumerate(messages)
                   if m.type == MessageType.user and m.timestamp.timestamp() > entry["ts"]), len(messages))
        made.append((at, ChatMessage(
            type=MessageType.agent, id=str(entry["id"]), content=_outside_line(cards, state),
            timestamp=datetime.fromtimestamp(entry["ts"], tz=timezone.utc), cards=cards,
        )))
    out = list(messages)
    for at, message in reversed(made):  # the log's order is time order: later ones first keep each place
        out.insert(at, message)
    return out


def _outside_line(cards: list[ActionCard], state) -> str:
    """"New image on post 2.": the post it was drawn on, by its number now; a video's "New video on post 2." or
    "Video 3 is ready."."""
    board = [str(p.get("id")) for p in (state or {}).get("posts") or [] if isinstance(p, dict)]
    if any(c.kind == "video_offer" and c.video is not None and c.video.confirm for c in cards):
        from app.agents.graph.pipeline.video_offer_card import CONFIRM_LINE
        from app.agents.graph.reply_language import GENERATE_SLOT, button_labels

        return CONFIRM_LINE.replace(GENERATE_SLOT, button_labels(state or {}, CONFIRM_LINE)[GENERATE_SLOT])  # a composer turn's offer to check
    video = next((c.video for c in cards if c.kind == "video" and c.video is not None), None)
    if video is not None:
        on = next((p for p in video.placed_on if p.session_post_id in board), None)
        if video.target == "post" and on is not None:
            return f"New video on post {board.index(on.session_post_id) + 1}."
        return f"Video {video.video_n} is ready." if video.video_n else "New video."
    placed = next((c.placed for c in cards if c.placed is not None), None)
    if placed is not None and placed.session_post_id in board:
        return f"New image on post {board.index(placed.session_post_id) + 1}."
    return "New image."


__all__ = ["attach_action_cards"]
