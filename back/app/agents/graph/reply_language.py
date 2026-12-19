"""Studio's fixed replies in the user's language.

The finalize nodes compose short status replies in English ("Created!",
"Failed: …", link errors, notes). A user who writes in Ukrainian got "Created!"
back. The intent router already reads every command, so it names the command's
language (``RouteDecision.reply_language``) and ``route_mapper`` keeps it in
state; this module translates the composed reply into it with one model call
(``TRANSLATE_MODEL`` through ``services/llm/client.py``). English (the common
case) makes no call at all.

Best-effort by design: any error, timeout or a reply that lost a verbatim slot
returns the English text — a status line must never break or stall a turn.
It touches neither ``_noop`` nor any other billing signal; the call is ours.
"""

import asyncio
import hashlib
import logging
import os
import re
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

REPLY_LANGUAGE_KEY = "_reply_language"
# The language the router read in THIS turn's command ('' when it had no words to
# tell by): routing.route_mapper writes it every turn, the domain entry resets it.
TURN_LANGUAGE_KEY = "_turn_reply_language"
DEFAULT_REPLY_LANGUAGE = "English"

# Claude Haiku (every small call that can, moves to
# Claude). Before it, Gemini 3.5 Flash at minimal reasoning:
# Flash Lite had misspelled the Ukrainian link-error reply in about half of 14
# runs ("…" for "I'll"). The effort sweep re-checks that reply.
TRANSLATE_MODEL = "claude-haiku-5-5"

# A status line on a live turn, over the whole route: a call that falls back (a refused
# route, then another model at low effort, ``PURPOSE_EFFORT``) took up to 9.5 s on 11-20
# 8 s, tuned for Haiku alone, sent Ukrainian chats English replies.
# 20 s holds the whole chain.
_TRANSLATE_TIMEOUT = 20.0

_TRANSLATE_PROMPT = """Translate this short status message from a social-media post assistant into {language}.
Keep exactly as they are: URLs, numbers, @handles, model and product names (Postory, X, Threads, Bluesky), markdown, line breaks, and every placeholder in double square brackets like [[POSTS]].
Translate naturally, as a native speaker would say it. A message already in {language} is returned as it is. Output ONLY the translation, between <translation> and </translation> — no quotes, no explanation.

{terms}Message:
{text}"""

# The app's own words in a language, so a status line says what the UI says.
# Ukrainian: the app calls a post "…"; the translator's
# default "…" read as a different thing next to it. uk/ru: the UI addresses
# the user formally, and a first-person past tense is gendered there — the
# translator hedged it as «…» and used in Ukrainian; a
# quoted command ("restore") is the user's to type, so it is translated too.
# ``WORDING`` holds the lines that bind any reply a model writes in the language — the
# in-modal assistant's prompt states them too (services/assistant_reply.py,
# GPT-6 Luna wrote «…» and «…» in one modal); ``_TERMS``
# adds the translator's own.
WORDING = {
    "ukrainian": (
        "Call a social media post «пост» (пости, постів), never «допис».\n"
        "Call a social account «акаунт», never «обліковий запис» (the app's word).\n"
        "Address the user formally (ви: скажіть, хочете), never ти.\n"
        "Never use a gendered past-tense verb or a hedge like «замінив(ла)»: "
        "use an impersonal form (замінено, залишено) instead.\n"
    ),
    "russian": (
        "Address the user formally (вы: скажите, хотите), never ты.\n"
        "Never use a gendered past-tense verb or a hedge like «заменил(а)»: "
        "use an impersonal form (заменено, оставлено) instead.\n"
    ),
}
_TERMS = {
    "ukrainian": WORDING["ukrainian"] + (
        "Translate a quoted command too (\"restore\" → «відновити»): the user types it in Ukrainian.\n"
        "Keep \"Studio\" as it is, the app's name for it: \"a new chat from the Studio input\" "
        "is «новий чат у полі вводу Studio».\n"
    ),
    "russian": WORDING["russian"] + (
        "Translate a quoted command too (\"restore\" → «восстановить»): the user types it in Russian.\n"
    ),
}

_SLOT_RE = re.compile(r"\[\[[A-Z0-9_]+\]\]")  # [[UK0]], [[POST_1]] too

# A button a reply names, as the chat's card shows it: the label follows the UI's
# language (the button's own, front/src/locales), never the translator's choice —
# a uk reply said "Generate" while the button read «…».
GENERATE_SLOT = "[[GENERATE]]"
OPTIONS_SLOT = "[[OPTIONS]]"
# The chat's account picker (studio.composer.accounts_write_for): a uk reply named it
# «…» while it reads «…».
WRITE_FOR_SLOT = "[[WRITE_FOR]]"
_BUTTONS = {
    "en": {GENERATE_SLOT: "Generate", OPTIONS_SLOT: "Options…", WRITE_FOR_SLOT: '"Write for"'},
    "uk": {GENERATE_SLOT: "«Згенерувати»", OPTIONS_SLOT: "«Параметри…»", WRITE_FOR_SLOT: "«Писати для»"},
}


def button_labels(state: Any, text: str) -> dict[str, str]:
    """The button slots ``text`` names, filled with the labels the UI shows."""
    from app.agents.shared.constants import UI_LOCALE_KEY

    locale = "uk" if str(state.get(UI_LOCALE_KEY) or "").casefold() == "uk" else "en"
    return {slot: label for slot, label in _BUTTONS[locale].items() if slot in text}


# A command the reply tells the user to type, in the language they type it in (the reply's, not the UI's):
# the translator left «fix them» in a Ukrainian reply despite its quoted-command term.
# A language with no fixed words gets the English command before the translator, which translates it.
FIX_THEM_SLOT = "[[FIX_THEM]]"
_COMMANDS = {
    "english": {FIX_THEM_SLOT: '"fix them"'},
    "ukrainian": {FIX_THEM_SLOT: "«виправ їх»"},
    "russian": {FIX_THEM_SLOT: "«исправь их»"},
}


def account_slots(state: Any, text: str) -> tuple[str, dict[str, str]]:
    """``text`` with each connected account's name or handle in it pinned as a slot (``[[ACCOUNT_A]]``…), and
    the slots: a name is the account's, never translated or transliterated — the translator wrote "Janet
    Roe" in Cyrillic in a Ukrainian receipt. The names are the accounts' own
    fields (a structured fact), matched whole in code's English line."""
    from app.agents.shared.connected_accounts import connected_accounts

    names = {str(n).strip().removeprefix("@") for a in connected_accounts(state) if isinstance(a, Mapping)
             for n in (a.get("username"), a.get("display_name"), a.get("name")) if n and str(n).strip()}
    slots: dict[str, str] = {}
    for name in sorted((n for n in names if len(n) > 1), key=len, reverse=True):
        if len(slots) >= 26:
            break
        pattern = re.compile(rf"(?<![\w@])@?{re.escape(name)}(?!\w)")
        outside = _SLOT_RE.sub(" ", text)  # a slot's own name ([[QUOTE_A]]) is no handle
        if not pattern.search(outside):
            continue
        for found in dict.fromkeys(pattern.findall(outside)):  # "@me" and "me" each their own slot
            slot = f"[[ACCOUNT_{chr(ord('A') + len(slots))}]]"
            slots[slot] = found
            text = _outside_slots(text, rf"(?<![\w@]){re.escape(found)}(?!\w)", slot)
            if len(slots) >= 26:
                break
    return text, slots


def _outside_slots(text: str, pattern: str, repl: str) -> str:
    """``text`` with ``pattern`` replaced only between its ``[[SLOT]]`` placeholders, each slot kept whole."""
    parts = re.split(f"({_SLOT_RE.pattern})", text)
    return "".join(part if i % 2 else re.sub(pattern, repl, part) for i, part in enumerate(parts))


# A post's first words or the user's own words, quoted by code's English line: the translator translated the
# post's words with the line ("Moved “<post start>” to your Archive."). Code quotes them by
# ``quoted``: “…” with an invisible WORD JOINER inside each mark, so a span is code's structure that a
# post's own “…” or «…» never opens or closes (qa round 1). A WORD JOINER the words hold is doubled, never dropped
# (qa round 2: a stripped one changed the quote), so the words come back byte for byte. ``localize_reply`` takes
# each span's words out of code's line before anything reads it (labels, commands, names, the translator, the
# cache) and puts them back once, last, in one pass that reads no value (qa round 2: a post's "[[OPTIONS]]" was
# filled with the button's label, its "[[notes]]" kept the span from its slot).
QUOTE_MARK = "\u2060"
_QUOTE_RE = re.compile(f"“{QUOTE_MARK}((?:{QUOTE_MARK}{QUOTE_MARK}|[^{QUOTE_MARK}])*){QUOTE_MARK}”")


def quoted(words: Any) -> str:
    """``words`` in curly quotes, marked as code's quote (``quote_slots``): never translated, never scanned."""
    return f"“{QUOTE_MARK}{str(words).replace(QUOTE_MARK, QUOTE_MARK * 2)}{QUOTE_MARK}”"


def _words(match: re.Match) -> str:
    return match.group(1).replace(QUOTE_MARK * 2, QUOTE_MARK)


def unmark(text: str) -> str:
    """``text`` with each ``quoted`` span as plain “words”, the words as given: what the user and a model see."""
    return _QUOTE_RE.sub(lambda m: f"“{_words(m)}”", text) if text else text


def _slot_name(prefix: str, index: int) -> str:
    """``[[QUOTE_A]]`` … ``[[QUOTE_Z]]``, ``[[QUOTE_AA]]`` …: letters only."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return f"[[{prefix}_{letters}]]"


def quote_slots(text: str, keep: Any = ()) -> tuple[str, dict[str, str]]:
    """``text`` with the words of each ``quoted`` span as a slot in plain “…” (the translator may set them in its
    language's way), and the slots; a repeated quote shares its slot. A span holding a slot in ``keep`` (a post
    body code fills itself, ``[[POST_1]]``) stays code's words, the slot in them."""
    slots: dict[str, str] = {}
    by_words: dict[str, str] = {}

    def pin(match: re.Match) -> str:
        words = _words(match)
        if any(key in words for key in keep):
            return f"“{words}”"
        if words not in by_words:
            by_words[words] = _slot_name("QUOTE", len(by_words))
            slots[by_words[words]] = words
        return f"“{by_words[words]}”"

    return _QUOTE_RE.sub(pin, text), slots


def command_labels(language: str, text: str) -> dict[str, str]:
    """The command slots ``text`` names, in ``language``'s fixed words ({} for a language with none)."""
    words = _COMMANDS.get(language.strip().lower(), {})
    return {slot: label for slot, label in words.items() if slot in text}


def _commands_in_english(text: str) -> str:
    for slot, label in _COMMANDS["english"].items():
        text = text.replace(slot, label)
    return text

# An accepted translation, by language and English text (its [[SLOT]] placeholders
# unfilled, so no post body is ever stored), is reused for 30 days: every turn of
# a non-English chat translated the same few status lines again, serially at the
# turn's end (prod 0.75-3.0 s a call). The prompt's version is in the key,
# so a changed prompt or term list misses. REPLY_LANGUAGE_CACHE=off turns it off
# (the test suite's shared Redis would otherwise answer one test from another).
# v2: a translation is accepted only with the source's line count;
# v1 may hold one GPT-6 Luna wrote with a line merged or dropped,
# handed to every identical message for 30 days, so v1 is no longer read.
_CACHE_TTL_S = 30 * 24 * 3600
_CACHE_PREFIX = "reply_language:v2:"
# A translation that comes back with another line count is asked for once more.
_TRANSLATE_ATTEMPTS = 2


def _cache_key(language: str, text: str) -> str:
    terms = _TERMS.get(language.strip().lower(), "")
    version = hashlib.sha256(f"{_TRANSLATE_PROMPT}\0{terms}".encode()).hexdigest()[:16]
    digest = hashlib.sha256(f"{version}\0{language.strip().lower()}\0{text}".encode()).hexdigest()
    return f"{_CACHE_PREFIX}{digest}"


def _cache_get(key: str) -> Optional[str]:
    from app.services.task_redis import get_redis

    return get_redis().get(key)


def _cache_set(key: str, translated: str) -> None:
    from app.services.task_redis import get_redis

    get_redis().set(key, translated, ex=_CACHE_TTL_S)


def _cache_on() -> bool:
    return os.environ.get("REPLY_LANGUAGE_CACHE", "on") != "off"


async def _cached(key: str) -> Optional[str]:
    if not _cache_on():
        return None
    try:
        return await asyncio.to_thread(_cache_get, key)
    except Exception as exc:  # noqa: BLE001 — a cache outage falls back to the call
        logger.warning("[GRAPH] localize_reply cache read failed: %r", exc)
        return None


async def _remember(key: str, translated: str) -> None:
    if not _cache_on():
        return
    try:
        await asyncio.to_thread(_cache_set, key, translated)
    except Exception as exc:  # noqa: BLE001 — the reply is already good
        logger.warning("[GRAPH] localize_reply cache write failed: %r", exc)


def _line_count(text: str) -> int:
    """The non-empty lines of ``text``: a translation keeps each line of its source."""
    return sum(1 for line in text.splitlines() if line.strip())


def _is_english(language: str) -> bool:
    lang = (language or "").strip().lower()
    return not lang or lang in {"english", "en", "unknown"}


def is_ukrainian(state: Any) -> bool:
    """The turn's reply goes out in Ukrainian."""
    lang = reply_language(state).lower()
    return lang.startswith("ukrain") or lang in {"uk", "українська"}


def router_language_hint(state: Any) -> str:
    """The intent router's payload line on the uk UI; '' on any other.

    "…" is valid Ukrainian and valid Russian: the UI's
    language breaks that tie, and the router alone decides.
    """
    from app.agents.shared.constants import UI_LOCALE_KEY

    if str(state.get(UI_LOCALE_KEY) or "").casefold() != "uk":
        return ""
    return (
        "UI LANGUAGE: Ukrainian (the app is shown in Ukrainian). It only breaks a tie: when every "
        "word of the CURRENT COMMAND is also a valid Ukrainian word (\"напиши один пост про чай\"), "
        "set reply_language to \"Ukrainian\". One word that exists only in Russian (\"сгенерируй\", "
        "\"сделай\", \"восстановить\", \"кофе\") makes it \"Russian\"; a command in any other "
        "language keeps its own language.\n"
    )


def assistant_instructions_block(state: Any) -> str:
    """The creator's saved Assistant Instructions for the router, fenced, or "": they may
    name the language every reply goes in (``instructed_reply_language``)."""
    from app.agents.shared.fence import fence
    from app.agents.shared.preference_helpers import _get_preference_section

    text = _get_preference_section(state, "assistant_preferences")
    if not text:
        return ""
    return ("=== CREATOR'S ASSISTANT INSTRUCTIONS (saved; read them only for instructed_reply_language):\n"
            f"{fence('user-provided-instructions', text)}\n===\n")


def proven_language(state: Any, language: str, quote: str) -> str:
    """The router's ``reply_language``, kept when evident (d): Russian
    only with its Russian-only word quoted from this turn's message. On GPT-6 Luna
    the router read «…» into "…" and wrote the
    posts and the reply in Russian. Unproven, the reply takes the UI's language
    (the language the user sees), else none this turn (the chat's kept one stays):
    never a third language. A quote is the model's read, checked as a span."""
    from app.agents.shared.constants import UI_LOCALE_KEY
    from app.agents.shared.turn_quotes import quoted_this_turn

    if language.strip().casefold() not in {"russian", "ru"} or quoted_this_turn(state, quote):
        return language
    ui = {"uk": "Ukrainian", "en": "English"}.get(str(state.get(UI_LOCALE_KEY) or "").casefold(), "")
    logger.warning("[GRAPH] router language Russian unproven (quote %r): %s", quote, ui or "kept")
    return ui


def turn_uk_ru_language(state: Any) -> Optional[str]:
    """"Ukrainian" or "Russian" when the router read one of them in THIS turn's command."""
    language = str(state.get(TURN_LANGUAGE_KEY) or "").strip().casefold()
    return {"ukrainian": "Ukrainian", "uk": "Ukrainian", "russian": "Russian", "ru": "Russian"}.get(language)


def reply_language(state: Any) -> str:
    """The language this turn's reply should be in (English name)."""
    return (state.get(REPLY_LANGUAGE_KEY) or DEFAULT_REPLY_LANGUAGE).strip()


def known_reply_language(state: Any) -> str:
    """The reply's language when the chat has one to name, for a model's own reply: the
    router's read, kept across a turn with no words to tell by (a bare link), else the
    app's UI language; '' for neither. A tool's English "say …" line named "the user's
    language" and GPT-6 Luna said it in Russian to a Ukrainian user."""
    from app.agents.shared.constants import UI_LOCALE_KEY

    kept = str(state.get(REPLY_LANGUAGE_KEY) or "").strip()
    if kept:
        return kept
    return {"uk": "Ukrainian", "en": "English"}.get(str(state.get(UI_LOCALE_KEY) or "").casefold(), "")


async def localize_reply(
    state: Any, text: str, verbatim: Optional[Mapping[str, str]] = None, model_written: bool = False,
) -> str:
    """``text`` in the turn's reply language, ``verbatim`` slots filled after.

    ``model_written``: ``text`` holds a line a model wrote (a planner's question or
    error), in whatever language it chose — GPT-6 Luna asked an English user "…".
    It goes through the
    translator into English too (a model read); code's own English skips it.

    ``verbatim`` maps a placeholder present in ``text`` (e.g. ``[[POSTS]]``) to
    content that must never be translated — the user's own post bodies. The
    model only sees the placeholder; a translation that drops or repeats one is
    discarded for the English text. So is one with another count of non-empty
    lines than ``text`` (a structural count, never words), after one retry: a
    GPT-6 Luna translation merged two lines and the cache served it to every
    identical message. Only an accepted translation is cached.
    """
    language = reply_language(state)
    # Code's quoted words leave the line first: no label, command, name, translator or cache ever reads them.
    text, quotes = quote_slots(text, verbatim or ()) if text else (text, {})
    commands = command_labels(language if not _is_english(language) else "english", text or "")
    if text and not commands:
        text = _commands_in_english(text)
    buttons = {**button_labels(state, text or ""), **commands, **quotes}  # a quote said twice: one slot, twice
    if text and not (_is_english(language) and not model_written):
        text, names = account_slots(state, text)  # names and handles stay as they are
        buttons.update(names)  # counted as buttons: a name said twice is two slots
    pinned = {key: unmark(value) for key, value in dict(verbatim or {}).items()}  # a pinned line's quotes, plain
    slots = {**buttons, **pinned}

    def fill(message: str) -> str:
        # Every slot in one pass, the quotes' too: a filled value is never read again, so a post's own "[[…]]"
        # stays its words — and a body is never scanned for another slot.
        if not slots:
            return message
        for slot in commands:  # a command's label carries its own quotes: the translator's pair around it goes
            message = re.sub(r"[«\"“„]\s*" + re.escape(slot) + r"\s*[»\"”]", slot, message)
        return re.sub("|".join(map(re.escape, sorted(slots, key=len, reverse=True))),
                      lambda m: slots[m.group(0)], message)

    if not text or not text.strip() or (_is_english(language) and not model_written):
        return fill(text)
    language = language if not _is_english(language) else "English"
    if not re.search(r"\w", _SLOT_RE.sub("", text)):
        # Nothing but pinned placeholders: already in the user's language.
        return fill(text)

    lines = _line_count(text)

    def usable(translated: str) -> bool:
        return bool(translated) and _line_count(translated) == lines and all(
            translated.count(key) == (text.count(key) if key in buttons else 1) for key in slots)

    key = _cache_key(language, text)
    cached = await _cached(key)
    if cached and usable(cached):
        return fill(cached)
    from app.agents.shared.constants import RUN_SCOPE_KEY

    by_line = bool(state.get(RUN_SCOPE_KEY))  # a chat v2 action's lines (speed)
    if by_line:
        known = await _known_lines(language, text)
        if known is not None and usable(known):
            logger.info("[GRAPH] localize_reply: every line known, no call")
            return fill(known)
    translated = await _translate(language, text, usable)
    if translated is None:
        return fill(_commands_in_english(text))  # the English text says its command in English
    await _remember(key, translated)
    if by_line:
        await _remember_lines(language, text, translated)
    return fill(translated)


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


async def _known_lines(language: str, text: str) -> Optional[str]:
    """``text`` with each non-empty line taken from the line cache (:func:`_remember_lines`), its blank
    lines kept; None when one line is not known. A status reply is code's lines, one per fact: most recur
    across turns ("Written for your X account …"), so a reply of known lines makes no call (the
    translator's 1.5-1.9 s on every v2 action with a Ukrainian user)."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            out.append(line)
            continue
        hit = await _cached(_cache_key(language, f"line\0{line.strip()}"))
        if not hit or _line_count(hit) != 1:
            return None
        out.append(hit.strip())
    return "\n".join(out)


async def _remember_lines(language: str, text: str, translated: str) -> None:
    """Each line of an accepted translation cached on its own, by its source line (same count of non-empty
    lines: :func:`localize_reply`'s ``usable``)."""
    source, target = _lines(text), _lines(translated)
    if len(source) != len(target):
        return
    for line, done in zip(source, target):
        await _remember(_cache_key(language, f"line\0{line}"), done)


_TAG_RE = re.compile(r"<translation>(.*?)(?:</translation>|$)", re.S)


def _tagged(answer: str) -> str:
    """The translation in ``answer``: its last ``<translation>`` block, else the whole answer. Haiku corrected
    itself mid-answer ("…"): the extra lines
    failed the line count twice and a Ukrainian chat got the English receipt."""
    blocks = _TAG_RE.findall(answer or "")
    return (blocks[-1] if blocks else answer or "").strip()


async def _translate(language: str, text: str, usable: Any) -> Optional[str]:
    """One translation of ``text`` that ``usable`` accepts (one retry), else None (the English stays)."""
    from app.services.llm import get_llm_client

    for attempt in range(1, _TRANSLATE_ATTEMPTS + 1):
        try:
            response = await get_llm_client().complete_result(
                _TRANSLATE_PROMPT.format(
                    language=language,
                    terms=_TERMS.get(language.strip().lower(), ""),
                    text=text,
                ),
                model=TRANSLATE_MODEL,
                purpose="reply_language",
                max_tokens=1024,
                timeout=_TRANSLATE_TIMEOUT,
            )
            translated = _tagged(response.text or "")
        except Exception as exc:  # noqa: BLE001 — any failure keeps the English reply
            logger.warning("[GRAPH] localize_reply to %s failed, English kept: %r", language, exc)
            return None
        if usable(translated):
            return translated
        logger.warning(
            "[GRAPH] localize_reply to %s returned an unusable reply (%d of %d lines kept, attempt %d)",
            language, _line_count(translated), _line_count(text), attempt,
        )
    logger.warning("[GRAPH] localize_reply to %s: no usable reply, English kept", language)
    return None
