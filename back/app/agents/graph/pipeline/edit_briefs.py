"""Edit briefs: what a writer is told when changing an EXISTING post.

Split out of ``edits.py`` on the 500-line rule. Pure assembly — no state
mutation, no LLM calls — so the branch module keeps only the planner, the
per-op run loop and the dispatch node.

The polish/rewrite split lives here because it is entirely a matter of what the
brief says: polish quotes the post back and forbids touching anything the
instruction did not name, which is the only thing standing between "fix the
grammar" and a post the user did not write.
"""

from typing import Any, Optional

from app.agents.graph.pipeline.lean_length import keeps_room
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.tools.post_limits import counting_note
from app.agents.tools.voice_tools import post_voice_profile, rewrite_profile_block
from app.agents.shared.post_guidelines import writer_rules
from app.agents.shared.preference_helpers import build_writer_preferences_display
from app.agents.shared.turn_skills import writer_skills_section
from app.services.post_formats import PostFormatCard

# Ops that overwrite the post in place (as opposed to translate, which creates a
# sibling). Both must survive the same shape checks.
CONTENT_EDIT_OPS = frozenset({"polish", "rewrite"})

# How thread parts are delimited when a whole thread goes to one writer.
PART_BREAK = "\n\n---PART BREAK---\n\n"

KEEP_LANGUAGE = "Keep the post in its original language unless the instruction says otherwise."


def _current_text_block(post: dict[str, Any]) -> tuple[str, Optional[list[str]]]:
    parts = post.get("parts")
    if parts and len(parts) > 1:
        return post.get("post", ""), list(parts)
    return post.get("post", ""), None


def _longest(content: str, parts: Optional[list[str]], platform: Optional[str] = None) -> int:
    """Length of the longest text the char limit is checked against, as ``platform`` counts it."""
    from app.agents.tools.post_limits import counting_platform
    from app.services.post_length import post_length

    return max(post_length(counting_platform(platform), t) for t in (parts or [content]))


def _limit_section(char_limit: int, char_desc: Optional[str], platform: Optional[str], source_len: int,
                   network: bool = False) -> str:
    """The edit brief's character-limit section (split out of ``edits._run_edit_op``). ``network``: the limit is
    the network's maximum, not a number of the user's (``lean_length.is_network_limit``)."""
    section = (
        f"\n\n## Character limit: ABSOLUTE RULE\nThe result must be at most {char_limit} "
        f"characters ({char_desc}){', a maximum, never a target' if network else ''}; "
        "for a thread this applies PER PART."
        f"{counting_note(platform)}"
        + (f" Aim for under {max(char_limit - 20, 1)}.\n" if keeps_room(char_limit, network) else "\n") +
        "If applying the instruction would push the post over this limit (e.g. you are "
        "ADDING something like a CTA or a line to an already-long post), you MUST make room: "
        "tighten wording, cut filler, or drop the least important sentence, while preserving "
        "the core message AND the requested change. Staying within the limit takes priority "
        "over keeping every original word."
    )
    if source_len > char_limit:
        # The limit can be tightened (or set for the first time) AFTER the post
        # exists, so the source itself is already over. Without this the writer
        # is told to preserve a text that cannot legally be preserved and burns
        # every attempt a few characters over.
        section += (
            f"\n\nThe current text is ALREADY {source_len} characters, over the limit. "
            f"You must cut at least {source_len - char_limit} characters on top of "
            "making room for the requested change."
        )
    return section


def _build_shrink_brief(
    content: str, parts: Optional[list[str]], char_limit: int, char_desc: Optional[str],
    platform: Optional[str] = None, keep: str = "", network: bool = False,
) -> str:
    """Last-attempt brief: cut an already-correct-but-too-long result down to size.
    ``keep``: the edit's instructions and skills (:func:`edit_skills`), whose requirements
    the cut keeps (a fixed ending).

    "Apply the instruction AND fit the limit" is two jobs at once, and a post that
    is ALREADY over the limit makes it unsolvable by re-rolling — the writer keeps
    landing at the same length. This drops the edit instruction entirely and asks
    for one thing on text that already carries the requested change: make it fit.
    """
    if parts:
        body = PART_BREAK.join(parts)
        shape = (
            f"This is a THREAD of {len(parts)} parts (separated by ---PART BREAK--- below). "
            f"The limit applies PER PART. Return every part in `parts` (ordered, "
            f"{len(parts)} entries) and part 1 in `text`."
        )
    else:
        body = content
        shape = "Return the shortened post in `text` with `parts` set to null."
    return (
        "## Your task\n"
        f"Shorten the text below to at most {char_limit} characters ({char_desc}). "
        f"It is currently {_longest(content, parts, platform)} characters."
        f"{counting_note(platform)} "
        "Change NOTHING else: keep the same language, meaning, and every idea it "
        "contains. Cut filler words, tighten phrasing, and drop the least important "
        "sentence if that is what it takes. Do not add anything.\n"
        f"{shape}\n"
        + (f"Aim for under {max(char_limit - 20, 1)} characters.\n\n" if keeps_room(char_limit, network) else "\n")
        + (f"## Requirements the text already meets — keep them\nKeep what these require of the text "
           f"(a fixed opening or ending, a word, a sign-off) while you cut.\n{keep}\n\n" if keep else "")
        + f"## Text to shorten\n{body}"
    )


def edit_profile(state: Any, post: dict[str, Any], op: EditOperation, scope: Any = None) -> str:
    """The writing profile a ``rewrite`` writes its new wording in: that of
    the account the text is for — one network's version (``scope``, ``network_edit``), else
    the post's own account — or "" for polish and translate, which keep the user's words."""
    if op.op != "rewrite":
        return ""
    return post_voice_profile(state, post, scope.account_ids[0] if scope is not None and scope.account_ids else None)


def edit_writing_state(state: Any, post: Optional[dict], account_id: Optional[str] = None) -> Any:
    """``state`` as the writer of an edited text reads its account: ``account_id`` (one
    network's version), else the post's main account (``post_limits.main_account_id``: its own, else
    the one it was written for), else the chat's main one — as
    ``voice_tools.post_voice_profile`` picks it."""
    from app.agents.graph.pipeline.versions import chat_accounts
    from app.agents.tools.post_limits import account_view, main_account_id

    target = str(account_id or main_account_id(state, post))
    if not target or target == str(state.get("social_connection_id") or ""):
        return state
    for cid, platform, context in chat_accounts(state)[1:]:
        if str(cid) == target:
            return account_view(state, target, platform, context.get("username"), context)
    from app.agents.graph.pipeline.destination_account import _load_context

    context = _load_context(state, target)
    return account_view(state, target, context.get("platform"), context.get("username"), context) if context else state


def edit_skills(state: Any, op: EditOperation, post: Optional[dict] = None, scope: Any = None) -> str:
    """What a content edit's writer follows besides the instruction: a rewrite writes new
    wording, so the creator's instructions for the text's account (a fixed ending they ask
    for stays) and this turn's skills (``build_writer_preferences_display``);
    a polish keeps the user's words, so the skills alone; "" for a
    translation, which keeps the words. The edit logs the skills as applied when this
    carries them (``edits._run_edit_op``). May read the DB (an account outside the chat)."""
    if op.op not in CONTENT_EDIT_OPS:
        return ""
    if op.op == "polish":
        return writer_skills_section(state)
    account_id = scope.account_ids[0] if scope is not None and getattr(scope, "account_ids", None) else None
    return build_writer_preferences_display(edit_writing_state(state, post, account_id), notes=False)


def edit_format_note(op: EditOperation, card: Optional[PostFormatCard]) -> str:
    """The writer's section on the chat's post format, for a content edit of a text that keeps its limit (``card``:
    ``post_limits.fitting_format``): "Make it punchier" split a one-liner in two sentences. A text
    that only happens to be short keeps its own shape, and the user's ask for another shape wins; "" otherwise."""
    if card is None or op.op not in CONTENT_EDIT_OPS:
        return ""
    return (f"## Post format: {card.name}, the user's pick\n{card.instruction}\n"
            "- Where the current text is in this format, the result is too. Tone, wording, length or a correction (punchier, "
            "shorter, bolder, a typo) is changed INSIDE that shape: rework it, never break it in two for "
            "effect.\n"
            "- Another shape only where the instruction names one (a number of sentences, a list, lines): then that "
            "shape.\n"
            "- A current text that is not in this format keeps the shape it has.\n\n")


def _build_edit_brief(
    op: EditOperation, current: str, notes: str, source: str = "", profile: str = "", skills: str = "",
    card: Optional[PostFormatCard] = None,
) -> str:
    """The writer's brief. ``notes`` carries the language + thread-shape rules;
    ``source`` the chat's read source (chat_source.chat_source_block), or '';
    ``profile`` the writing profile of the account the text is for, or '' — read by a
    ``rewrite`` alone: polish and translate keep the user's words (``voice_tools``, S4);
    ``skills`` the creator's instructions and this turn's skills (:func:`edit_skills`), or '';
    ``card`` the post format the text keeps (:func:`edit_format_note`), or None.

    The post body always lands in the trailing "## Current post text" section — the
    polish task refers to it rather than repeating it, so the untrusted text is
    still fenced by exactly one pair of real headers (see test_prompt_assembly).
    The source goes above it, wrapped as untrusted data.
    """
    if op.op == "translate":
        task = (
            f"Translate the post below to {op.target_language or 'the requested language'}. "
            "Preserve the meaning, tone, structure, and formatting (line breaks). "
            "Return the full translated post."
        )
    elif op.op == "polish":
        # Minimal-change edit. This wording is the ONLY thing standing between the
        # user's hand-written post and a generic rewrite of it — the writer has no
        # other signal that the text under "Current post text" is precious. Prod
        # chats show what the alternative costs: a user asked for their own post to
        # "sound ok", got it rewritten from scratch, and left.
        task = (
            f"Edit the post below by applying this instruction and NOTHING else: {op.instruction}\n"
            "This text is the USER'S OWN, not a draft to reinterpret. Change the smallest span "
            "that satisfies the instruction and leave the rest byte-for-byte identical: same "
            "words, same sentence order, same structure, same voice, same line breaks, same "
            "punctuation and emoji. Do not reword, reorder, shorten or 'improve' anything the "
            "instruction did not ask about. An instruction about tone or style (punchier, warmer, "
            "bolder) changes the wording of the sentences that carry it, their facts and meaning kept. "
            "The text comes back unchanged only where the instruction asks for nothing it lacks. "
            "Return the FULL text, edited span included."
        )
    else:
        task = (
            f"Update the post below by applying this instruction EXACTLY: {op.instruction}\n"
            "Keep everything else (meaning, structure, formatting) intact. "
            "Return the FULL updated post text."
        )
    source_section = f"{source}\n\n" if source else ""
    profile_block = rewrite_profile_block(profile) if op.op == "rewrite" else ""
    profile_section = f"{profile_block}\n\n" if profile_block else ""
    skills_section = f"{skills}\n\n" if skills else ""
    return (
        f"## Your task\n{task}\n{notes}\n\n"
        f"{source_section}"
        f"{profile_section}"
        f"{skills_section}"
        f"{edit_format_note(op, card)}"
        f"## Current post text\n{current}"
    )


def edit_rules(op: EditOperation, style: str | None = None) -> str:
    """An edit writer's fixed guidelines, in its system instruction (``writers.WriterBrief``), never in the brief:
    the formatting rules, and the factual-claims rules for a rewrite and a polish; ``style``: the user's
    Writing style (``turn_skills.writing_style``)."""
    return writer_rules(op.op if op.op in CONTENT_EDIT_OPS else "edit", style)
