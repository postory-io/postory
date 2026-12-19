"""Every writer of new wording gets the account's writing profile.

A chat edit's ``rewrite`` (one post, one network's version, a thread rewrite through the
edit writer), the assistant's typed instruction and Improve read it; polish, translate,
the one-tap Fix, Translate and Cut to N keep the user's words and their prompts stay as
they were. The switch and the 10-post gate are ``usable_voice_text``'s: off, under the
gate or no profile reach every builder as an empty profile. No model is called.
"""

from __future__ import annotations

import json

import pytest

from app.agents.graph.pipeline.edit_briefs import _build_edit_brief, edit_profile
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.network_edit import NetworkScope
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.tools.voice_tools import REWRITE_PROFILE_HEADER, post_voice_profile, rewrite_profile_block
from app.services.sessions.accounts import CONTEXTS_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_edit_loop import WRITER_SLUG, _pinned_model_config  # noqa: F401 — autouse

MAIN = "acc-main"
OTHER = "acc-threads"
MAIN_PROFILE = "Tone: dry.\nCasing: all lowercase."
OTHER_PROFILE = "Tone: warm.\nEmoji: one per post."


def fenced(profile: str) -> str:
    """The profile as a brief carries it: fenced in its tag."""
    return f"<writing-profile>\n{profile}\n</writing-profile>"


def _state(main_profile=MAIN_PROFILE, other_profile=OTHER_PROFILE, **extra):
    state = {
        "social_connection_id": MAIN,
        "social_connection_platform": "x",
        "_social_connection_data": {"voice_profile": main_profile},
        "social_connection_ids": [MAIN, OTHER],
        CONTEXTS_KEY: {OTHER: {"platform": "threads", "voice_profile": other_profile}},
        "posts": [],
        "archived_posts": [],
    }
    state.update(extra)
    return state


def _op(kind="rewrite", **kw):
    return EditOperation(post_id="p1", op=kind, instruction=kw.pop("instruction", "make it casual"), **kw)


# --- the block -------------------------------------------------------------------

def test_the_rewrite_block_carries_the_profile_and_is_empty_without_one():
    block = rewrite_profile_block("  Tone: dry.\n")
    assert block.startswith(f"{REWRITE_PROFILE_HEADER}\nTone: dry.\n")
    assert "never as a new feeling, claim or fact" in block  # a profile phrase is style, never a claim
    assert rewrite_profile_block("") == "" and rewrite_profile_block(None) == ""


# --- whose profile -----------------------------------------------------------------

def test_a_post_on_the_main_account_reads_the_main_profile():
    assert post_voice_profile(_state(), {"id": "p1"}) == fenced(MAIN_PROFILE)
    assert post_voice_profile(_state(), {"id": "p1", "social_connection_id": MAIN}) == fenced(MAIN_PROFILE)


def test_a_post_on_another_chat_account_reads_that_accounts_profile():
    assert post_voice_profile(_state(), {"id": "p1", "social_connection_id": OTHER}) == fenced(OTHER_PROFILE)


def test_one_networks_version_reads_its_accounts_profile():
    assert post_voice_profile(_state(), {"id": "p1"}, OTHER) == fenced(OTHER_PROFILE)


def test_a_post_on_an_account_outside_the_chat_loads_its_context(monkeypatch):
    seen = []

    def load(state, account_id):
        seen.append(account_id)
        return {"voice_profile": "Tone: loud."}

    monkeypatch.setattr("app.agents.graph.pipeline.destination_account._load_context", load)
    assert post_voice_profile(_state(), {"id": "p1", "social_connection_id": "acc-far"}) == fenced("Tone: loud.")
    assert seen == ["acc-far"]


def test_switch_off_or_under_the_gate_reads_as_no_profile():
    """``session_connection_state`` leaves ``voice_profile`` "" when the switch is off or
    the account has under 10 posts (``usable_voice_text``): no profile, no block."""
    state = _state(main_profile="", other_profile="")
    assert post_voice_profile(state, {"id": "p1"}) == ""
    assert post_voice_profile(state, {"id": "p1"}, OTHER) == ""


# --- the edit brief ----------------------------------------------------------------

def test_only_a_rewrite_reads_the_profile():
    post = {"id": "p1"}
    assert edit_profile(_state(), post, _op("rewrite")) == fenced(MAIN_PROFILE)
    assert edit_profile(_state(), post, _op("polish")) == ""
    assert edit_profile(_state(), post, _op("translate", target_language="Ukrainian")) == ""
    scope = NetworkScope("threads", [OTHER], ["text"], 500)
    assert edit_profile(_state(), post, _op("rewrite"), scope) == fenced(OTHER_PROFILE)


def test_a_rewrite_brief_holds_the_profile_above_the_post():
    brief = _build_edit_brief(_op("rewrite"), "the post", "Keep the language.", "", MAIN_PROFILE)
    assert f"{REWRITE_PROFILE_HEADER}\n{MAIN_PROFILE}\n" in brief
    assert brief.index(REWRITE_PROFILE_HEADER) < brief.index("## Current post text")
    assert brief.endswith("## Current post text\nthe post")  # the guidelines: the system instruction


def test_a_rewrite_brief_without_a_profile_is_as_before():
    assert REWRITE_PROFILE_HEADER not in _build_edit_brief(_op("rewrite"), "the post", "n", "", "")


@pytest.mark.parametrize("op", [_op("polish"), _op("translate", target_language="Ukrainian")])
def test_polish_and_translate_briefs_never_change(op):
    assert _build_edit_brief(op, "the post", "n", "", MAIN_PROFILE) == _build_edit_brief(op, "the post", "n")


def _reply(text):
    return json.dumps({"text": text, "parts": None})


async def test_the_edit_writer_gets_the_profile_of_the_posts_account():
    post = {"id": "p1", "post": "Shipping beats planning.", "model": WRITER_SLUG, "social_connection_id": OTHER}
    ctx = FakeCtx(_state(posts=[post]), responses=[_reply("shipping wins, always")])
    await _run_edit_op(ctx, _op("rewrite"), 0, persist=False)
    brief = ctx.run_calls[0]["node_input"]
    assert OTHER_PROFILE in brief and MAIN_PROFILE not in brief


async def test_a_polish_writer_gets_no_profile():
    post = {"id": "p1", "post": "Shipping beets planning.", "model": WRITER_SLUG}
    ctx = FakeCtx(_state(posts=[post]), responses=[_reply("Shipping beats planning.")])
    await _run_edit_op(ctx, _op("polish", instruction="fix the typo"), 0, persist=False)
    assert REWRITE_PROFILE_HEADER not in ctx.run_calls[0]["node_input"]


async def test_a_thread_rewrite_through_the_edit_writer_gets_the_profile():
    parts = ["Part one of the thread here.", "Part two of the thread here."]
    post = {"id": "t1", "post": parts[0], "parts": parts, "is_thread": True, "model": WRITER_SLUG}
    ctx = FakeCtx(_state(posts=[post], _turn_message="make it punchier"),
                  responses=[json.dumps({"text": "one!", "parts": ["one!", "two!"]})])
    await _run_edit_op(ctx, EditOperation(post_id="t1", op="rewrite", instruction="make it punchier"),
                       0, persist=False)
    assert f"{REWRITE_PROFILE_HEADER}\n{fenced(MAIN_PROFILE)}" in ctx.run_calls[0]["node_input"]
