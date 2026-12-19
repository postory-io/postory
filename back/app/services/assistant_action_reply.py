"""The reply of a post-assistant copilot action, from the real difference only.

Split out of ``assistant_parts`` on the 500-line rule. An action's reply is code's, not
the model's: it names the real difference between the copy sent and the copy returned —
the words changed, added or removed, the parts and the length — or says nothing needed
changing (the model's own reply claimed "tighter wording" over an added filler line).
"""

from __future__ import annotations

import difflib

from app.locales import SERVER_LINES
from app.schemas.assistant import AssistantEditRequest
from app.services.assistant_parts import AccountContext, _lengths, part_cap, too_short_to_split


def over_cap_reply(req: AssistantEditRequest, ctx: AccountContext) -> str:
    """The reply when an action's copy would have run past the cap and stayed as it was."""
    w = _words(req)
    return w["over"].format(label=ctx.label or w["network"], cap=part_cap(req, ctx))


def unchanged_reply(req: AssistantEditRequest) -> str:
    """The reply when the answer had no room in the post (its part maximum) and was dropped."""
    return _words(req)["unchanged"]


def _words(req: AssistantEditRequest) -> dict[str, str]:
    """The fixed words in the reply's language: the interface language's English name."""
    return _WORDS[_LANGUAGES.get((req.reply_language or "").strip().casefold(), "en")]


#: An action reply's fixed words, in each interface language (``app/locales/<code>.json``, ``reply.*``). Keys: what happened.
_WORDS = {
    code: {key.removeprefix("reply."): line for key, line in lines.items() if key.startswith("reply.")}
    for code, lines in SERVER_LINES.items()
}
#: The English names the front sends (``assistantReplyLanguage``, from the browser's own list).
_LANGUAGES = {
    "spanish": "es", "german": "de", "french": "fr", "italian": "it", "portuguese": "pt", "dutch": "nl", "polish": "pl",
    "czech": "cs", "ukrainian": "uk", "russian": "ru", "turkish": "tr", "hebrew": "he", "arabic": "ar", "indonesian": "id",
    "vietnamese": "vi", "thai": "th", "chinese": "zh", "japanese": "ja", "korean": "ko",
}
#: Edits a reply names one by one; more are counted.
_NAMED_EDITS = 3
#: A quoted snippet's most characters.
_SNIPPET = 48
#: Below this share of kept words the copy reads as rewritten, not edited.
_REWRITE_RATIO = 0.5


def _snippet(words: list[str]) -> str:
    text = " ".join(words)
    return f"“{text if len(text) <= _SNIPPET else text[: _SNIPPET - 1].rstrip() + '…'}”"


def _word_edits(before: list[str], after: list[str], w: dict) -> tuple[list[str], float]:
    """The edits that turn ``before``'s words into ``after``'s, as short phrases, and
    the share of words kept (difflib over whitespace-split tokens)."""
    old, new = " ".join(before).split(), " ".join(after).split()
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    edits = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            edits.append(f"{_snippet(old[i1:i2])} → {_snippet(new[j1:j2])}")
        elif tag == "insert":
            edits.append(f"{w['added']} {_snippet(new[j1:j2])}")
        elif tag == "delete":
            edits.append(f"{w['removed']} {_snippet(old[i1:i2])}")
    return edits, matcher.ratio()


def action_reply(
    req: AssistantEditRequest, ctx: AccountContext, before: list[str], new_parts: list[str] | None,
) -> str:
    """The reply of a copilot action, from the real difference only (module docstring)."""
    w = _words(req)
    if new_parts is None:
        # Make a thread left as it was: "too short" only when the length says so
        # ("Test tweet" answered "Nothing needed changing"); a
        # longer post the model did not split is only said to be unchanged.
        if req.action == "thread":
            return w["too_short"] if too_short_to_split(before) else w["unchanged"]
        return w["fits"].format(label=ctx.label) if req.action == "adapt" and ctx.label else w["same"]
    lines: list[str] = []
    if len(new_parts) != len(before):
        if len(before) == 1:
            lines.append(w["thread"].format(n=len(new_parts)))
        elif len(new_parts) == 1:
            lines.append(w["joined"])
        else:
            lines.append(w["parts"].format(a=len(before), b=len(new_parts)))
    edits, ratio = _word_edits(before, new_parts, w)
    if not edits:
        if lines:
            lines[-1] += f" — {w['wording_same']}"
    elif ratio < _REWRITE_RATIO:
        lines.append(w["rewrote"])
    else:
        named = "; ".join(edits[:_NAMED_EDITS])
        extra = f"; {w['more'].format(n=len(edits) - _NAMED_EDITS)}" if len(edits) > _NAMED_EDITS else ""
        lines.append(f"{w['changed']}: {named}{extra}")
    old_len, new_len = sum(_lengths(before, ctx.platform)), sum(_lengths(new_parts, ctx.platform))
    if edits and old_len != new_len:
        lines.append(f"({w['chars'].format(a=old_len, b=new_len)})")
    text = ". ".join(line for line in lines if not line.startswith("("))
    tail = " ".join(line for line in lines if line.startswith("("))
    if not text:
        # Only whitespace or line breaks moved: no word changed.
        return w["same"] if not tail else tail
    return f"{text}. {tail}".strip() if tail else f"{text}."
