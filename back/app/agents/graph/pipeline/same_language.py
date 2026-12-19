"""Is a "translation" the post handed back in its own language?

Split out of ``edits.py`` on the 500-line rule. The post's language is recorded
nowhere (only a copy carries ``translation_language``), so the writer's own
output is the evidence: a translate op whose result is the source makes no copy.
"""

import difflib
import re
from typing import Any, Optional

# A "translation" this close to its source is the source: the post was already in
# the target language. Compared word by word with links, #tags, @handles and
# digits stripped (a translation keeps those, so they made a short en->es post of
# a URL, tags and product names look "the same"); another language, even a close
# one, shares far fewer words.
_SAME_LANGUAGE_RATIO = 0.9
# Fewer words than this left to compare cannot tell a copy from a translation:
# make the copy rather than wrongly claim the post is already in that language.
_SAME_LANGUAGE_MIN_WORDS = 4
# Enough text to tell; bounds SequenceMatcher's quadratic cost on a 25k-word post.
_SAME_LANGUAGE_SPAN = 400
_NOT_WORDS = re.compile(r"https?://\S+|www\.\S+|[#@][\w.]+|---PART BREAK---", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+")


def _words(text: str) -> list[str]:
    return _WORD.findall(_NOT_WORDS.sub(" ", text).casefold())


def is_same_text(before: str, after: str) -> bool:
    """``after`` is ``before`` give or take punctuation and a few words."""
    a, b = _words(before), _words(after)
    if len(a) < _SAME_LANGUAGE_MIN_WORDS or not b:
        return False
    # The whole source inside the result is the source handed back with something
    # added (once: the post plus a second-language version); a real translation
    # never carries the source word for word.
    if f" {' '.join(a)} " in f" {' '.join(b)} ":
        return True
    matcher = difflib.SequenceMatcher(None, a[:_SAME_LANGUAGE_SPAN], b[:_SAME_LANGUAGE_SPAN], autojunk=False)
    return matcher.quick_ratio() >= _SAME_LANGUAGE_RATIO and matcher.ratio() >= _SAME_LANGUAGE_RATIO


def same_language_message(results: list[dict[str, Any]]) -> Optional[str]:
    """The answer for translations skipped because the post was already in that language."""
    skipped = [r for r in results if r.get("kind") == "same_language"]
    if not skipped:
        return None
    languages = list(dict.fromkeys(r["language"] for r in skipped))
    subject = "The post is" if len({r["post_id"] for r in skipped}) == 1 else "The posts are"
    return f"{subject} already in {' and '.join(languages)}, so I didn't make a copy in {'that' if len(languages) == 1 else 'those'} language{'s' if len(languages) > 1 else ''}."
