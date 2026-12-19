"""The "Applied: Hook first" chip: which skills a reply applied (``ChatMessage.skills_used``).

A turn that applies skills (``agents/shared/turn_skills.record_used``, as a model gets
them) logs one entry ``{"turn_id", "skills"}`` in ``state[SKILLS_USED_LOG_KEY]``, keyed by
the turn's id (``TURN_RECORD_KEY.task_id``). Its user message carries the same id
(``_turn_meta.turn_id``, ``messages.user_event_delta``) and shares its ADK invocation
with the turn's replies, so each entry binds by identity to its own reply: the first
agent message of that invocation, else the rescue's closing line that names the turn
(``messages.REPLY_META_KEY``: a ``run-rescue-…`` invocation of its own),
else the invocation's first post. A turn with no reply names no reply, and none
of another turn's; a malformed skill is dropped, never the reply.
"""

from __future__ import annotations

from typing import Optional

from pydantic import ValidationError

from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY
from app.schemas.session import ChatMessage, MessageType, SkillUsedRef


def _refs(raw) -> list[SkillUsedRef]:
    refs: list[SkillUsedRef] = []
    for item in raw or []:
        try:
            refs.append(SkillUsedRef.model_validate(item))
        except ValidationError:
            continue
    return refs


def _replies(messages: list[ChatMessage]) -> dict[str, int]:
    """Each turn's reply, by its id: the first agent message (else post) of the invocation
    its user message opened."""
    invocations = {m._turn_id: m._invocation_id for m in messages
                   if m.type == MessageType.user and m._turn_id and m._invocation_id}
    agent: dict[str, int] = {}
    post: dict[str, int] = {}
    rescued: dict[str, int] = {}
    for i, m in enumerate(messages):
        if m.type in (MessageType.agent, MessageType.post) and m._turn_id:
            rescued.setdefault(m._turn_id, i)
        if m._invocation_id is None:
            continue
        if m.type == MessageType.agent:
            agent.setdefault(m._invocation_id, i)
        elif m.type == MessageType.post:
            post.setdefault(m._invocation_id, i)
    out: dict[str, int] = {}
    for turn_id, invocation in invocations.items():
        target: Optional[int] = agent.get(invocation, rescued.get(turn_id, post.get(invocation)))
        if target is not None:
            out[turn_id] = target
    return out


def attach_skills_used(messages: list[ChatMessage], state) -> list[ChatMessage]:
    """Each logged turn's skills on its own reply; a new list, copies only."""
    log = (state or {}).get(SKILLS_USED_LOG_KEY) or []
    if not log:
        return messages
    replies = _replies(messages)
    out = list(messages)
    for entry in log:
        turn_id = entry.get("turn_id") if isinstance(entry, dict) else None
        target = replies.get(turn_id) if isinstance(turn_id, str) else None
        refs = _refs(entry.get("skills")) if target is not None else []
        if refs:
            out[target] = out[target].model_copy(update={"skills_used": refs})
    return out


__all__ = ["attach_skills_used"]
