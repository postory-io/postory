"""``@slug`` in a user's text: the one token rule for elements and tool connectors (
decision 4).

The same rule runs in the composer (``front/src/components/chat/atTokens.ts``); both sides run the
cases in ``front/src/components/chat/atTokenCases.json``:

* ``@`` stands at the text's start, after whitespace, or after an opening bracket or a quote
  mark (:data:`OPENERS`): ``me@notion.so`` is no token.
* Then a slug, case ignored: a Latin letter first, then Latin letters and digits in groups
  joined by single hyphens. ``@50`` is never one.
* The token is the longest such run, and nothing glued to it makes it a longer word: the next
  character is no letter, digit, mark or ``_`` of any alphabet, and no hyphen before a Latin
  letter or digit. So ``@anna-b`` is not ``@anna`` + "-b", and ``@anna,`` ``@anna's``
  ``@anna.`` are ``@anna``.

Which slugs mean something is the caller's: an element of the user's first, else one of their
connectors (``services/at_namespace.resolve_at``); any other ``@x`` (an X handle) stays text.
``$`` is no sigil (``$TSLA``, ``$50`` are text).
"""

from __future__ import annotations

import regex

SIGIL = "@"
#: What may stand right before ``@`` besides whitespace.
OPENERS = "([{<\"'`«‹“‘„‚"
# No lookbehind, as in the browser's copy (Safari): the lead is group 1, the slug group 2.
TOKEN = regex.compile(
    rf"(^|[\s{regex.escape(OPENERS)}])@([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)"
    r"(?![\p{L}\p{N}\p{M}_]|-[A-Za-z0-9])"
)


def token_slugs(text: str) -> list[str]:
    """The slugs ``text`` names by ``@slug``, lowercase, in order, each once (named or not)."""
    if not text or SIGIL not in text:
        return []
    return list(dict.fromkeys(m.group(2).lower() for m in TOKEN.finditer(text)))


def replace_tokens(text: str, values: dict[str, str], *, limit: int | None = None) -> str:
    """``text`` with each ``@slug`` of ``values`` replaced, in one pass (an ``@`` inside a value
    stays text). ``limit``: a token whose value would take the text past it stays as typed."""
    grown = len(text)

    def put(match) -> str:
        nonlocal grown
        value = values.get(match.group(2).lower())
        if value is None:
            return match.group(0)
        size = grown + len(value) - len(match.group(2)) - 1
        if limit is not None and size > max(limit, len(text)):
            return match.group(0)
        grown = size
        return match.group(1) + value

    return TOKEN.sub(put, text)


__all__ = ["OPENERS", "SIGIL", "TOKEN", "replace_tokens", "token_slugs"]
