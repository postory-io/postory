"""Provenance of a planner's field: is the span it quotes really the user's?

A planner reads the last turns of the conversation and carried an earlier turn's
count, language, character limit or platform into this one.
Each such field now comes with a short verbatim quote of the words that
set it. Code never reads those words: it only checks that the quote appears in
this turn's User message (or, with ``brief_ok``, the Post assistant's hand-off
brief; with ``asked_ok``, the request the last turn answered with a question),
ignoring case and spacing, and may compare a NUMBER in it. That is a
provenance check on model output, not a word match.

``chat_ok`` widens it to every earlier message of the real
user in this chat — each one on its own, and all of them joined in order with this
turn's ("friday" then "9") — for the CALENDAR fields alone: a time or day, an
account or network, a post. "On X" after "move it to 9:30 tonight", or "I did write
9:30", is the user continuing what they said, and the planner read it right; this
turn alone threw it away. A quote of words from several messages joins them with
" … " (or ";", "|"): each span must be the user's on its own. Never model text, a
fetched page or a post body: only
the user's own messages (``CHAT_USER_MESSAGES_KEY``, set at the turn's entry).
What a new create request must not inherit stays this turn's: a count, a character
limit, a language, a platform for new posts, an archive scope, kept words.

The chat agent (``agent_v2``) reads the whole conversation itself and quotes nothing: its adapters put:
data:`AGENT_READ` in a plan's quote field for what it decided, and every gate here takes it (
"…"). These checks are the old planner's.

The skills the user applied this turn (a ``/`` chip, the router's pick) are their
words too: a quote copied from a skill's instructions passes the quote gates
(``quoted_this_turn``, ``words_in_order_this_turn``, ``time_words_this_turn``,
``quoted_but_an_edge_word``) — a count, a length, a language a skill sets is the user's.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping, Optional, Sequence

import regex

from app.agents.shared.turn_named import typed_message

#: The chat agent's own reading of the chat, in a plan's quote field: no words to look for (an empty quote still says
#: the field was not asked).
AGENT_READ = "[read from the chat by the agent]"

# Quote marks and end punctuation a model wraps a span in; never part of the check.
_WRAPPING = " \t\n\"'`«»“”„‘’.,;:!?…"

# A create turn that ended on a question (no topic, or the facts of a specific
# event) leaves its User message in PENDING; the next turn's entry node moves it
# to ASKED and clears PENDING, so the answer's turn may quote the request it
# answers ("write an X post about our candle" → count 1, destination X) and the
# turn after it may not. One turn only, structured state only.
PENDING_REQUEST_KEY = "_pending_request_message"
ASKED_REQUEST_KEY = "_asked_request_message"
# The request of the last create turn, set by normalize_plan only when the planner
# reads this turn as details added to that turn's posts (``PostPlan.adds_details``):
# the rewrite keeps that request's destination, length and language.
CONTINUED_REQUEST_KEY = "_continued_request_message"
# A turn that asked which account for a SCHEDULE it could not place (a ``needs_account``
# outcome with its time, or ``params.held``): PENDING this turn, ASKED the next, so the
# account answer completes that schedule at the kept time, never a draft.
PENDING_SCHEDULE_KEY = "_pending_schedule_ask"
ASKED_SCHEDULE_KEY = "_asked_schedule_ask"
# A turn that told the user to name or pick an account (``remember_account_ask``): PENDING
# this turn, ASKED the next, so "the second one" answering it is the user's pick of the
# accounts the planner read, not the planner's guess (``op_accounts.pick_accounts``).
PENDING_ACCOUNT_KEY = "_pending_account_ask"
ASKED_ACCOUNT_KEY = "_asked_account_ask"
# A save to drafts that asked which account for one of the accounts it named keeps the
# others ({"post_id", "accounts"}): PENDING this turn, ASKED the next, so the answer adds
# its pick to them, never drops them (``op_accounts.save_on_named_accounts``).
PENDING_SAVE_ACCOUNTS_KEY = "_pending_save_accounts"
ASKED_SAVE_ACCOUNTS_KEY = "_asked_save_accounts"
# The real user's earlier messages of this chat, oldest first (``remember_chat_messages``, at
# the turn's entry): what ``chat_ok`` and ``said_in_chat`` read. Capped, so persisted session state
# stays small: the newest are kept whole within :data:`CHAT_WHOLE_CHARS`, older ones clipped.
CHAT_USER_MESSAGES_KEY = "_chat_user_messages"
CHAT_MESSAGES_KEPT = 20
CHAT_MESSAGE_CHARS = 2000
#: Characters of the newest earlier messages kept whole — one message's ceiling
#: (``schemas.session.MAX_CHAT_MESSAGE_CHARS``), so the last one is always whole. A two-part video
#: prompt of 7,150 characters, then "…": its "…" stood past the
#: 2,000th character, the length was refused twice and the user was asked to retype it (
#: "…" — the confirm card).
CHAT_WHOLE_CHARS = 50_000


# This turn answers the request the last turn asked about and carries its text change on
# (``edit_first.start``): a question this turn ends on ("which one?" again) keeps
# that request quotable together with this answer, so the change survives a chain of follow-up
# questions. This turn only.
CARRIES_ASKED_KEY = "_turn_carries_asked_request"


def asked_request_text(state: Any) -> str:
    """The request a question this turn ends on is about: this turn's message — after the asked
    request it carries on (:data:`CARRIES_ASKED_KEY`), when it does."""
    message = state.get("_turn_message") or ""
    asked = state.get(ASKED_REQUEST_KEY) or ""
    return f"{asked}\n{message}" if state.get(CARRIES_ASKED_KEY) and asked else message


def remember_asked_request(state: Any) -> None:
    """This turn ends on a question: its request may be quoted by the next turn."""
    state[PENDING_REQUEST_KEY] = asked_request_text(state)


def remember_account_ask(state: Any, results: Sequence[Mapping] = ()) -> None:
    """The one place a turn that tells the user to name or pick an account is marked
    asked, from structured facts: a calendar outcome ``needs_account``, or this turn's
    new posts left on no account (several, or none, on the network: the reply's
    destination note says pick one or name it). Its request is quotable next turn
    and a bare "@handle" answering it is no account check (``routing``; e)."""
    from app.agents.graph.pipeline.destination_account import said_no_account

    asked = [r for r in results or [] if isinstance(r, Mapping) and r.get("code") == "needs_account"]
    if said_no_account(state) or asked:
        remember_asked_request(state)
        state[PENDING_ACCOUNT_KEY] = True
    if any(r.get("at") or (r.get("params") or {}).get("held") for r in asked):
        state[PENDING_SCHEDULE_KEY] = "held"  # a schedule, queue or publish waits on the account


def start_turn_request(state: Any) -> None:
    """At a turn's entry: the request the last turn asked about becomes quotable, once."""
    state[ASKED_REQUEST_KEY] = state.get(PENDING_REQUEST_KEY) or ""
    state[PENDING_REQUEST_KEY] = ""
    state[ASKED_SCHEDULE_KEY] = state.get(PENDING_SCHEDULE_KEY) or ""
    state[PENDING_SCHEDULE_KEY] = ""
    state[ASKED_ACCOUNT_KEY] = bool(state.get(PENDING_ACCOUNT_KEY))
    state[PENDING_ACCOUNT_KEY] = False
    state[ASKED_SAVE_ACCOUNTS_KEY] = state.get(PENDING_SAVE_ACCOUNTS_KEY) or None
    state[PENDING_SAVE_ACCOUNTS_KEY] = None
    state[CONTINUED_REQUEST_KEY] = ""
    state[CARRIES_ASKED_KEY] = False


def remember_chat_messages(state: Any, messages: Sequence[str]) -> None:
    """At a turn's entry: the user's earlier messages (``summaries.earlier_user_messages``,
    newest first), kept oldest first — the last :data:`CHAT_MESSAGES_KEPT`; the newest whole while
    they fit :data:`CHAT_WHOLE_CHARS` together, each older one clipped to :data:`CHAT_MESSAGE_CHARS`."""
    kept: list[str] = []
    room = CHAT_WHOLE_CHARS
    for message in list(messages)[:CHAT_MESSAGES_KEPT]:
        text = str(message or "")
        if not text.strip():
            continue
        if len(text) <= room:
            room -= len(text)
        else:
            room, text = 0, text[:CHAT_MESSAGE_CHARS]
        kept.append(text)
    state[CHAT_USER_MESSAGES_KEY] = list(reversed(kept))


def skill_texts(state: Any) -> list[str]:
    """This turn's skills' instructions (``turn_skills.active_skills``): the user's own saved
    prompt for the turn, which weighs as their message ("…")
    "3 posts" in a skill is 3 posts. Only the gates that check
    a planner's quote read them (``skills=True``): never a copy of the user's text, a handle
    or an hour said."""
    from app.agents.shared.turn_skills import APPLIED_KINDS, active_skills

    return [str(s.get("instructions") or "") for s in active_skills(state, APPLIED_KINDS) if s.get("instructions")]


def _texts(state: Any, brief_ok: bool, asked_ok: bool, earlier: Sequence[str] = (),
           chat_ok: bool = False, skills: bool = False) -> list[str]:
    # As typed too: the message a turn reads has an @name's text in its place.
    texts = [state.get("_turn_message") or "", typed_message(state), *earlier]
    if skills:
        texts += skill_texts(state)
    if chat_ok:
        chat = [str(m) for m in state.get(CHAT_USER_MESSAGES_KEY) or [] if m]
        if chat:  # each on its own, then all in order with this turn's: "friday" … "9"
            texts += chat
            texts.append(" ".join([*chat, state.get("_turn_message") or ""]))
    if brief_ok:
        from app.agents.tools.handoff import HANDOFF_BRIEF_KEY

        texts.append(state.get(HANDOFF_BRIEF_KEY) or "")
    if asked_ok:
        texts.append(state.get(ASKED_REQUEST_KEY) or "")
        texts.append(state.get(CONTINUED_REQUEST_KEY) or "")
        if state.get(ASKED_REQUEST_KEY):  # "9" answering "Which time?" of "post 2 on friday": "friday 9"
            texts.append(f"{state.get(ASKED_REQUEST_KEY)} {state.get('_turn_message') or ''}")
    return texts


def holds_handle(text: Any, handle: Any) -> bool:
    """Whether ``text`` holds ``handle`` (an account's username, its fixed id) as a whole handle, ``@``
    optional, case ignored: "janet" is not in "@janetroe", nor "janet_roe" in
    "@janetroe". A handle compared, never a word read."""
    bare = str(handle or "").strip().lstrip("@").casefold()
    if not bare:
        return False
    pattern = rf"(?:(?<![\w.@-])|(?<![\w.])@){re.escape(bare)}(?![\w@-]|\.\w)"
    return re.search(pattern, str(text or "").casefold()) is not None


def said_handle(state: Any, handle: Any, asked_ok: bool = True) -> bool:
    """Whether the user wrote ``handle`` (:func:`holds_handle`) this turn — or, ``asked_ok``, in the
    request the last turn asked about."""
    return any(holds_handle(text, handle) for text in _texts(state, False, asked_ok))


def holds_name(text: Any, name: Any) -> bool:
    """Whether ``text`` holds ``name`` (a network's registry name or alias) written whole, case and
    spacing ignored: "Threads" is not in "thread" nor "X" in "Xbox" or "x-ray". A
    structured name compared, never a word read."""
    words = str(name or "").casefold().split()
    if not words:
        return False
    pattern = r"(?<![\w-])" + r"\s+".join(re.escape(w) for w in words) + r"(?![\w-])"
    return re.search(pattern, str(text or "").casefold()) is not None


#: What a chat-mode quote's spans are joined with: words from several of the user's messages, each
#: span checked on its own (``chat_ok``, "…").
_SPAN_JOINS = re.compile(r"\s*(?:;|…|\.\.\.|\|)\s*")


def _spans(quote: Any) -> list[str]:
    """A quote's spans, when it joins two or more; [] otherwise."""
    parts = [p for p in _SPAN_JOINS.split(str(quote or "")) if p.strip(_WRAPPING)]
    return parts if len(parts) > 1 else []


def _each_span(check, state: Any, quote: Any, **flags) -> bool:
    """Chat mode: a quote of several spans passes when every span is the user's on its own."""
    spans = _spans(quote) if flags.get("chat_ok") else []
    return bool(spans) and all(check(state, span, **flags) for span in spans)


def _fold(text: Any) -> str:
    """Case, spacing and Unicode form (NFC: "café" typed decomposed or not) folded."""
    return " ".join(unicodedata.normalize("NFC", str(text or "")).casefold().split())


#: A word of the user's text: a letter run (combining marks included) whose runs an in-word hyphen,
#: '_' or apostrophe joins only between letters ("x-ray", "x\u2011ray", "x_ray", "don't",
#: "…"), or a digit run on its own ("30"). A joiner not between letters ("users'",
#: "'Threads'", "3-4") and a letter beside a digit ("9am") are boundaries. U+02BC is a letter to
#: Unicode (Lm): its apostrophe role wins, so it is a joiner only.
_JOINER = "[-\u2010\u2011_'\u2019\u02bc]"
_LETTER = "[[\\p{L}\\p{M}]--[\u02bc]]"
_WORD = regex.compile(rf"(?V1){_LETTER}+(?:{_JOINER}{_LETTER}+)*|\d+")


def _holds_span(text: str, needle: str) -> bool:
    """Whether ``needle`` stands in ``text`` at any of its occurrences with both ends on a word
    boundary of the text (:data:`_WORD`), never strictly inside one of its words: "3" is not in
    "30 posts", nor "about x" or "about x\u2011" in "about x\u2011ray", nor "\u2010ray" in "x\u2010ray".
    A boundary is a fact of the text, whatever the quote's edge character is."""
    start = text.find(needle)
    if start < 0:
        return False
    inside = {at for word in _WORD.finditer(text) for at in range(word.start() + 1, word.end())}
    while start >= 0:
        if start not in inside and start + len(needle) not in inside:
            return True
        start = text.find(needle, start + 1)
    return False


def quoted_this_turn(
    state: Any, quote: Optional[str], brief_ok: bool = False, asked_ok: bool = False,
    earlier: Sequence[str] = (), chat_ok: bool = False,
) -> bool:
    """True when ``quote`` is a span of this turn's User message (or the brief, or
    the request the last turn asked about, or one of the ``earlier`` user messages a
    caller passes, or — ``chat_ok``, calendar fields — any earlier user message of the
    chat), its edges whole words (:func:`_holds_span`). The archive gate passes no
    flag and no earlier message."""
    if quote == AGENT_READ:
        return True
    needle = _fold(quote).strip(_WRAPPING)
    if not needle:
        return False
    return any(_holds_span(_fold(text), needle)
               for text in _texts(state, brief_ok, asked_ok, earlier, chat_ok, skills=True)) or _each_span(
        quoted_this_turn, state, quote, brief_ok=brief_ok, asked_ok=asked_ok, earlier=earlier, chat_ok=chat_ok)


def quoted_but_an_edge_word(
    state: Any, quote: Optional[str], names: Sequence[str], brief_ok: bool = False, asked_ok: bool = False,
) -> bool:
    """A quote one wrong edge word off the user's ("a Threads post" for "one short
    Threads post"): with its first word, its last word, or both dropped, a span of at least two words
    whose words stand together, whole, in one of the texts :func:`quoted_this_turn` reads (same
    flags; "Threads post" is not in "Threads posts") and that still holds one of ``names`` whole
    (:func:`holds_name`). A network named only once as a topic ("about Threads growth") shares one
    word with such a quote and fails. Provenance of model output, never a word read."""
    words = str(quote or "").strip(_WRAPPING).split()
    texts = [_words(text) for text in _texts(state, brief_ok, asked_ok, skills=True)]
    for kept in (words[1:], words[:-1], words[1:-1]):
        span = " ".join(kept)
        if len(kept) >= 2 and any(holds_name(span, name) for name in names) and \
                any(_contains(text, _words(span)) for text in texts):
            return True
    return False


#: Quote marks a model may wrap a copied span in (never its end punctuation: a prompt keeps that).
_QUOTE_MARKS = " \t\n\"'`«»“”„‘’"


def exact_span_this_turn(state: Any, copy: Optional[str]) -> Optional[str]:
    """The user's own text that ``copy`` is a copy of, character for character as they sent it
    this turn (``_turn_sent_message``, else ``_turn_message``), else None. Case and spacing may
    differ in the copy (a model turns a line break into a space); what is returned is always the
    span of the message itself, line breaks kept ("send this exact prompt"). The
    model decides that the user asked; code only checks and takes the span."""
    tokens = str(copy or "").split()
    if not tokens:
        return None
    for text in (state.get("_turn_sent_message"), state.get("_turn_message")):
        if not text:
            continue
        for words in (tokens, str(copy).strip(_QUOTE_MARKS).split()):
            if not words:
                continue
            hit = re.search(r"\s+".join(re.escape(w) for w in words), str(text), flags=re.IGNORECASE)
            if hit:
                return hit.group(0)
    return None


def _words(text: Any) -> list[str]:
    return re.findall(r"\w+", str(text or "").casefold())


def _in_order(needle: list[str], haystack: list[str]) -> bool:
    words = iter(haystack)
    return all(any(word == token for token in words) for word in needle)


def said_in_message(state: Any, quote: Optional[str]) -> bool:
    """Whether ``quote``'s words stand together, whole, in the message the user typed this turn, and nowhere else:
    no skill, no Elements text an ``@name`` stands for, no earlier message, brief or asked request. Who said it is
    what a choice the message makes for itself is held to (a model, a size): a skill's "use Grok" is
    not the user's. Nor is a page or selection shared from Chrome with it. The words are the model's to read; code
    compares them."""
    return stands_in(message_words(state), quote)


def message_words(state: Any) -> str:
    """The words the user typed this turn, alone (:func:`said_in_message`)."""
    from app.agents.shared.browser_capture import words_alone

    return typed_message(state) or words_alone(state, state.get("_turn_sent_message") or state.get("_turn_message"))


def stands_in(text: Optional[str], words: Optional[str]) -> bool:
    """Whether ``words`` stand together, whole, in ``text``: case and punctuation ignored."""
    return _contains(_words(text), _words(words))


def within_quote(quote: Optional[str], other: Optional[str]) -> bool:
    """Whether every word of ``quote`` is in ``other``, in order: one span the planner gave two
    fields ("…" as both the post's day and its new time). Words compared, never read."""
    needle = _words(quote)
    return bool(needle) and _in_order(needle, _words(other))


def words_in_order_this_turn(
    state: Any, quote: Optional[str], brief_ok: bool = False, asked_ok: bool = False, chat_ok: bool = False,
) -> bool:
    """True when every word of ``quote`` is in this turn's User message (or the brief),
    in the same order — case and punctuation ignored, other words allowed between.

    A model asked for the span that names a count drops an adjective («…»
    for «…»). The quote is still checked
    against this turn's text only, so words from an earlier turn or a fetched page
    still fail. Callers pair it with a number check; an exact gate (archiving,
    ``authorization.py``) keeps ``quoted_this_turn``.
    """
    if quote == AGENT_READ:
        return True
    needle = _words(quote)
    if not needle:
        return False
    return any(_in_order(needle, _words(text))
               for text in _texts(state, brief_ok, asked_ok, chat_ok=chat_ok, skills=True)) or \
        _each_span(words_in_order_this_turn, state, quote, brief_ok=brief_ok, asked_ok=asked_ok, chat_ok=chat_ok)


#: A word's stem: the letters two forms of it share ("…" / "…", "Monday" / "Mondays").
_STEM_MIN = 4
#: Letters an inflected ending may change at most ("…" / "…").
_ENDING_MAX = 3


def _same_word(quoted: str, written: str) -> bool:
    """One word of a quote against one the user wrote: a number exactly, a word by its
    stem — at least :data:`_STEM_MIN` shared first letters, and no more than
    :data:`_ENDING_MAX` letters past them in either form. A different day ("Tuesday" /
    "Thursday", "…" / "…") or hour never passes."""
    if quoted == written:
        return True
    if any(ch.isdigit() for ch in quoted + written) or min(len(quoted), len(written)) < _STEM_MIN:
        return False
    shared = 0
    for a, b in zip(quoted, written):
        if a != b:
            break
        shared += 1
    return shared >= max(_STEM_MIN, max(len(quoted), len(written)) - _ENDING_MAX)


def _forms_in_order(needle: list[str], haystack: list[str]) -> bool:
    words = iter(haystack)
    # A one-letter word names no time ("…" / "…", the "…" of "…"): it may be
    # the planner's own.
    needle = [word for word in needle if len(word) > 1 or word.isdigit()]
    return bool(needle) and all(any(_same_word(word, token) for token in words) for word in needle)


def time_words_this_turn(
    state: Any, quote: Optional[str], brief_ok: bool = False, asked_ok: bool = False, chat_ok: bool = False,
) -> bool:
    """True when the words naming a time are this turn's (or the brief's, or the asked
    request's), in order, other words allowed between — each number exactly as written,
    each other word in any inflected form of the one written (:func:`_same_word`), a
    one-letter word (a preposition) not needed.

    Ukrainian inflects every day name: "…" quoted back
    as "…" failed the words check and the turn asked "which time?" for
    times the user had named. Still a provenance check on model output:
    a quote's day or hour the user did not write fails it; what the time
    means is the planner's structured at_local.
    """
    if quote == AGENT_READ:
        return True
    needle = _words(quote)
    if not needle:
        return False
    return any(_forms_in_order(needle, _words(text))
               for text in _texts(state, brief_ok, asked_ok, chat_ok=chat_ok, skills=True)) \
        or _each_span(time_words_this_turn, state, quote, brief_ok=brief_ok, asked_ok=asked_ok, chat_ok=chat_ok)


def hour_said(state: Any, hhmm: Optional[str], asked_ok: bool = False, besides: Optional[str] = "") -> bool:
    """Whether the hour of ``hhmm`` ("16:00") is a number the user wrote this turn (``asked_ok``: or in the
    request the last turn asked about) — as written or on a 12-hour clock ("4", "4pm"). A number compared, never
    a word read: a planner's ``ref_time`` copied from an earlier message fails it.
    ``besides``: a quote whose spans (a move's new time, "to Saturday 9:00") are taken out of each text first, so
    the hour of the new time never passes for the post's own."""
    match = re.fullmatch(r"\s*(\d{1,2}):\d{2}\s*", str(hhmm or ""))
    if not match:
        return False
    hour = int(match.group(1))
    hours = {hour, hour % 12 or 12}
    spans = [s.strip(_WRAPPING) for s in (_spans(besides) or [besides or ""]) if s.strip(_WRAPPING)]
    for text in _texts(state, False, asked_ok):
        for span in spans:
            text = re.sub(re.escape(span), " ", text, count=1, flags=re.IGNORECASE)
        if text and hours & quote_numbers(text):
            return True
    return False


def words_within_a_user_text(
    state: Any, text: Optional[str], brief_ok: bool = False, asked_ok: bool = False,
    earlier: Sequence[str] = (),
) -> bool:
    """True when no word of ``text`` occurs more often than in ONE of the user's texts
    (this turn's User message, or the brief, or the request the last turn asked about,
    or one of the ``earlier`` user messages of the session) — a multiset compare, case
    and punctuation ignored, each text on its own, never pooled. A planner's copy of the
    user's text that repeats a sentence, adds a word or joins two messages fails it;
    one that leaves words out (the user's own part labels) passes."""
    from collections import Counter

    words = Counter(_words(text))
    if not words:
        return False
    return any(not words - Counter(_words(t)) for t in _texts(state, brief_ok, asked_ok, earlier))


def _contains(haystack: list[str], needle: list[str]) -> bool:
    size = len(needle)
    return bool(size) and any(haystack[i:i + size] == needle for i in range(len(haystack) - size + 1))


def _left_out_from(words: list[str], start: int, copy: Any, forgiven: Any, ask: list[str]) -> Optional[list[str]]:
    """A text's words from ``start`` that the copy lacks (``forgiven`` aside), in text
    order, or None when the copy holds a word more often than the text from there. The
    rest of the text after the copy's last word may be left out when it holds ``ask``
    (the user's instruction after their text: "<text> — make it a thread, keep every word")."""
    from collections import Counter

    need, remaining, end = Counter(copy), sum(copy.values()), start
    while remaining and end < len(words):
        if need[words[end]] > 0:
            need[words[end]] -= 1
            remaining -= 1
        end += 1
    if remaining:
        return None
    stop = end if _contains(words[end:], ask) else len(words)
    left = Counter(words[start:stop]) - copy - forgiven
    out = []
    for word in words[start:stop]:
        if left[word]:
            left[word] -= 1
            out.append(word)
    return out


def words_left_out(
    state: Any, text: Optional[str], labels: Sequence[str] = (), ask: Optional[str] = None,
    brief_ok: bool = False, asked_ok: bool = False, earlier: Sequence[str] = (),
    extra_ok: bool = False,
) -> Optional[list[str]]:
    """The user's words a copy of their text leaves out: of the one
    user text (as ``words_within_a_user_text`` reads them) the copy covers best, the words
    from the copy's first word to that text's end that the copy lacks — the words of the
    user's part ``labels`` aside; [] when one text is covered. What precedes the copy is
    the user's instruction ("Here is my text:"), never their text; what follows it is
    their text unless it holds the ``ask`` span (their "keep every word"), so a closing
    sentence the copy dropped is named. None when the copy is no user text's words.

    ``extra_ok`` (a saved post read against the user's message): the copy may
    hold words the text lacks (a part the planner repeated, kept by the writer); only its
    words the text holds count, and the text it shares the most words with is read."""
    from collections import Counter

    copy = _words(text)
    if not copy:
        return None
    counted = Counter(copy)
    forgiven = Counter(w for label in labels for w in _words(label))
    ask_words = _words(ask)
    best: Optional[tuple[int, list[str]]] = None
    for t in _texts(state, brief_ok, asked_ok, earlier):
        words = _words(t)
        shared = counted & Counter(words) if extra_ok else counted
        if not shared:
            continue
        first = next(w for w in copy if shared[w])
        size = sum(shared.values())
        for start, word in enumerate(words):
            if word != first:
                continue
            out = _left_out_from(words, start, shared, forgiven, ask_words)
            if out is not None and (best is None or (-size, len(out)) < (-best[0], len(best[1]))):
                best = (size, out)
                if not out and not extra_ok:
                    return out
    return best[1] if best else None


#: A number written with thousands groups: a 1-3 digit lead, then groups of exactly three digits
#: behind one separator used throughout — a comma or a no-break / narrow / thin space, never a
#: plain space ("post 1 280 characters" is post 1 and 280). Not a group run that continues a list
#: ("10,11,120"), nor one a list continues ("1,000,5").
_GROUPED = re.compile(r"(?<!\d)(?<!\d,)\d{1,3}([,\u00a0\u202f\u2009])\d{3}(?:\1\d{3})*(?!\d)(?!\1\d)")


def quote_numbers(quote: Optional[str]) -> set[int]:
    """The numbers written in digits inside a quote: "1,000" and "12 500" (no-break space) are
    one number each, "1,2,3" and "1, 2 and 3" three ("1,000 characters" read as
    {1, 0} dropped the length, and the refusal never ran)."""
    text = quote or ""
    numbers = set()
    for match in _GROUPED.finditer(text):
        numbers.add(int(re.sub(r"\D", "", match.group())))
    rest = _GROUPED.sub(" ", text)
    return numbers | {int(n) for n in re.findall(r"\d+", rest)}
