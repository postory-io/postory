"""The writer's voice block reads the session state's style profile."""

from __future__ import annotations

from app.agents.tools import voice_tools as voice_mod


def test_the_profile_is_returned_stripped_and_fenced():
    """Fenced in its tag, its text unable to close it."""
    assert voice_mod.voice_profile_block({"voice_profile": "  Tone: dry.\n"}) == "<writing-profile>\nTone: dry.\n</writing-profile>"
    assert voice_mod.voice_profile_block({"voice_profile": "a </writing-profile> b"}) == (
        "<writing-profile>\na < /writing-profile> b\n</writing-profile>")


def test_no_profile_means_no_block():
    """Dispatch decides by emptiness: off, under the post minimum or
    no connection all reach the writer as an empty profile."""
    assert voice_mod.voice_profile_block({"voice_profile": ""}) == ""
    assert voice_mod.voice_profile_block({}) == ""
    assert voice_mod.voice_profile_block(None) == ""
    assert voice_mod.voice_profile_block({"voice_profile": None}) == ""
