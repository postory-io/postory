"""The state→prompt rendering layer every graph agent is built on.

These helpers turn the session-state dict into the text interpolated into agent
instructions. They run *inside* instruction builders: an exception here kills the whole
turn before any node runs, and a wrong branch silently changes what the model is told
with no other symptom. What is pinned is the *branching*, not the prose — which fallback
chain wins, which block is rendered vs omitted, which malformed inputs must never raise.

Overlap note: §15 3.5 also owns `app/agents/shared/**` at module level and the existing
`tests/unit/agents/test_state_helpers.py`. Nothing was moved out of that file.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

import app.agents.shared.state_helpers as sh
from app.services.post_formats import resolve_format
from app.agents.shared.preference_helpers import (
    _get_writer_preferences_content,
    build_assistant_preferences_display,
    build_writer_preferences_display,
)

FIXED_UTC = datetime(2026, 7, 22, 12, 0, 0, tzinfo=timezone.utc)


class FrozenDatetime(datetime):
    """Fixed `now()` so the formatted output is exact; subclassing keeps
    `strftime`/`astimezone` real — only the clock is replaced."""
    @classmethod
    def now(cls, tz=None):
        return FIXED_UTC.astimezone(tz) if tz is not None else FIXED_UTC.replace(tzinfo=None)


@pytest.fixture()
def frozen_clock(monkeypatch):
    monkeypatch.setattr(sh, "datetime", FrozenDatetime)


# --- format_local_datetime_for_agent ---------------------------------- #
def test_local_datetime_uses_user_timezone(frozen_clock):
    """The agent reasons about "today" and scheduling from this string. Rendering
    UTC for a UTC+3 user shifts every evening post onto the wrong day."""
    assert (
        sh.format_local_datetime_for_agent({"_timezone": "Europe/Kyiv"})
        == "Wed 2026-07-22 15:00 (Europe/Kyiv)"
    )


@pytest.mark.parametrize(
    "state",
    [
        pytest.param({"_timezone": "Not/AZone"}, id="unknown-iana-name"),
        pytest.param({"_timezone": ""}, id="empty-string"),
        pytest.param({}, id="no-timezone-key"),
        pytest.param(None, id="no-state-at-all"),
    ],
)
def test_local_datetime_falls_back_to_utc_and_never_raises(frozen_clock, state):
    """`_timezone` is browser-supplied. A ZoneInfoNotFoundError on a garbage value
    would abort the turn inside the instruction builder, before any node runs."""
    assert sh.format_local_datetime_for_agent(state) == "Wed 2026-07-22 12:00 (UTC)"


# --- get_config_list --------------------------------------------------- #
@pytest.mark.parametrize(
    "value,expected",
    [
        pytest.param([{"name": "English"}, {"name": "Ukrainian"}], "English, Ukrainian", id="list"),
        # Old sessions stored a single dict; those state blobs are still replayed.
        pytest.param({"name": "English"}, "English", id="legacy-single-dict"),
        pytest.param(None, "not set", id="none"),
        pytest.param("English", "not set", id="bare-string"),
        pytest.param(["English"], "not set", id="list-of-non-dicts"),
    ],
)
def test_get_config_list_shapes(value, expected):
    """`language` drives the per-language writer fan-out. Any shape that is not a
    name list must degrade to "not set" rather than crash the instruction build."""
    assert sh.get_config_list({"language": value}, "language") == expected


# --- the post_type -> post_format -> size fallback chain ------ #
def test_post_type_display_is_the_cards_name_never_the_stored_words():
    """U132: a stored name or description is never trusted — the card by its slug is."""
    state = {"post_type": {"slug": "one_liner", "name": "Anything", "description": "up to 900 symbols"}}
    assert sh.get_post_type_display(state) == "One-Liner"


@pytest.mark.parametrize(
    "state,expected",
    [
        pytest.param({"post_format": {"slug": "listicle"}}, "Listicle", id="post_format-fallback"),
        pytest.param({"size": {"slug": "oneliner"}}, "One-Liner", id="size-fallback-legacy-slug"),
        pytest.param({"post_type": {"slug": "hot_take", "name": "Hot Take"}}, "not set", id="removed"),
        pytest.param({"post_type": "thread"}, "not set", id="plain-string"),
        pytest.param({}, "not set", id="nothing-set"),
    ],
)
def test_post_type_display_fallback_chain(state, expected):
    """Three generations of state schema coexist in live sessions; a removed format is none."""
    assert sh.get_post_type_display(state) == expected


@pytest.mark.parametrize(
    "state,expected",
    [
        pytest.param({"post_type": {"slug": "thread"}}, True, id="thread-slug"),
        pytest.param({"post_type": {"slug": "post"}}, False, id="other-slug"),
        pytest.param({"post_type": "thread"}, False, id="string-not-dict"),
        pytest.param({}, False, id="missing"),
        pytest.param({"size": {"slug": "thread"}}, True, id="size-fallback"),
    ],
)
def test_is_thread_post_type(state, expected):
    """U133 (P0): this flag forces multi-part generation in `normalize_plan`. A false
    positive turns every post into a thread; a false negative silently collapses a
    thread request into a single post."""
    assert sh.is_thread_post_type(state) is expected


# --- _get_char_limit_display ------------------------------------------- #
def test_char_limit_display_is_the_sessions_own_limit():
    """The format's own limit is the brief's HARD LIMIT section, never the config line."""
    assert sh._get_char_limit_display({"char_limit": 280, "post_type": {"slug": "one_liner"}}) == "up to 280 characters"
    assert sh._get_char_limit_display({"post_type": {"slug": "one_liner"}}) == ""


def test_char_limit_display_unset_is_left_out():
    """U135: with neither source set the writer gets no line (its length table sizes the post),
    never a bogus number."""
    assert sh._get_char_limit_display({}) == ""


# --- build_creator_config_display ---- #
def test_creator_config_lists_only_what_is_set_and_no_post_type_catalogue(monkeypatch):
    """A Home chat sets no field — no "not set" lines and no post-type catalogue (its "Personal
    Story" pulled against no-invented-life; the angle slots shape each post), and no DB read."""
    def _boom():
        raise AssertionError("no post-type read")
    monkeypatch.setattr("app.database.SessionLocal", _boom)
    assert sh.build_creator_config_display({}) == ""
    assert sh.build_creator_config_display({"language": [{"name": "English"}]}) == "Languages: English"


def test_creator_config_renders_the_three_config_lines(monkeypatch):
    """These labels are the contract the writer prompt reads; a renamed line leaves
    the model with an unlabelled value it has to guess at."""
    out = sh.build_creator_config_display(
        {
            "language": [{"name": "English"}],
            "char_limit": 280,
        },
        resolve_format("listicle"),
    )
    assert "Languages: English" in out
    assert "Post format: Listicle. " in out and resolve_format("listicle").instruction in out
    assert "Char limit: up to 280 characters" in out
    assert "Posts language" not in out  # no code-guessed language


# --- mode / surface predicates ------------------------------------------ #
@pytest.mark.parametrize(
    "state,expected",
    [
        pytest.param({"surface": "assistant"}, True, id="by-surface"),
        pytest.param({"surface": "posts"}, False, id="posts-surface"),
        pytest.param(
            {"mode": {"slug": "assistant", "name": "Assistant"}}, True, id="pre-split-mode-only"
        ),
        pytest.param(
            {"surface": "posts", "mode": {"slug": "assistant"}}, True, id="mode-wins-when-set"
        ),
        pytest.param({"mode": {"slug": "auto", "name": "Auto"}}, False, id="posts-mode"),
        pytest.param({}, False, id="nothing-set"),
    ],
)
def test_is_assistant_surface(state, expected):
    """U138 (P0): `domain_entry_node` routes the whole turn on this. Misdetecting it
    either sends an Account Assistant question into the posts pipeline (which archives and
    regenerates posts the user never asked about) or strands a post project in a chat
    that cannot write."""
    assert sh.is_assistant_surface(state) is expected


@pytest.mark.parametrize(
    "mode,expected",
    [
        pytest.param({"slug": "assistant"}, True, id="by-slug"),
        pytest.param({"name": "assistant"}, True, id="by-lowercase-name"),
        pytest.param({"name": "Assistant"}, True, id="by-mixed-case-name"),
        pytest.param({"slug": "auto", "name": "Auto"}, False, id="wrong-mode"),
        pytest.param(None, False, id="mode-absent"),
        pytest.param("assistant", False, id="legacy-string-mode"),
    ],
)
def test_is_assistant_mode(mode, expected):
    """U138 (P0): assistant mode is consultant-only. Misdetecting it lets the posts
    pipeline archive and regenerate the user's posts from a question they only asked."""
    assert sh.is_assistant_mode({"mode": mode} if mode is not None else {}) is expected


# --- writer preference resolution ---------------------------------- #
def test_connection_writer_instructions_follow_global_prefs_and_win():
    """per-account writer instructions are the more specific setting: they come after
    the global block and win where the two disagree, and never drop it (stage 2)."""
    state = {
        "_social_connection_data": {"writer_instructions": "  Write like the X account.  "},
        "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Global voice"}},
    }
    text = _get_writer_preferences_content(state)
    assert text.startswith("Global voice") and text.endswith("Write like the X account.")


def test_an_old_writer_preferences_list_never_reaches_a_writer():
    """There is no per-connection list: a stored entry of that shape is read
    by nothing, the global block holds."""
    state = {
        "social_connection_id": "conn-2",
        "_agent_preferences": {
            "writer_preferences_list": [{"connection_id": "conn-2", "enabled": True, "content": "Right account"}],
            "writer_preferences": {"enabled": True, "content": "Global voice"},
        },
    }
    assert _get_writer_preferences_content(state) == "Global voice"


def test_writer_preferences_empty_without_any_source():
    """No connection data, no prefs -> "" so the caller omits the block entirely
    rather than emitting an empty heading the model has to interpret."""
    assert _get_writer_preferences_content({}) == ""
    assert _get_writer_preferences_content({"_agent_preferences": "not-a-dict"}) == ""


# --- preference display blocks ------------------------------------- #
def test_writer_display_renders_the_creators_block():
    """The creator's own instructions, fenced as data. A retired chat preset's
    instructions an old chat still holds in its state are never read."""
    out = build_writer_preferences_display(
        {
            "_agent_preferences": {"writer_preferences": {"enabled": True, "content": "Be terse"}},
            "_preset_instructions": "  Use the launch preset.  ",
        }
    )
    assert "## Creator's Custom Instructions" in out
    assert "<user-provided-instructions>\nBe terse\n</user-provided-instructions>" in out
    assert "launch preset" not in out and "Preset" not in out


def test_writer_display_empty_when_nothing_configured():
    """An empty string keeps the writer prompt byte-for-byte unchanged for users
    who configured nothing — a stray heading is a prompt change for everyone."""
    assert build_writer_preferences_display({}) == ""
    assert build_writer_preferences_display({"_preset_instructions": "   "}) == ""


@pytest.mark.parametrize(
    "section,expected_block",
    [
        pytest.param({"enabled": False, "content": "Ignore me"}, False, id="disabled"),
        pytest.param({"enabled": True, "content": "  "}, False, id="whitespace-only"),
        pytest.param({"enabled": True, "content": "Answer in Ukrainian"}, True, id="enabled"),
        pytest.param(None, False, id="missing-section"),
    ],
)
def test_assistant_display_respects_the_enabled_toggle(section, expected_block):
    """The toggle is a user-facing switch. Honouring `content` while ignoring
    `enabled` means turning instructions off in the UI changes nothing at all."""
    out = build_assistant_preferences_display(
        {"_agent_preferences": {"assistant_preferences": section}}
    )
    if expected_block:
        assert "## User's Custom Instructions for root agent" in out
        assert "Answer in Ukrainian" in out
    else:
        assert out == ""
