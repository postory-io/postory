"""The in-modal assistant's chat reply: its language and the length it states.

The reply speaks the language of the instruction it answers, never the post's: on
11-20 an English instruction on a Ukrainian post ("make this X version punchier and
under 120 characters") was answered in Ukrainian, every time, on GPT-6 Luna.
The post
text keeps its own language.

Which language that is, is the model's read: it names the instruction's
language in ``instruction_language`` before it writes the reply, and the language it
wrote the reply in after it. Code picks the reply's language from that read
(``reply_target``) and, when the two disagree, has the reply translated — one small
call, only then. A typed instruction (``instruction_typed``, the caller's fact) is
answered in its own language; a one-tap command sends an English instruction, so an
untyped English one is answered in the UI's language. No words: the UI's language.


A length the reply states is always true. The model names the post length its reply
states in ``reply_length`` and a limit it says the post stays under or within in
``reply_limit``; code reads both against the real count (the 11-20 reply said "…"
of an 86-character post). A wrong length is swapped for the real one. A limit
holds only when the post is strictly under it; one it is not under has the reply
restated with the exact count, by the same small call as a translation. Asked to write
a slot for code to fill instead, GPT-6 Luna wrote its own number anyway, 2 of 2.

"""

import copy
import logging
import re
from typing import Any, Optional

from app.agents.graph.reply_language import WORDING
from app.schemas.assistant import AssistantEditRequest

logger = logging.getLogger("app.api.routes.assistant")

ENGLISH = "English"

# The model's read of the instruction, asked before the reply so it writes in it.
_INSTRUCTION_LANGUAGE = {
    "type": "string",
    "description": "The English name of the language the User instruction is written in "
    "(\"English\", \"Ukrainian\"); \"\" when it has no words.",
}
_REPLY_LANGUAGE = {
    "type": "string",
    "description": "The English name of the language you wrote `reply` in.",
}

# A single post's reply only: the length it states, and a limit it says the post keeps.
_REPLY_LENGTH = {
    "type": ["integer", "null"],
    "description": "The post's length in characters as `reply` states it (\"now 96 characters\", "
    "\"cut to 91 characters\"), exactly as written; null when it states none. A limit the "
    "reply says the post stays under or within goes in `reply_limit`, never here.",
}
_REPLY_LIMIT = {
    "type": ["integer", "null"],
    "description": "A limit in characters `reply` says the post stays under or within "
    "(\"under 120 characters\", \"up to 90\"), exactly as written; null when it states none.",
}

_TRANSLATE_PROMPT = (
    "Translate this short reply of a post-editing assistant into {language}. Keep exactly as "
    "they are: quoted post text, URLs, numbers, @handles, product and network names. Address "
    "the user formally. Output ONLY the translation — no quotes, no explanation.\n{terms}\nReply:\n{text}"
)
_RESTATE_PROMPT = (
    "Rewrite this short reply of a post-editing assistant{into}. The post is exactly {length} "
    "characters long. Where the reply states the post's length or a limit it stays under or "
    "within, say once that it is {length} characters and drop the limit. Change nothing else; keep exactly "
    "as they are: quoted post text, URLs, other numbers, @handles, product and network names. "
    "Address the user formally. Output ONLY the reply — no quotes, no explanation.\n{terms}\n"
    "Reply:\n{text}"
)
# A translation on a modal the user waits on: the whole Anthropic → OpenRouter chain.
_TRANSLATE_TIMEOUT = 20.0


def with_reply_fields(schema: dict, *, length: bool = False) -> dict:
    """``schema`` with ``instruction_language`` first and ``reply_language`` (and with
    ``length``, ``reply_length`` and ``reply_limit``) after ``reply``."""
    out = copy.deepcopy(schema)
    props: dict[str, Any] = {"instruction_language": _INSTRUCTION_LANGUAGE}
    for key, value in schema["properties"].items():
        props[key] = value
        if key == "reply":
            props["reply_language"] = _REPLY_LANGUAGE
            if length:
                props["reply_length"] = _REPLY_LENGTH
                props["reply_limit"] = _REPLY_LIMIT
    out["properties"] = props
    out["required"] = list(props)
    return out


def _ui_language(req: AssistantEditRequest) -> str:
    """The UI's language: the caller sends its English name, English sends none."""
    return (req.reply_language or "").strip() or ENGLISH


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


def reply_language_block(req: AssistantEditRequest) -> str:
    """The prompt's rule for the reply's language (``reply_target`` is the same rule)."""
    ui = _ui_language(req)
    rule = (
        "Write `reply` in the language of the User instruction (name it in "
        "`instruction_language` first), never in the post's language when the two differ"
    )
    if _same(ui, ENGLISH) or req.instruction_typed:
        rule += f"; when the instruction has no words, write it in {ui}."
    else:
        # The app's one-tap commands send their instruction in English.
        rule += f"; when the instruction is in English or has no words, write it in {ui}."
    block = (
        f"{rule} This sets only the reply's language: the post text keeps its own language "
        "unless the instruction asks to translate it."
    )
    # The UI's language is the one known before the model reads the instruction: its
    # wording rule binds a reply written in it (GPT-6 Luna: «…»).
    wording = WORDING.get(ui.casefold(), "")
    if wording:
        block += f"\nIf you write `reply` in {ui}:\n{wording.rstrip()}"
    return block


def reply_target(req: AssistantEditRequest, instruction_language: Optional[str]) -> str:
    """The language the reply should be in, from the model's read of the instruction: a
    typed one's own; an untyped (one-tap) English one, the UI's; none, the UI's."""
    ui = _ui_language(req)
    said = (instruction_language or "").strip()
    if not said or (_same(said, ENGLISH) and not req.instruction_typed):
        return ui
    return said


def _count(result: dict, key: str) -> Optional[int]:
    value = result.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def true_length(reply: str, result: object, length: int) -> tuple[str, bool]:
    """The reply with every length it states true, and whether it still needs restating.

    A stated length that is not the post's count is swapped for it, wherever that number
    stands alone in the reply. A stated limit holds only when the post is strictly under
    it ("under 96" of a 96-character post is false); one it is not under, or a length the
    reply does not hold as a lone number, needs the reply restated (``final_reply``)."""
    if not isinstance(result, dict):
        return reply, False
    limit = _count(result, "reply_limit")
    claim = _count(result, "reply_length")
    if claim is not None and claim == limit:
        claim = None  # one number read as both is the limit: it is checked, never swapped
    if limit is not None and length >= limit:
        # Restated from the model's own words: a swap first would leave the count twice.
        logger.info("[assistant] reply said the post is under %d characters, it has %d", limit, length)
        return reply, True
    if claim is None or claim == length:
        return reply, False
    fixed = re.sub(rf"(?<!\d){claim}(?!\d)", str(length), reply)
    if fixed == reply:
        return reply, True
    logger.info("[assistant] reply said %d characters, the post has %d", claim, length)
    return fixed, False


async def final_reply(
    req: AssistantEditRequest, result: object, reply: str, user_id: Any,
    length: Optional[int] = None,
) -> str:
    """The reply as the user reads it: in the language the instruction asks for, and, given
    the post's ``length``, every length it states true. One small call, only when the model
    says it wrote another language or a stated limit is false. Any failure keeps the model's
    reply — a reply in the wrong language beats a failed edit."""
    if not isinstance(result, dict):
        return reply
    restate = False
    if length is not None:
        reply, restate = true_length(reply, result, length)
    target = reply_target(req, result.get("instruction_language"))
    written = result.get("reply_language")
    translate = isinstance(written, str) and bool(written.strip()) and not _same(written, target)
    if not translate and not restate:
        return reply
    from app.services.llm import get_llm_client
    from app.services.llm.openrouter import llm_attribution

    terms = WORDING.get(target.strip().casefold(), "")
    if restate:
        prompt = _RESTATE_PROMPT.format(
            into=f" in {target}" if translate else "", length=length, text=reply, terms=terms)
    else:
        prompt = _TRANSLATE_PROMPT.format(language=target, text=reply, terms=terms)
    try:
        with llm_attribution(user_id=user_id):
            response = await get_llm_client().complete_result(
                prompt,
                model="claude-haiku-5-5",
                purpose="reply_language",
                max_tokens=600,
                timeout=_TRANSLATE_TIMEOUT,
            )
        rewritten = (response.text or "").strip()
    except Exception as exc:  # noqa: BLE001 — the model's reply is still an answer
        logger.warning("[assistant] reply rewrite (%s) failed, kept: %r", target, exc)
        return reply
    if not rewritten:
        logger.warning("[assistant] reply rewrite (%s) came back unusable, kept", target)
        return reply
    logger.info("[assistant] reply written in %s, rewritten in %s%s", written, target,
                f" at {length} characters" if restate else "")
    return rewritten
