"""The language a Studio post was written in.

Set once, when the post is written: the language the plan asked the writer for,
else the writer's own reading of what it wrote (``WriterOutput.language``), else a
translation copy's target. A Recreate passes it to the writer as the explicit
output language, so the replacement never drifts into the UI's or the chat's
language. The stamp carries a digest of the text it was read from — every part of a thread: any later
change to the text (a manual edit, an agent edit, of any part) makes the language
unknown, and a Recreate falls back to "the same language as the post it replaces".
"""

import hashlib
from typing import Any, Mapping, Optional

LANGUAGE_KEY = "language"
LANGUAGE_TEXT_KEY = "language_text"
# A language name, never prose: a model that answers with a sentence is not a reading.
_MAX_NAME = 40


def post_text(content: Optional[str], parts: Any = None) -> str:
    """A post's whole text: a thread's parts joined, else its one text."""
    kept = [part for part in (parts or []) if part] if isinstance(parts, list) else []
    return "\n\n".join(kept) if len(kept) > 1 else (content or "")


def _digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def clean_language(language: Any) -> Optional[str]:
    """A usable language name, or None."""
    if not isinstance(language, str):
        return None
    name = " ".join(language.split())
    return name if name and len(name) <= _MAX_NAME else None


def language_stamp(text: str, language: Any, parts: Any = None) -> dict[str, str]:
    """The post fields recording that ``text`` (a thread: its ``parts``) is in ``language``."""
    name = clean_language(language)
    return {LANGUAGE_KEY: name, LANGUAGE_TEXT_KEY: _digest(post_text(text, parts))} if name else {}


def post_language(post: Optional[Mapping[str, Any]]) -> Optional[str]:
    """The language ``post`` was written in, while its text is still that text."""
    if not post:
        return None
    name = clean_language(post.get(LANGUAGE_KEY))
    if name and post.get(LANGUAGE_TEXT_KEY) == _digest(post_text(post.get("post"), post.get("parts"))):
        return name
    return None
