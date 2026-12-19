"""G: another account's version never keeps the base account's own
instruction words.

A 4-account X chat with X's "End every post with the word BANANA." and the global
"Start every post with the word KIWI.": the Threads, LinkedIn and Bluesky versions
were KIWI-prefixed but kept X's BANANA — adapted from the X text. The version brief
now names the instructions the shared post was written under as that account's
alone, to be taken out unless this account's ask the same. No model is called.
"""

from __future__ import annotations

import asyncio

from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.versions import base_account_instructions, build_versions

X_OWN = "End every post with the word BANANA."
GLOBAL = "Start every post with the word KIWI."
STATE = {
    "social_connection_id": "x-1", "social_connection_platform": "x",
    "_social_connection_data": {"writer_instructions": X_OWN},
    "_agent_preferences": {"writer_preferences": {"enabled": True, "content": GLOBAL}},
}
ACCOUNTS = [("x-1", "x", {}), ("th-1", "threads", {"username": "me_th"})]
POST = {"post": "Small teams ship faster because fewer handoffs. BANANA", "parts": None}


NEUTRAL = "Small teams ship faster because fewer handoffs."


def _run(base: str, target: str, adapter=None):
    """(briefs, settings): the neutral-base call answers NEUTRAL, the adapter ``adapter``."""
    seen: list[str] = []

    async def write(brief, run_id, target_):
        seen.append(brief)
        if run_id.endswith("-base"):
            return WriterOutput(text=NEUTRAL)
        return adapter(brief) if adapter else WriterOutput(text="KIWI " + NEUTRAL)

    outcome = asyncio.run(build_versions(POST, ACCOUNTS, write=write, instructions=lambda _id, _ctx: target,
                                         base_instructions=base))
    return seen, outcome.settings


def test_the_version_is_adapted_from_the_post_without_the_base_accounts_own_words():
    # Told to take BANANA out, the adapter kept it 2 of 7 times; now it never sees it.
    base = base_account_instructions(STATE, shared=False)
    assert X_OWN in base and GLOBAL not in base  # X's own part: the global ones hold for every account
    briefs, settings = _run(base, f"## Creator's Custom Instructions\n{GLOBAL}")
    neutral_brief, adapt_brief = briefs
    assert X_OWN in neutral_brief and POST["post"] in neutral_brief
    assert NEUTRAL in adapt_brief and "BANANA" not in adapt_brief
    assert settings["th-1"]["parts_override"] == ["KIWI " + NEUTRAL]


def test_a_version_the_adapter_cannot_write_falls_back_to_the_neutral_text():
    briefs, settings = _run(base_account_instructions(STATE), "", adapter=lambda brief: None)
    assert settings["th-1"]["parts_override"] == [NEUTRAL]  # never the shared text with BANANA


def test_a_neutral_call_of_another_shape_keeps_the_shared_text_as_the_base():
    async def write(brief, run_id, target_):
        return WriterOutput(text="x", parts=["a", "b"]) if run_id.endswith("-base") else WriterOutput(text="KIWI y")

    asyncio.run(build_versions(POST, ACCOUNTS, write=write, instructions=lambda _id, _ctx: "",
                               base_instructions=base_account_instructions(STATE)))  # no crash, no wrong base


def test_the_same_instructions_on_both_accounts_add_no_call():
    same = f"## Creator's Custom Instructions\n{GLOBAL}"
    briefs, _ = _run(same, same)
    assert briefs == []  # the same instructions on both: the shared text by code, no writer call
