"""Agent v2's instruction budget: what every chat_agent call sends before the
chat — its static instruction and each tool's declaration — rendered and held under a ceiling in characters.

A prompt or tool that grows past its ceiling is a choice: trim it, or raise the number here with the new measure and
say in the commit what the size bought (the numbers' history: ``git log -p`` of this file). A new kind few chats use
goes to ``rare_kinds.RARE``: its fields load only once a chat needs them.
"""

from __future__ import annotations

import pytest
from google.adk.tools import FunctionTool

from app.agents.graph.agent_v2.apply_tool import ApplyActionsTool
from app.agents.graph.agent_v2.prompt import CHAT_AGENT_STATIC_INSTRUCTION
from app.agents.graph.agent_v2.workflow import CHAT_AGENT_TOOLS

pytestmark = pytest.mark.unit

STATIC_CEILING = 20_060  # 12-28: the creator's own video told as theirs; no fact added to a text they wrote
TOOLS_CEILING = 43_700  # 12-27: a library video watched by its file, a saved one named in the same call
TOOL_CEILINGS = {
    "web_search": 270, "get_my_posts": 1_210, "get_my_performance": 960, "get_received_replies": 440,
    "get_replies_to_answer": 1_000, "propose_replies": 910, "get_calendar": 590,
    "get_free_slots": 410, "get_post_stats": 410,
    "find_calendar_posts": 1_440, "look_at_photo": 1_110, "read_link": 430, "get_post_setup": 625,
    "get_my_settings": 1_520, "get_postory_help": 175, "get_connect_link": 550, "search_mentions": 535,
    "get_my_replies": 935, "get_account_data": 800, "use_skill": 542, "use_connector": 690,  # 12-27: more_tools and tools
    "apply_actions": 27_400,  # 12-27: a video action names what a save_file of its call saves ("$N")
    "watch_video": 760,  # 12-27: a library video by its file too
    "read_document": 770,  # A chat document read by number
}

#: apply_actions with every rare kind loaded.
WHOLE_BATCH_CEILING = 44_560  # 12-27: a video action names the video a save_file of its call saves ("$N")


def _declarations() -> dict[str, str]:
    """Each tool's declaration as the model gets it (JSON)."""
    out = {}
    for tool in CHAT_AGENT_TOOLS:
        tool = tool if hasattr(tool, "_get_declaration") else FunctionTool(tool)
        out[tool.name] = tool._get_declaration().model_dump_json(exclude_none=True)
    return out


def test_the_static_instruction_stays_under_its_ceiling():
    size = len(CHAT_AGENT_STATIC_INSTRUCTION)
    print(f"static instruction: {size} chars (ceiling {STATIC_CEILING})")
    assert size <= STATIC_CEILING


def test_every_tool_declaration_stays_under_its_ceiling():
    declarations = _declarations()
    assert set(declarations) == set(TOOL_CEILINGS), "a tool added or removed: measure it and set its ceiling"
    for name, text in declarations.items():
        print(f"{name}: {len(text)} chars (ceiling {TOOL_CEILINGS[name]})")
        assert len(text) <= TOOL_CEILINGS[name], name
    total = sum(len(t) for t in declarations.values())
    print(f"all tools: {total} chars (ceiling {TOOLS_CEILING})")
    assert total <= TOOLS_CEILING


def test_a_chat_that_loaded_every_rare_kind_stays_under_the_old_size():
    from app.agents.graph.agent_v2.rare_kinds import MANAGE, RARE

    tool = ApplyActionsTool(frozenset({*RARE, MANAGE}))
    assert len(tool._get_declaration().model_dump_json(exclude_none=True)) <= WHOLE_BATCH_CEILING


def test_the_full_product_facts_are_behind_the_help_tool_not_in_the_prompt():
    from app.agents.shared.product_facts import POSTORY_PRODUCT_FACTS

    assert POSTORY_PRODUCT_FACTS not in CHAT_AGENT_STATIC_INSTRUCTION
    assert "get_postory_help" in CHAT_AGENT_STATIC_INSTRUCTION


BOARD_CEILING = 6_760
BIG_BOARD_CEILING = 3_460


def test_the_board_is_listed_whole_under_its_cap_and_the_selected_post_whole_past_it():
    """qa D1: "split post 7 into 3 parts without rewriting" needs the post's own words, never a preview."""
    from app.agents.graph.agent_v2.prompt import board_block

    words = "word " * 198 + "LASTWORD"  # 998 characters: six fit the cap
    full = board_block({"posts": [{"id": f"p{i}", "post": words} for i in range(6)]})
    print(f"board at the cap: {len(full)} chars (ceiling {BOARD_CEILING})")
    assert full.count("LASTWORD") == 6 and len(full) <= BOARD_CEILING
    big_posts = [{"id": f"p{i}", "post": "word " * 299 + f"END{i}"} for i in range(6)]
    big = board_block({"posts": big_posts, "selected_post_id": "p2"})
    print(f"a larger board: {len(big)} chars (ceiling {BIG_BOARD_CEILING})")
    assert "END2" in big and "END1" not in big and len(big) <= BIG_BOARD_CEILING
    # Any other post of a long board is read whole through get_post_setup; a board in full says nothing.
    from app.agents.graph.agent_v2.prompt import BOARD_CUT_LINE

    assert BOARD_CUT_LINE in big and "get_post_setup" in BOARD_CUT_LINE and BOARD_CUT_LINE not in full
