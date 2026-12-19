"""Graph engine: the writer brief — the only instruction a writer node receives.

Graph writers have no tools and no callbacks, so every rule the classic engine
injected mid-run has to be *in* this string when it is built. A section that
silently stops being emitted does not raise: it produces plausible posts in the
wrong language, over the character limit, or as a thread on a platform that
cannot publish threads.

These assert on the STRUCTURAL pieces other code depends on (§93.2b) — the
headers, the rule sentences a validator later enforces, the presence of an
injected block — never on the prose of the guideline text itself.

Split from `test_graph_dispatch.py` on the 500-line rule.
"""

import pytest

from app.agents.shared.post_guidelines import POST_RULE
from app.agents.graph.pipeline.dispatch import _voice_examples, build_brief
from app.agents.graph.pipeline.history import format_history as _format_history
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": []}
    state.update(extra)
    return state


def _norm(state=None, **plan_kwargs):
    state = state if state is not None else _state()
    return normalize_plan(state, PostPlan(brief="write about pricing", **plan_kwargs))


def _brief(state=None, norm=None, *, index=0, total=1, language=None, angle="",
           research="", history="", voice=""):
    state = state if state is not None else _state()
    norm = norm if norm is not None else normalize_plan(state, PostPlan(brief="b"))
    return build_brief(state, norm, index, total, language, angle, research, history, voice)


def test_bare_selected_recreate_brief_uses_wrapped_source_language():
    state = _state(
        posts=[{"id": "p2", "post": "The English source post"}],
        selected_post_id="p2", _turn_message="Recreate", language=[],
    )
    norm = _norm(state, archive_first="selected", output_language="Ukrainian")

    brief = _brief(state, norm)

    assert "same language as the post being recreated" in brief
    assert "<selected_post>" in brief and "The English source post" in brief
    assert "Write in Ukrainian" not in brief


class TestVoiceExamples:
    """The writer's voice block is the session state's style profile:
    session_connection_state leaves it empty when matching is off or the
    account is under the post minimum, so dispatch only reads it."""

    def test_the_profile_reaches_the_brief(self):
        state = _state(_social_connection_data={"voice_profile": "Tone: dry and short."})
        assert _voice_examples(state, PostPlan(brief="b")) == "<writing-profile>\nTone: dry and short.\n</writing-profile>"

    @pytest.mark.parametrize(
        "state, plan",
        [
            (_state(_social_connection_data={"voice_profile": "Tone: dry."}),
             PostPlan(brief="b", sub_mode="FORMAT")),
            (_state(), PostPlan(brief="b")),
            (_state(_social_connection_data={"voice_profile": ""}), PostPlan(brief="b")),
        ],
        ids=["format-submode", "no-connection-data", "matching-off-or-too-few-posts"],
    )
    def test_no_profile_in_the_brief(self, state, plan):
        assert _voice_examples(state, plan) == ""


class TestFormatHistory:
    def test_empty_result_adds_no_section(self):
        assert _format_history({"posts": []}) == ""

    def test_posts_are_numbered_under_a_header(self):
        out = _format_history({"posts": [{"post_text": f"old {i}"} for i in range(1, 4)]})
        assert out.splitlines() == [
            "The user's own past posts (source material):",
            "1. old 1",
            "2. old 2",
            "3. old 3",
        ]


class TestBriefLanguage:
    def test_explicit_language_overrides_every_other_signal(self):
        """Multi-language fan-out assigns the language per run; without the
        override sentence the writer copies the language of the source text or
        the voice examples and the user gets duplicates in one language."""
        brief = _brief(language="Spanish")
        assert "OUTPUT LANGUAGE: Write in Spanish. This overrides" in brief

    def test_unset_language_follows_the_user_request(self):
        brief = _brief(language=None)
        assert "OUTPUT LANGUAGE: write in the language of the user's request" in brief
        assert "NEVER pick the language from the creator's name" in brief

    def test_voice_block_repeats_the_language_rule(self):
        """The profile quotes the creator's real posts, often in another
        language — without the reminder the writer follows the examples."""
        brief = _brief(voice="- ejemplo de post")
        assert "## Voice matching: the creator's writing style" in brief
        assert "- ejemplo de post" in brief
        # How to follow it is the writer's system instruction (the brief's rules), said once.
        assert "never switch to the examples' language" in brief.rules
        # A profile phrase never becomes a feeling or claim the post does not make.
        assert "never as a new feeling, claim or fact" in brief.rules


class TestBriefThread:
    def _thread_norm(self, thread_parts):
        state = _state(social_connection_platform="x")
        return state, _norm(state, is_thread=True, thread_parts=thread_parts)

    def test_named_part_count_is_stated_exactly(self):
        """_validate rejects any other count for 5 attempts; if the brief does
        not name it, all 5 attempts burn and the post is accepted wrong anyway."""
        state, norm = self._thread_norm(4)
        assert "EXACTLY 4 parts" in build_brief(state, norm, 0, 1, None, "", "", "", "")

    def test_unnamed_part_count_leaves_the_choice_to_the_writer(self):
        state, norm = self._thread_norm(None)
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert "Choose the part count yourself" in brief
        # A list under a 280 cap needs more than 5 parts.
        assert "as many as it needs (at most 25)" in brief
        assert "EXACTLY" not in brief

    def test_refused_thread_gets_an_explicit_single_post_override(self):
        """The chat's format is still Thread after the refusal. With
        no override the writer keeps emitting `parts`, every attempt is rejected
        as wrong_shape, and the turn fails on a platform limitation."""
        state = _state(social_connection_platform="linkedin",
                       post_type={"name": "Thread", "slug": "thread"})
        norm = _norm(state, is_thread=True)
        assert norm.is_thread is False and norm.thread_refusal_note
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert "## IMPORTANT: single post only" in brief
        assert "Set `parts` to null" in brief


class TestBriefSourcesAndLimits:
    def test_from_link_embeds_the_extracted_content_and_its_url(self):
        """FROM_LINK is the only path where the writer's source material lives
        in state rather than the plan; a missing block silently produces a post
        invented from the URL alone."""
        state = _state(_parsed_content="The article body.", _parsed_url="https://a.io/x")
        norm = _norm(state, sub_mode="FROM_LINK")
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert "## Extracted source content (from https://a.io/x)" in brief
        assert "The article body." in brief

    def test_tiny_char_limit_never_asks_for_a_negative_safety_target(self):
        """The safety target is limit-20. Below 20 an unguarded subtraction tells
        the writer to aim for a negative length, which no model can satisfy —
        five rejected attempts and a failed post."""
        state = _state(char_limit=15)
        norm = _norm(state)
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert "at most 15 characters" in brief
        assert "Aim for under 1 to be safe" in brief

    def test_no_resolved_limit_falls_back_to_the_ceiling(self):
        brief = _brief()
        assert "## Character limit\nHARD CEILING" in brief and "a maximum, never a target" in brief
        assert "**Length**" not in brief.rules + brief and "ABSOLUTE RULE" not in brief

    def test_writer_preferences_block_is_injected_when_enabled(self):
        """Creator custom instructions are the one user-authored rule in the
        brief; dropping them is invisible except in the output quality."""
        state = _state(_agent_preferences={
            "writer_preferences": {"enabled": True, "content": "always end with a question"}
        })
        brief = _brief(state)
        assert "## Creator's Custom Instructions" in brief
        assert "always end with a question" in brief

    @pytest.mark.parametrize(
        "sub_mode, craft_expected",
        [("FORMAT", False), ("CREATE", True)],
    )
    def test_format_submode_uses_the_minimal_guideline_set(self, sub_mode, craft_expected):
        """FORMAT must only clean up the user's own text. The full ruleset tells
        the writer to choose a structure — i.e. to rewrite the post the
        user explicitly asked it not to rewrite."""
        state = _state()
        norm = _norm(state, sub_mode=sub_mode, source_text="my own text.")
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert (POST_RULE in brief.rules) is craft_expected
        assert "**Formatting:**" in brief.rules and "**Formatting:**" not in brief


class TestPostTopics:
    """One create turn, posts on different subjects: each writer is told its own subject alone."""

    def test_each_post_names_its_own_topic_and_leaves_the_others_out(self):
        state = _state()
        norm = _norm(state, count=2, count_explicit=True, post_topics=["rose pruning", "green tea"])
        first, second = (build_brief(state, norm, i, 2, None, "", "", "", "") for i in range(2))
        assert "Its whole topic is: rose pruning. The other topics in the user's message (green tea)" in first
        assert "Its whole topic is: green tea. The other topics in the user's message (rose pruning)" in second
        assert "SAME topic" not in first + second

    @pytest.mark.parametrize("topics", [[], ["pricing", "Pricing"], ["only one"]])
    def test_options_on_one_topic_keep_the_same_topic_line(self, topics):
        state = _state()
        norm = _norm(state, count=2, count_explicit=True, post_topics=topics)
        brief = build_brief(state, norm, 1, 2, None, "", "", "", "")
        assert "option 2 of 2 written in parallel on the SAME topic" in brief
        assert "Its whole topic is" not in brief
