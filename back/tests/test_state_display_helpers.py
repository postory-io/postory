"""State → prompt-text rendering: `app/agents/shared/state_helpers.py`.

§15 3.5, rows U179-U199. (The preference-precedence, `WRITER_MODE_RULES` and marker
rows U200-U208 are in `back/tests/test_agent_preference_helpers.py` — same table, split for the
500-line cap.)

These functions have no return-value contract a type checker can defend: they turn a
loosely-typed session-state dict into the text an LLM reads. A wrong branch does not
raise — it produces a prompt that is confidently wrong. The failure shapes worth
paying for are here:

* **a wrong branch that never raises** — `_get_char_limit_display` and
  `resolve_char_limit` disagree about what `char_limit=0` means, and the writer is told one
  thing while the validator enforces another;
* **crashes on legacy/partial state** — old sessions store a bare string where a dict is
  expected, and a playbook can come back with empty lists and `None` counts (U179-U182,
  U195, U197).

Not covered here: `build_selected_platform_hint`, which lives in
`tests/unit/agents/test_state_helpers.py`. The post-type catalogue is gone.
"""

from __future__ import annotations

import zoneinfo

import pytest

from app.agents.shared import state_helpers as sh

from tests.support.time import NOW, freeze

# Warm the tzdata cache OUTSIDE any frozen clock. `format_local_datetime_for_agent`
# swallows every exception and falls back to UTC, so a first-ever `ZoneInfo(...)` load
# happening inside a freezegun block would surface as a confusing "(UTC)" mismatch
# rather than as the real error. ZoneInfo caches by key, so the lookup below is what
# the code under test gets.
_KYIV = zoneinfo.ZoneInfo("Europe/Kyiv")


# --------------------------------------------------------------------------- #
# config / post-type readers over loosely-typed state
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "value,expected",
    [
        ([{"name": "A"}, {"name": "B"}], "A, B"),
        ({"name": "A"}, "A"),                 # legacy single-dict sessions
        (None, "not set"),
        ("English", "not set"),               # a bare string is not a config object
        ([{"no_name": 1}], "???"),
        (["English"], "not set"),
        ([], "not set"),
    ],
)
def test_config_list_renders_every_stored_shape(value, expected):
    """`language` has been a dict, a list of dicts and (in the oldest sessions) a plain
    string. Resuming any of those must not blow up the prompt build."""
    assert sh.get_config_list({"language": value}, "language") == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ({"slug": "one_liner", "name": "Old", "description": "up to 900 symbols"}, "One-Liner"),
        ({"slug": "listicle"}, "Listicle"),
        ({"slug": "hot_take", "name": "Hot Take", "description": "A bold opinion"}, "not set"),
        ({"description": "no slug"}, "not set"),
        ("thread", "not set"),
        (None, "not set"),
    ],
)
def test_post_type_display_shapes(value, expected):
    """The card's name by its slug; a removed format, or a value with no slug, is no format."""
    assert sh.get_post_type_display({"post_type": value}) == expected


def test_post_type_falls_back_through_post_format_then_size():
    """Three generations of the same field coexist in stored sessions. The order is the
    contract — `post_type` wins, then `post_format`, then `size`."""
    assert sh.get_post_type_display({"post_format": {"slug": "listicle"}}) == "Listicle"
    assert sh.get_post_type_display({"size": {"slug": "thread"}}) == "Thread"
    assert sh.get_post_type_display({"size": {"slug": "oneliner"}}) == "One-Liner"  # its old slug
    assert sh.get_post_type_display(
        {"post_type": {"slug": "one_liner"}, "post_format": {"slug": "listicle"}, "size": {"slug": "thread"}}
    ) == "One-Liner"


@pytest.mark.parametrize(
    "value,expected",
    [({"slug": "thread"}, True), ({"slug": "listicle"}, False), ("thread", False), (None, False)],
)
def test_thread_post_type_is_decided_by_slug_only(value, expected):
    """A string `"thread"` must NOT count: this flag switches the whole pipeline into
    multi-part mode, and a legacy string session would silently start emitting threads."""
    assert sh.is_thread_post_type({"post_type": value}) is expected


def test_thread_post_type_reads_the_older_size_field():
    assert sh.is_thread_post_type({"size": {"slug": "thread"}}) is True


# --------------------------------------------------------------------------- #
# char-limit display
# --------------------------------------------------------------------------- #
def test_char_limit_zero_is_displayed_as_unset_but_enforced_as_zero():
    """Documented divergence: `_get_char_limit_display` tests `if limit:` while
    `post_core.resolve_char_limit` tests `is not None`. With `char_limit=0` the writer is
    TOLD there is no limit while the validator rejects every post it produces."""
    from app.agents.tools.post_core import resolve_char_limit

    state = {"char_limit": 0}
    assert sh._get_char_limit_display(state) == ""
    assert resolve_char_limit(state) == (0, "config limit (0 chars)")


def test_char_limit_display_is_the_config_value_alone():
    """The format's own limit is the brief's hard-limit section, not this line."""
    assert sh._get_char_limit_display({"char_limit": 120, "post_type": {"slug": "one_liner"}}) == "up to 120 characters"
    assert sh._get_char_limit_display({"post_type": {"slug": "one_liner"}}) == ""


# --------------------------------------------------------------------------- #
# local time
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "state,expected",
    [
        ({"_timezone": "Europe/Kyiv"}, "Wed 2026-07-15 13:30 (Europe/Kyiv)"),
        ({"_timezone": "Mars/Phobos"}, "Wed 2026-07-15 10:30 (UTC)"),
        ({"_timezone": ""}, "Wed 2026-07-15 10:30 (UTC)"),
        ({}, "Wed 2026-07-15 10:30 (UTC)"),
        (None, "Wed 2026-07-15 10:30 (UTC)"),
    ],
)
def test_local_datetime_falls_back_to_utc_and_never_raises(state, expected):
    """This string is what the model converts "last week" against. An invalid IANA name
    (browsers do send them) must degrade to UTC rather than abort the turn."""
    with freeze(NOW):
        assert sh.format_local_datetime_for_agent(state) == expected


# --------------------------------------------------------------------------- #
# mode / surface predicates
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "state,assistant",
    [
        ({"surface": "assistant"}, True),
        ({"surface": "posts"}, False),
        ({"mode": {"slug": "assistant", "name": "Assistant"}}, True),
        ({"mode": {"slug": "assistant"}}, True),        # slug path, no name
        ({"mode": {"name": "Assistant"}}, True),        # name path, no slug
        ({"surface": "posts", "mode": {"slug": "assistant"}}, True),  # the mode wins when set
        ({"mode": {"slug": "format"}}, False),
        ({"mode": "assistant"}, False),                 # legacy string mode
        ({}, False),
    ],
)
def test_mode_and_surface_predicates(state, assistant):
    """`is_assistant_surface` decides the graph domain for the whole turn, so a
    predicate that matches by accident sends a post project into a chat that cannot
    write. A bare string mode must match nothing and must not raise."""
    assert sh.is_assistant_surface(state) is assistant


@pytest.mark.parametrize(
    "state,assist",
    [
        ({"studio_source": "assist"}, True),
        ({"studio_source": "agent"}, True),  # a chat from the Studio input
        ({}, True),                         # pre-Studio session keeps the consultant
        ({"studio_source": None}, True),
        ({"studio_source": "idea"}, False),
        ({"studio_source": "link"}, False),
        ({"studio_source": "draft"}, False),
    ],
)
def test_studio_source_predicates(state, assist):
    """`is_assist_source` picks the consultant (tools, web, KB, writer hand-off) over the
    tool-less studio reply, and `allows_research` gates the CREATE planner's web search on
    the same fact — they must never disagree."""
    assert sh.is_assist_source(state) is assist
    assert sh.allows_research(state) is assist


@pytest.mark.parametrize(
    "sc_data,expect_tag",
    [
        ({"bio": "I build things"}, True),
        ({"bio": ""}, False),
        ({"bio": 123}, False),
        ({}, False),
        (None, False),
    ],
)
def test_bio_block_is_tag_wrapped_or_absent(sc_data, expect_tag):
    """The `<user-provided-bio>` wrapper is the prompt-injection boundary — user text
    must never land unwrapped in the instruction."""
    state = {"_social_connection_data": sc_data} if sc_data is not None else {}
    out = sh._get_bio_display(state)

    assert out.startswith("<user-provided-bio>") if expect_tag else out == "not set"


def test_niches_block_is_tag_wrapped_or_absent():
    assert sh._get_niches_topics_display(
        {"_social_connection_data": {"enriched_bio": "SaaS, DevTools"}}
    ) == "<user-provided-profile>\nSaaS, DevTools\n</user-provided-profile>"
    assert sh._get_niches_topics_display({"_social_connection_data": {}}) == "not set"
    assert sh._get_niches_topics_display({}) == "not set"
