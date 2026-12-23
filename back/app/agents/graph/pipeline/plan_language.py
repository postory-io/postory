"""Which language a create turn's posts are written in.

Split out of ``planner.py`` on the 500-line rule: ``normalize_plan`` decides the
plan's shape, this module its language. The order, first match wins:

1. a language this message itself names, over the buttons for its request alone (:
   func:`language_in_message`, the misread quotes of checked in ``language_check``);
   then the session's configured ones;
2. a language the user asked for — the planner's ``output_language``, else the
   one an earlier turn named (``_chat_output_language``);
3. a Recreate or a details rewrite: the post's own language;
4. the selected account's posting language for a new post (CREATE, FROM_LINK,
   FROM_TEXT; FORMAT keeps the user's own text's language);
5. the router's uk/ru read of this turn's command — left to the brief, which names it, when the creator's
   writing instructions may name another (``briefs._instructed_language``);
6. none: the writer follows the request.

Every input is a structured field.
"""

import logging
from typing import Any, Optional

from app.agents.generation_turn import field_of, is_field, words_choose
from app.agents.graph.pipeline.account_language import account_posting_language
from app.agents.graph.reply_language import turn_uk_ru_language
from app.agents.shared.preference_helpers import has_writer_instructions
from app.agents.shared.turn_quotes import AGENT_READ, quoted_this_turn, said_in_message
from app.agents.tools.post_language import post_language
from app.agents.tools.post_limits import writing_state
from app.agents.generation_turn import turn_languages

logger = logging.getLogger(__name__)

# The sub-modes that write a new post: the account's language applies to them.
ACCOUNT_LANGUAGE_MODES = ("CREATE", "FROM_LINK", "FROM_TEXT")


def _language_names(state: Any, output_language: Optional[str] = None) -> list[Optional[str]]:
    """The configured languages (a ``generate_post`` request's, else the session's), which win over a language asked for
    earlier in the chat; else that one; else [None] (writer follows this request).
    """
    val = turn_languages(state)
    if isinstance(val, dict):
        val = [val]
    names = (
        [item.get("name") for item in val if isinstance(item, dict) and item.get("name")]
        if isinstance(val, list) else []
    )
    return names or [output_language or None]


def account_language_line(state: Any) -> str:
    """The create planner's line naming the chat account's posting language: with
    nothing saying it, the planner read a Ukrainian-typed request as a request for Ukrainian."""
    language = account_posting_language(state)
    if not language:
        return ""
    return (f"Account posting language: {language} — new posts are written in it unless the User "
            "message names another language for them.\n")


def language_quoted(state: Any, language: Optional[str], quote: Optional[str]) -> bool:
    """The planner's language is backed by this turn's own words (its quote), or is a ``generate_post`` request's
    field."""
    return bool(language) and (is_field(state, "language", language) or quoted_this_turn(state, quote, asked_ok=True))


def language_in_message(state: Any, plan: Any) -> Optional[str]:
    """The plan's language when the words naming it stand in the message typed this turn: no skill's, earlier
    message's or asked request's. None where the words choose nothing (``generation_turn.words_choose``)."""
    language = getattr(plan, "output_language", None)
    if not language or not words_choose(state):
        return None
    quote = getattr(plan, "output_language_quote", None)
    return language if quote == AGENT_READ or said_in_message(state, quote) else None


def remember_chat_language(state: Any, language: Optional[str], quote: Optional[str]) -> None:
    """Save a language this turn's message names for later post creation (never a request's field)."""
    if not field_of(state, "language") and language_quoted(state, language, quote):
        state["_chat_output_language"] = language.strip().title()


def post_languages(
    state: Any,
    plan: Any,
    requested_language: Optional[str],
    selected_post: Optional[dict],
    selected_recreate_source_language: bool,
    rewrite_posts: list[dict],
    recreating: bool,
) -> tuple[list[Optional[str]], Optional[str]]:
    """(the plan's languages, the account language when step 4 decided them).

    ``requested_language``: step 2's language; ``recreating``: the plan rewrites
    the selected post from its text (step 3 reads that post).
    """
    named = language_in_message(state, plan)
    languages = [named] if named else _language_names(state, requested_language)
    # The selected post knows the language it was written in: ask for it outright,
    # rather than leaving "the same language as the selected post" to the writer,
    # which read a uk UI into it in 1 of 2 runs. Unknown (an edited or an
    # older post): the writer reads the source post, as before.
    source_language = (
        post_language(selected_post)
        if selected_recreate_source_language and languages == [None] else None
    )
    if source_language:
        languages = [source_language]
    # A rewrite stays in the language its post was written in, unless this turn names one.
    if (
        rewrite_posts and languages == [None]
        and not language_quoted(state, plan.output_language, plan.output_language_quote)
    ):
        rewrite_language = post_language(rewrite_posts[0])
        if rewrite_language:
            languages = [rewrite_language]
    if languages != [None] or recreating:
        return languages, None
    # Nobody named a language: a new post for an account is in the language that
    # account posts in, not the chat's (a uk chat, an en account).
    account_language = (
        # The account the posts are written for: a post for Threads in an X chat.
        account_posting_language(writing_state(state)) if plan.sub_mode in ACCOUNT_LANGUAGE_MODES else None
    )
    if account_language:
        logger.info(f"[GRAPH] normalize_plan: no language named -> the account's {account_language}")
        return [account_language], account_language
    from app.agents.graph.pipeline.writers import sees_brief_only

    # No language from anywhere: the writer follows the message — but "…"
    # is Ukrainian and Russian alike, and the writer left alone picked
    # the other one. When the router read this turn's command as Ukrainian or
    # Russian (the uk UI as a hint), the posts follow it on every UI, so they and
    # the reply speak one language.
    if plan.sub_mode in ("CREATE", "FROM_LINK"):
        tie_language = turn_uk_ru_language(state)
        if tie_language and sees_brief_only(state) and has_writer_instructions(writing_state(state)):
            return languages, None  # the brief names the turn's language, and their instructions' one over it
        if tie_language:
            logger.info(f"[GRAPH] normalize_plan: uk/ru command -> router language {tie_language}")
            return [tie_language], None
    return languages, None
