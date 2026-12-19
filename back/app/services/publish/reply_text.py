"""The text of a reply, minus the @handle X adds on its own.

X prepends the handle of the post being answered to every reply sent with
``reply.in_reply_to_tweet_id`` (its UI hides it under "Replying to @x"). A
draft written as "@author Thanks!" therefore went out as
"@author @author Thanks!", and the reader saw one visible, redundant mention.
Replies sent from the X app itself carry that prefix once.

:func:`strip_reply_mention` is the one rule, pure and shared by both places
that apply it: the MCP draft tools at save time (``mcp/reply_target_ops.py``,
so the preview shows what goes out) and the publisher at send time
(``tasks/publisher/options.py``, the belt for web edits and drafts saved before
this rule existed).
"""

from __future__ import annotations

import re
from typing import Optional


def strip_reply_mention(text: str, author: Optional[str]) -> str:
    """``text`` without its leading run of ``@author`` mentions.

    * Case-insensitive, exact handle: each mention must be followed by
      whitespace or the end, so ``@maker_dev`` never eats ``@maker_devs``
      (nor ``@maker_dev,`` - kept narrow on purpose).
    * A run of repeats (``@a @a hi``) goes in one pass, with the whitespace
      after it. Whitespace BEFORE the first mention counts as leading too:
      nothing but blanks precedes it, and X trims those anyway.
    * Unchanged when there is no author, when the text starts with anyone
      else (``@other @author hi`` - the writer chose that order), or when
      stripping would leave only whitespace (a bare ``@author`` draft is left
      for the empty/length rules to judge).
    * A mention anywhere after the start is never touched.
    """
    handle = (author or "").strip().lstrip("@")
    if not handle or not text:
        return text
    run = re.compile(
        r"\A\s*(?:@" + re.escape(handle) + r"(?=\s|\Z)\s*)+", re.IGNORECASE
    )
    match = run.match(text)
    if match is None:
        return text
    rest = text[match.end():]
    return rest if rest.strip() else text


__all__ = ["strip_reply_mention"]
