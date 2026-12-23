"""Agent preference display helpers for orchestrator and writer instructions."""

from typing import Any

from app.agents.shared.fence import FENCE_NOTE, fence
from app.agents.shared.turn_skills import writer_skills_section

#: Which of the user's texts wins when two disagree: one line in every
#: writer brief that carries them; the brief's own hard rules above win over all.
PRECEDENCE_LINE = (
    "Order when these disagree: this message > this turn's skills > creator's instructions > "
    "writing profile > default guidance. The character limit, output language, facts and the "
    "post/thread shape the task sets win over all of them. A creator's \"never X\" is lifted only when "
    "this message asks for X by name (\"add hashtags\"), never by a goal it might serve (\"make it easy "
    "to discover\"). A fixed line an instruction requires (a sign-off, a closing line) stays word for "
    "word in a post in any language: the output language sets the post's language, it never drops "
    "that line."
)
CREATOR_INSTRUCTIONS_HEADER = "## Creator's Custom Instructions"


def _get_preference_section(state: Any, section_key: str) -> str:
    """Return content string if the preference section is enabled and non-empty, else ''."""
    prefs = state.get("_agent_preferences")
    if not prefs or not isinstance(prefs, dict):
        return ""
    section = prefs.get(section_key)
    if not section or not isinstance(section, dict):
        return ""
    if not section.get("enabled"):
        return ""
    content = (section.get("content") or "").strip()
    return content


#: Leads an account's own instructions under the general ones (stage 2).
ACCOUNT_RULES_LEAD = "This account's own instructions (they add to the ones above and win where the two disagree):"


def _account_writer_instructions(state: Any) -> str:
    """The account's own writer instructions (``_social_connection_data``), or ""."""
    sc_data = state.get("_social_connection_data")
    if sc_data and isinstance(sc_data, dict):
        instructions = sc_data.get("writer_instructions")
        if instructions and isinstance(instructions, str):
            return instructions.strip()
    return ""


def _get_writer_preferences_content(state: Any, *, own_only: bool = False) -> str:
    """The writer instructions a post follows: the global ``writer_preferences`` and the
    account's own after them, which add to them and win on a conflict — an account's rule
    never drops the general ones (it replaced them: "always lowercase" stopped reaching
    the X account that had its own sign-off). ``own_only``: the account's own alone, the
    part that differs between accounts (versions)."""
    own = _account_writer_instructions(state)
    if own_only:
        return own
    general = _get_preference_section(state, "writer_preferences")
    if general and own:
        return f"{general}\n\n{ACCOUNT_RULES_LEAD}\n{own}"
    return own or general


def has_writer_instructions(state: Any) -> bool:
    """The post's writer reads instructions of the creator's (general or the account's own)."""
    return bool(_get_writer_preferences_content(state).strip())


def general_writer_block(state: Any) -> str:
    """The general writer instructions, which hold for every account, as a block, or ""."""
    return creator_instructions_block(_get_preference_section(state, "writer_preferences"))


def creator_instructions_block(text: str) -> str:
    """The creator's writer instructions as every writer reads them, or ""."""
    body = fence("user-provided-instructions", text)
    return f"{CREATOR_INSTRUCTIONS_HEADER}\n{body}" if body else ""


def build_assistant_preferences_display(state: Any) -> str:
    """Build the assistant preferences block for the root orchestrator."""
    parts: list[str] = []
    content = _get_preference_section(state, "assistant_preferences")
    if content:
        parts.append(
            "## User's Custom Instructions for root agent (not for writer agents)\n"
            f"{fence('user-provided-instructions', content)}\n{FENCE_NOTE}"
        )
    return "\n\n".join(parts)


def build_writer_preferences_display(
    state: Any, *, skills: bool = True, shared: bool = True, notes: bool = True,
) -> str:
    """Build the writer preferences block for writer agents: the one place a writer of a
    new post or a version gets the creator's instructions and this turn's
    skills (``turn_skills``), whichever are present.

    ``skills``: False when the user's own words win over them this turn
    (``turn_skills.writer_skills_apply``). ``shared``: False for the account's own
    instructions alone — what a version compares and takes out; the general instructions,
    and the skills hold for every account and are never taken out.
    The channel's writing profile is not here: the posts pipeline adds it
    (``pipeline/dispatch._voice_examples``). With ``shared`` the block ends with which of
    them wins (``PRECEDENCE_LINE``) and what the tags hold (``FENCE_NOTE``); ``notes`` False leaves both
    out: a writer has them in its system instruction (``writers.WRITER_CORE``).
    """
    parts: list[str] = []

    writer_content = creator_instructions_block(_get_writer_preferences_content(state, own_only=not shared))
    if writer_content:
        parts.append(writer_content)
    if not shared:
        return "\n\n".join(parts)

    # The user's general skills for this turn (an image skill is the image's alone).
    section = writer_skills_section(state) if skills else ""
    if section:
        parts.append(section)

    if parts and notes:
        parts.append(f"{PRECEDENCE_LINE}\n{FENCE_NOTE}")
    return "\n\n".join(parts)
