"""Say when a language the user did not type this turn writes its posts.

A language the user named once ("…in Spanish") stays the chat's output language
(``planner.remember_chat_language``). A later ask typed in English then came back
in Spanish with nothing saying why. The planner names that language on the plan
(``NormalizedPlan.sticky_language``), dispatch carries it in the turn summary and
finalize adds one line naming it and how to switch. The selected account's
posting language (``plan_language`` step 4) gets the same line, naming the
account. Every input is a structured field — the planner's language and quote
check, the router's ``reply_language`` (else the app's UI locale) — never words
matched in the message.

"Chosen earlier" needs an earlier turn: the chat's remembered language, or a
conversation before this turn the planner could have read it in. A new user's
first message named its language but the planner left its quote empty, and the
reply said "the language you chose earlier".
"""

from typing import Any, Optional

from app.agents.graph.pipeline.plan_language import language_quoted
from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
from app.agents.graph.summaries import NO_PRIOR_CONVERSATION
from app.agents.shared.constants import UI_LOCALE_KEY

# The app's UI locales (``SendMessageRequest.ui_locale``, its primary subtag) by
# the English language name the router writes.
_UI_LOCALE_LANGUAGE = {"en": "English", "uk": "Ukrainian"}


def _norm(language: Optional[str]) -> str:
    return " ".join(str(language or "").split()).casefold()


def _ui_language(state: Any) -> str:
    return _UI_LOCALE_LANGUAGE.get(str(state.get(UI_LOCALE_KEY) or "").casefold(), "")


def _turn_language(state: Any) -> str:
    """The language the router read in this turn's command, else the UI's; '' for neither."""
    return _norm(state.get(TURN_LANGUAGE_KEY)) or _norm(_ui_language(state))


def _chosen_earlier(state: Any, language: str) -> bool:
    """An earlier turn named ``language``: the chat remembers it, or there is an
    earlier turn the planner read it from."""
    if _norm(state.get("_chat_output_language")) == _norm(language):
        return True
    return state.get("_turn_tail") not in (None, "", NO_PRIOR_CONVERSATION)


def sticky_language(
    state: Any,
    plan: Any,
    requested: Optional[str],
    languages: list[Optional[str]],
    configured: bool,
) -> Optional[str]:
    """The earlier language writing this turn's posts unasked, else None.

    ``requested`` is the language the plan writes in from the planner or the chat
    memory; ``languages`` the plan's final languages. None when the session has
    configured languages, this turn named the language, the posts follow another
    source (the selected or rewritten post's own language), or this turn's
    command is in that same language, or no earlier turn exists to have chosen it.
    The router's read of the command decides;
    when it read none (every word looked shared by two languages, a bare link),
    the app's UI language stands in for it, and with neither there is no note.
    """
    if configured or not requested or languages != [requested]:
        return None
    if language_quoted(state, plan.output_language, plan.output_language_quote):
        return None
    if not _chosen_earlier(state, requested):
        return None
    turn_language = _turn_language(state)
    if not turn_language or turn_language == _norm(requested):
        return None
    return requested


def account_language_note(state: Any, account_language: Optional[str]) -> Optional[str]:
    """The account's posting language when it wrote this turn's posts in a language
    other than the command's, else None — read the way ``sticky_language`` is."""
    turn_language = _turn_language(state)
    if not account_language or not turn_language or turn_language == _norm(account_language):
        return None
    return account_language


def sticky_language_line(language: str, reply_language: str, account: Optional[str] = None) -> str:
    """The reply's line for it, in English: finalize localizes the whole reply.

    ``account``: the account's handle when its posting language wrote the posts
    ('' when it has none), None for a language the user chose earlier.
    """
    if account is not None:
        whose = f"your @{account.lstrip('@')} posts" if account else "your account's posts"
        source = f"the language of {whose}"
    else:
        source = "the language you chose earlier"
    return f"Written in {language}, {source} — say \"in {reply_language}\" to switch."
