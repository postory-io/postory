"""The user's own text for a thread's part, applied as they gave it.

Seen: "Split post 1 into exactly two short thread parts. First part: <text>. Second part: <text>."
The plan copied both texts, the kept-words guard read the part's old words as lost unasked and the
turn changed nothing. A part is the user's only when BOTH hold: the planner flags its operation
(``ThreadOperation.their_words``: the message gives the part's WHOLE new text), and code finds the
operation's text in this turn's message as one span, whole at both ends. The flag without the copy
(reworded, trimmed, made up) and the copy without the flag ("add X to part 1" with X alone as the
part, the loss closed) leave the part under every guard it had. Code reads characters —
equality, quote marks, sentence ends, line breaks — never the message's words.

Such a part loses its old words by the user's ask (``thread_kept_words``, ``thread_caps``), goes to
no edit writer (``thread_rewrites``) or writing profile (``thread_profile``), keeps its spacing
(``thread_spacing``) and is never shortened for a network's limit (:func:`over_limit`). A chat v2
action keeps its own ``THEIR_PARTS_KEY`` (``agent_v2.edit_adapters.run_thread``); its operations
carry no flag.
"""

from __future__ import annotations

import re
from typing import Any, Iterator, Optional

import regex

#: ``{post id: [part numbers]}``: the parts whose new text a chat v2 thread action's user fixes — their own words
#: (``their_words``, copied exactly: ``agent_v2.validate.exact_copies``) or one piece changed in place (``fragment``,
#: spliced by ``edit_adapters.part_ops``) — or, while a thread plan applies, the planner's (:func:`their_parts`): those
#: parts' old words go by their ask, and no edit writer rewrites them (``thread_rewrites``).
THEIR_PARTS_KEY = "_their_parts"

# A character that ends a text: a sentence mark, a closing quote or bracket, ";", a symbol (an emoji).
_CLOSER = regex.compile(r"[\p{Sentence_Terminal}\p{Pf}\p{Pe}\p{So}…;\"'️]")
_QUOTE_PAIRS = {"“": "”", "«": "»", "„": "“”", '"': '"'}


def _whole_start(text: str, start: int) -> Optional[str]:
    """The quote mark the span opens in ("" for none), or None when it starts inside a word, or past the start of
    the text a colon or an open quote introduces."""
    if start and text[start - 1].isalnum():
        return None
    lead = text[:start].rstrip(" \t")
    if lead and lead[-1] in _QUOTE_PAIRS and (lead[-1] != '"' or lead.count('"') % 2):
        return lead[-1]
    line = lead.rsplit("\n", 1)[-1]
    if line.count('"') % 2 or any(line.count(o) > sum(line.count(c) for c in _QUOTE_PAIRS[o]) for o in "“«"):
        return None
    sentence = regex.split(r"\p{Sentence_Terminal}\s|[。！？]", line)[-1]
    return None if re.search(r":\s+\S|：\s*\S", sentence) else ""


def _whole_end(text: str, end: int, quote: str) -> bool:
    """Whether the span ends where its text does: at its closing quote when one opens it, else at a line's end or an
    end mark (its own last character, or the one after it), never inside a word."""
    rest = text[end:]
    if quote:
        return rest.lstrip()[:1] in tuple(_QUOTE_PAIRS[quote])
    if not rest.strip() or re.match(r"[ \t]*[\r\n]", rest):
        return True
    last = text[end - 1]
    if rest[0].isalnum() and (last.isascii() or not _CLOSER.match(last)):  # "。" closes with no space after it
        return False
    if _CLOSER.match(last):
        return True
    after = rest.lstrip()
    return bool(_CLOSER.match(after)) and not after[1:2].isalnum()


def _spans(text: str, copy: str) -> Iterator[re.Match]:
    words = copy.split()
    if words:
        yield from re.finditer(r"\s+".join(re.escape(w) for w in words), text, re.IGNORECASE)


def their_text(state: Any, op: Any) -> Optional[str]:
    """The user's own characters an ``add`` or ``edit`` flagged ``their_words`` copies whole from this turn's
    message (only spacing and case may differ, as in ``agent_v2.validate.user_span``), else None."""
    if not getattr(op, "their_words", False) or op.action not in ("add", "edit"):
        return None
    for text in (state.get("_turn_sent_message"), state.get("_turn_message")):
        for hit in _spans(str(text or ""), op.content or ""):
            quote = _whole_start(hit.string, hit.start())
            if quote is not None and _whole_end(hit.string, hit.end(), quote):
                return hit.group(0)
    return None


def with_their_text(state: Any, plan: Any) -> Any:
    """The plan with each of the user's own texts in their characters, never the planner's retyping."""
    texts = [their_text(state, op) for op in plan.operations]
    if all(text is None or text == op.content for text, op in zip(texts, plan.operations)):
        return plan
    return plan.model_copy(update={"operations": [
        op if text is None else op.model_copy(update={"content": text})
        for text, op in zip(texts, plan.operations)]})


def is_theirs(state: Any, op: Any) -> bool:
    """``op``'s text is the user's, character for character: one a later step changed is not."""
    return their_text(state, op) == op.content and bool(op.content)


def their_parts(state: Any, plan: Any) -> dict[str, list[int]]:
    """``{post id: [part numbers]}`` whose new text the user fixes: a chat v2 action's, and the plan's own edits."""
    found = {str(pid): set(parts) for pid, parts in (state.get(THEIR_PARTS_KEY) or {}).items()}
    for op in plan.operations:
        if op.action == "edit" and is_theirs(state, op):
            found.setdefault(op.post_id, set()).add(op.index)
    return {pid: sorted(parts) for pid, parts in found.items()}


def their_texts(state: Any, plan: Any) -> list[str]:
    """The texts of the plan's operations that are the user's own."""
    return [op.content for op in plan.operations if is_theirs(state, op)]


def over_limit(state: Any, plan: Any, violations: list) -> list:
    """The violations that are the user's own text past a network's limit (not a limit they asked for): shortening
    it would reword what they gave, so nothing applies and the reply names the limit."""
    texts = their_texts(state, plan)
    return [v for v in violations if v.written and not v.requested and v.text in texts]
