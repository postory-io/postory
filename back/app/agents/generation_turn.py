"""What one ``generate_post`` request sets for its turn: the caller's fields, its
sources, whether it may schedule, and what the answer says of it.

The turn is an agent v2 turn of an AI app or the API with a post generation on its record (``TURN_RECORD_KEY``'s
``mcp_run`` and ``generation_id``); every reader here answers "nothing" on any other turn: the user's own later turns
in that chat, a feed item's.

**For the caller** (``mcp/generation_ops``): put :func:`turn_delta` in the turn's state with the dispatch
(``dispatch_turn(generation_input=GenerationInput(...))``, which every other dispatch clears), and send the request raw as
the message, with ``skill_ids`` when ``skills`` were given and ``social_connection_ids`` when ``connection_ids`` were.
The chat's own settings are never swapped: the fields stand in this turn alone. Afterwards :func:`answer_facts`.

* ``sources``: texts, the request's material, never the user's words.
* ``fields``, each absent when not set: ``model`` (a text model's slug), ``post_type`` (a card's slug), ``language``
  (``{slug, name}``), ``max_chars``, ``count``, ``image`` (``{model, aspect, resolution}``, each optional, ``{}`` too:
  present = draw one; ``model`` the image model's id), ``skills`` (ids), ``web_search`` (bool),
  ``connection_ids`` (ids, the main one first). Already valid: an unknown or disabled one is refused before the turn.
* ``may_schedule``: the token holds the publish scope.
* ``no_ai_images``: server-written for Claude's own connector. Kept in the chat for its later MCP turns.

A leaf module: settings readers (``slug_compat``, ``post_formats``, ``state_helpers``, ``post_limits``) import it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

#: This turn's ``{"sources", "fields", "may_schedule"}``; None on every other turn.
TURN_KEY = "_generation_turn"
#: True once Claude's own connector ran a generation in the chat.
NO_AI_IMAGES_KEY = "_generation_no_ai_images"
#: ``{generation_id: facts}`` of the chat's generations, the newest last (:func:`answer_facts`).
FACTS_KEY = "_generation_facts"
#: Generations whose facts a chat keeps.
FACTS_KEPT = 20
FIELDS = ("model", "post_type", "language", "max_chars", "count", "image", "skills", "web_search", "connection_ids")


@dataclass(frozen=True)
class GenerationInput:
    """What a generation's dispatch carries into its turn (module docstring)."""

    sources: Sequence[str] = ()
    fields: Mapping[str, Any] = field(default_factory=dict)
    may_schedule: bool = False
    no_ai_images: bool = False


# --------------------------------------------------------------------------- #
# The setter
# --------------------------------------------------------------------------- #
def turn_delta(generation: Optional[GenerationInput] = None) -> dict[str, Any]:
    """The state a dispatch writes: this generation's input, or (none) the turn's key cleared. The chat's
    no-AI-image flag is only ever set."""
    if generation is None:
        return {TURN_KEY: None}
    out: dict[str, Any] = {TURN_KEY: {
        "sources": [str(s) for s in generation.sources if str(s or "").strip()],
        "fields": {k: generation.fields[k] for k in FIELDS if generation.fields.get(k) is not None},
        "may_schedule": bool(generation.may_schedule),
    }}
    if generation.no_ai_images:
        out[NO_AI_IMAGES_KEY] = True
    return out


def clear_generation_turn(state: Any) -> None:
    """At a turn's entry that is no generation's: nothing of a stopped one is left."""
    if generation_id(state) is None:
        state[TURN_KEY] = None


# --------------------------------------------------------------------------- #
# The readers
# --------------------------------------------------------------------------- #
def generation_id(state: Any) -> Optional[str]:
    """The post generation this turn is, else None."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY) if state is not None else None
    if not isinstance(record, Mapping) or not record.get("mcp_run"):
        return None
    return str(record.get("generation_id") or "") or None


def _turn(state: Any) -> Mapping:
    value = state.get(TURN_KEY) if state is not None else None
    return value if isinstance(value, Mapping) and generation_id(state) is not None else {}


def words_choose(state: Any) -> bool:
    """Whether the turn's message is the words of who it is written for, so they choose settings and skills:
    the user's own turn, or a generation's request; never another turn an AI app started."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY) if state is not None else None
    return not (isinstance(record, Mapping) and record.get("mcp_run")) or generation_id(state) is not None


def sources(state: Any) -> list[str]:
    return [str(s) for s in _turn(state).get("sources") or []]


def fields(state: Any) -> dict[str, Any]:
    value = _turn(state).get("fields")
    return dict(value) if isinstance(value, Mapping) else {}


def field_of(state: Any, name: str) -> Any:
    """A field the caller set, else None."""
    return fields(state).get(name)


def is_field(state: Any, name: str, value: Any) -> bool:
    """``value`` is what the caller's field ``name`` set (a language by its name): backed by it, whatever the words."""
    kept = field_of(state, name)
    if name == "language":
        kept = (kept or {}).get("name")
        return bool(kept) and " ".join(str(value or "").split()).casefold() == str(kept).casefold()
    return kept is not None and value == kept


def turn_char_limit(state: Any) -> Any:
    """The length new posts take: a ``generate_post`` request's field, else the chat's."""
    if (field := field_of(state, "max_chars")) is not None:
        return field
    return state.get("char_limit")


def turn_languages(state: Any) -> Any:
    """The languages new posts take, as the state keeps them: a ``generate_post`` request's field, else the chat's."""
    if field := field_of(state, "language"):
        return [field]
    return state.get("language")


def field_image(state: Any) -> dict[str, Any]:
    """The image field's ``{model, aspect, resolution}``, each only when set."""
    value = field_of(state, "image")
    return {k: v for k, v in value.items() if v} if isinstance(value, Mapping) else {}


def asks_image(state: Any) -> bool:
    """The caller's ``image`` field: one is drawn, in words or not."""
    return field_of(state, "image") is not None


def may_schedule(state: Any) -> bool:
    return bool(_turn(state).get("may_schedule"))


def no_ai_images(state: Any) -> bool:
    """No AI image on this turn: a generation's, in a chat Claude's own connector ran one in."""
    return bool(state.get(NO_AI_IMAGES_KEY)) and generation_id(state) is not None


# --------------------------------------------------------------------------- #
# The answer's facts
# --------------------------------------------------------------------------- #
def _facts(state: Any) -> dict[str, Any]:
    value = state.get(FACTS_KEY) if state is not None else None
    return dict(value) if isinstance(value, Mapping) else {}


def note_facts(state: Any, **facts: Any) -> None:
    """Keep ``facts`` of the running generation (nothing on another turn)."""
    generation = generation_id(state)
    if generation is None:
        return
    kept = _facts(state)
    entry = {**(kept.pop(generation, None) or {}), **facts}
    state[FACTS_KEY] = dict([*kept.items(), (generation, entry)][-FACTS_KEPT:])


def warn(state: Any, code: str, field_name: str, *, field: Any = None, words: Any = None) -> None:
    """One structured warning of the running generation: ``{code, field, used, words}``, once."""
    generation = generation_id(state)
    if generation is None:
        return
    entry = {"code": code, "field": field_name, "used": field, "words": words}
    entry = {k: v for k, v in entry.items() if v is not None}
    warnings = list((_facts(state).get(generation) or {}).get("warnings") or [])
    if entry not in warnings:
        note_facts(state, warnings=[*warnings, entry])


def answer_facts(state: Any, generation: Any) -> dict[str, Any]:
    """What the answer says of ``generation`` (of a chat's state, after its turn, any later turn too):

    * ``warnings``: ``[{code, field, used, words}]``, ``code`` ``field_over_words`` (the field was used, the request's
      words named another), ``schedule_not_allowed`` (no right to schedule: a draft, dated at ``words`` where it could),
      ``not_scheduled`` (``used``: why), ``image_not_drawn``, ``model_not_used`` (the text is the caller's own, only laid
      out), ``model_unavailable``, ``skill_left_out``;
    * ``posts``: ``{draft_id: {model, post_type, language, image: {model, resolution, aspect}}}``, each only when known;
      ``model`` is the one that really answered;
    * ``skills``: ``[{id, slug, name, auto}]``;
    * ``message``: the reply, ``""`` while there is none;
    * ``scheduled``: the turn queued a delivery."""
    entry = _facts(state).get(str(generation)) or {}
    return {
        "warnings": list(entry.get("warnings") or []), "posts": dict(entry.get("posts") or {}),
        "skills": list(entry.get("skills") or []),
        "message": str(entry.get("message") or ""), "scheduled": bool(entry.get("scheduled")),
    }


__all__ = [
    "FACTS_KEY", "FIELDS", "GenerationInput", "NO_AI_IMAGES_KEY", "TURN_KEY", "answer_facts", "asks_image",
    "clear_generation_turn", "field_image", "field_of", "fields", "generation_id", "is_field", "may_schedule",
    "no_ai_images", "note_facts", "sources", "turn_char_limit", "turn_delta", "turn_languages", "warn",
    "words_choose",
]
