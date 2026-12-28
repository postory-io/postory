"""What a ``generate_post`` request's answer says of its posts, noted as they are made and kept at the turn's end
(read by ``generation_turn.answer_facts``)."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from app.agents.generation_turn import FACTS_KEY, asks_image, generation_id, note_facts, warn

#: The running generation's ``{board post id: {post_type, image}}``, in its entry of ``FACTS_KEY``.
_BOARD = "board"
#: Beside it: its batch's results, the reply without the progress line before them.
_REPLY = "reply"
#: Beside them: the agent's own message of the batch (what it says it does and offers next), before the results.
_SAID = "said"


def _entry(state: Any) -> dict:
    return dict((state.get(FACTS_KEY) or {}).get(generation_id(state)) or {})


def _noted(state: Any) -> dict:
    return dict(_entry(state).get(_BOARD) or {})


def note_reply(state: Any, text: str) -> str:
    """``text``, kept as the running generation's reply: what its batch did."""
    note_facts(state, **{_REPLY: text})
    return text


def note_said(state: Any, text: str) -> None:
    """The agent's own message of the running generation's batch."""
    note_facts(state, **{_SAID: text})


def note_post(state: Any, board_id: Any, **facts: Any) -> None:
    """Keep ``facts`` of one board post of the running generation (nothing on another turn)."""
    if generation_id(state) is None or not board_id:
        return
    board = _noted(state)
    note_facts(state, **{_BOARD: {**board, str(board_id): {**(board.get(str(board_id)) or {}), **facts}}})


def note_image(state: Any, card: Any) -> None:
    """A drawn image that went on its post."""
    placed = card.get("placed") if isinstance(card, Mapping) else None
    if generation_id(state) is None or not placed or not placed.get("media_id"):
        return
    image = {k: card[k] for k in ("model", "resolution", "aspect") if card.get(k)}
    note_post(state, placed.get("session_post_id"), image=image)


def note_post_type(state: Any, board_ids: Sequence[Any]) -> None:
    """The format card the posts were written by."""
    from app.services.post_formats import chat_format

    if generation_id(state) is None or (card := chat_format(state)) is None:
        return
    for board_id in board_ids:
        note_post(state, board_id, post_type=card.slug)


def _message(events: Sequence[Mapping]) -> str:
    """The events' reply texts, without the chat's own Buy credits link (``turn_credits.buy_path``): the answer's refusal carries
    its own, where the app may show one (``mcp/links``)."""
    from app.services.turn_credits import BUY_CREDITS_PATH

    link = re.compile(r"\[[^\]]*\]\(" + re.escape(BUY_CREDITS_PATH) + r"[^)\s]*\)")
    texts = (link.sub("", str(e.get("content") or "")).strip() for e in events)
    return "\n\n".join(text for text in texts if text)


def ended(state: Mapping, posts: Sequence[Mapping], made: Mapping[str, str], events: Sequence[Mapping]) -> dict:
    """The ended generation's facts as its turn's delta, ``{}`` on another turn: ``posts`` the merged board, ``made`` its
    receipts' ``{draft id: kind}``, ``events`` the run's (its reply)."""
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY
    from app.agents.tools.post_language import post_language
    from app.models.post_generation import RECEIPT_CREATED

    generation = generation_id(state)
    if generation is None:
        return {}
    work: dict[str, Any] = {k: state.get(k) for k in (TURN_RECORD_KEY, "_generation_turn", FACTS_KEY)}
    board, out, undrawn = _noted(state), {}, False
    for post in posts:
        draft = str(post.get("saved_draft_id") or "")
        if draft not in made:
            continue
        noted = board.get(str(post.get("id"))) or {}
        facts = {"model": post.get("model"), "language": post_language(post), **noted}
        out[draft] = {k: v for k, v in facts.items() if v}
        undrawn = undrawn or made[draft] == RECEIPT_CREATED and not noted.get("image")
    task = (state.get(TURN_RECORD_KEY) or {}).get("task_id")
    used = next((e.get("skills") for e in state.get(SKILLS_USED_LOG_KEY) or []
                 if isinstance(e, Mapping) and task and e.get("turn_id") == task), None) or []
    skills = [{k: s.get(k) for k in ("id", "slug", "name", "auto")} for s in used if isinstance(s, Mapping)]
    if asks_image(work) and undrawn:
        warn(work, "image_not_drawn", "image")
    entry = _entry(state)
    said = [{"content": entry[_SAID]}] if entry.get(_SAID) else []
    note_facts(work, posts=out, skills=skills, message=_message(
        [*said, {"content": reply}] if (reply := entry.get(_REPLY)) else events))
    for key in (_BOARD, _REPLY, _SAID):
        work[FACTS_KEY][generation].pop(key, None)
    return {FACTS_KEY: work[FACTS_KEY]}


__all__ = ["ended", "note_image", "note_post", "note_post_type", "note_reply", "note_said"]
