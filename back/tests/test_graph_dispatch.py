"""Graph engine: plan normalization, writer-output parsing, validation rules."""

import pytest

from app.agents.graph.finalize import create_finalize_node

from app.agents.graph.pipeline.dispatch import build_brief, create_dispatch_node, run_one_post
from app.agents.graph.pipeline.post_runs import _normalized_output, _validate
from app.agents.graph.pipeline.planner import coerce_post_plan, normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.shared.constants import ARCHIVE_OFFER_KEY, RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.graph.pipeline.writers import parse_writer_output
from tests.support.fakes.graph import FakeCtx


def _auto_state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": []}
    state.update(extra)
    return state


class TestNormalizePlan:
    def test_default_count_is_one_post(self):
        # One post unless options, several or a number are asked.
        norm = normalize_plan(_auto_state(), PostPlan(brief="x"))
        assert norm.total_posts == DEFAULT_COUNT == 1
        assert norm.languages == [None]

    def test_explicit_count_clamped_to_ten(self):
        plan = PostPlan(brief="x", count=25, count_explicit=True, count_quote="25 posts")
        norm = normalize_plan(_auto_state(_turn_message="write 25 posts"), plan)
        assert norm.total_posts == 10

    def test_multi_language_defaults_one_per_language(self):
        state = _auto_state(language=[{"name": "English"}, {"name": "Spanish"}])
        norm = normalize_plan(state, PostPlan(brief="x"))
        assert norm.total_posts == 2
        assert norm.languages == ["English", "Spanish"]

    def test_thread_is_single_run_first_language(self):
        state = _auto_state(
            language=[{"name": "English"}, {"name": "Spanish"}],
            social_connection_platform="x",
        )
        norm = normalize_plan(state, PostPlan(brief="x", is_thread=True, thread_parts=4))
        assert norm.total_posts == 1
        assert norm.is_thread is True
        assert norm.thread_parts == 4
        assert norm.languages == ["English"]

    def test_thread_refused_on_linkedin(self):
        state = _auto_state(social_connection_platform="linkedin")
        norm = normalize_plan(state, PostPlan(brief="x", is_thread=True))
        assert norm.is_thread is False
        assert norm.thread_refusal_note == (
            "LinkedIn takes no threads, so each post stands alone."
        )

    def test_thread_post_type_forces_thread(self):
        state = _auto_state(
            post_type={"name": "Thread", "slug": "thread"},
            social_connection_platform="threads",
        )
        norm = normalize_plan(state, PostPlan(brief="x"))
        assert norm.is_thread is True

    def test_format_submode_forces_single_post(self):
        # The planner can pick sub_mode=FORMAT for near-ready pasted text (in auto);
        # it collapses to a single post and the writer gets the source text.
        user_msg = "shipping fast beats shipping perfect."
        state = _auto_state(_turn_message=user_msg)
        plan = PostPlan(brief="clean up the text", sub_mode="FORMAT", source_text=user_msg)
        norm = normalize_plan(state, plan)
        assert norm.plan.sub_mode == "FORMAT"
        assert norm.total_posts == 1
        brief = build_brief(state, norm, 0, 1, None, "", "", "", "")
        assert user_msg in brief

    def test_user_char_limit_wins_when_lower(self):
        state = _auto_state(char_limit=500, _turn_message="keep it under 200 chars")
        norm = normalize_plan(state, PostPlan(brief="x", length_counts="post_characters", user_char_limit=200,
                                              char_limit_quote="under 200 chars"))
        assert norm.char_limit == 200

    def test_an_unquoted_user_char_limit_is_dropped(self):
        # The planner copied 150 from the One-Liner type, or an earlier turn's limit.
        state = _auto_state(char_limit=500, _turn_message="write a post about tea")
        norm = normalize_plan(state, PostPlan(brief="x", length_counts="post_characters", user_char_limit=150))
        assert norm.char_limit == 500

    def test_a_quote_without_the_number_does_not_hold_the_limit(self):
        state = _auto_state(char_limit=500, _turn_message="keep it under 200 chars")
        norm = normalize_plan(state, PostPlan(brief="x", length_counts="post_characters", user_char_limit=150,
                                              char_limit_quote="under 200 chars"))
        assert norm.char_limit == 500

    def test_selected_recreate_forces_exactly_one_replacement(self):
        """archive_first=selected (e.g. user selected a post + "Recreate") must
        produce total=1, whatever the default. Classic semantics: archive the
        one, generate exactly one different version to replace it.
        """
        state = _auto_state(
            posts=[
                {"id": "p1", "post": "old post 1"},
                {"id": "p2", "post": "old post 2"},
            ],
            selected_post_id="p1",
        )
        plan = PostPlan(brief="recreate this one differently", archive_first="selected")
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 1
        assert plan.archive_first == "selected"

    def test_selected_remove_explicit_count_zero_avoids_replacement(self):
        """If a remove/delete command reaches the planner (misroute) or planner
        correctly detects it, count=0 + explicit + archive=selected must result
        in total=0 so dispatch creates nothing after the archive.
        """
        state = _auto_state(
            posts=[{"id": "p1", "post": "to be removed"}],
            selected_post_id="p1",
        )
        plan = PostPlan(
            brief="remove it",
            archive_first="selected",
            count=0,
            count_explicit=True,
        )
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 0
        assert plan.archive_first == "selected"

    def test_the_recreate_button_promotes_selected(self):
        """A SELECTED post + the Recreate button (intent "recreate") with a planner
        that whiffed archive_first=none is promoted to 'selected' (archive + exactly
        one replacement). The typed word decides nothing."""
        state = _auto_state(
            posts=[{"id": "p1", "post": "old"}],
            selected_post_id="p1",
            _turn_message="Recreate",
            **{TURN_INTENT_KEY: RECREATE_INTENT},
        )
        plan = PostPlan(brief="x", archive_first="none")
        norm = normalize_plan(state, plan)
        assert plan.archive_first == "selected"
        assert norm.total_posts == 1

    def test_the_recreate_button_skips_pure_remove(self):
        """Pure remove (count=0 explicit) must NOT be promoted — it stays a
        zero-replacement archive, never a recreate."""
        state = _auto_state(
            posts=[{"id": "p1", "post": "old"}],
            selected_post_id="p1",
            _turn_message="remove it",
            **{TURN_INTENT_KEY: RECREATE_INTENT},
        )
        plan = PostPlan(brief="x", archive_first="none", count=0, count_explicit=True)
        norm = normalize_plan(state, plan)
        assert plan.archive_first == "none"
        assert norm.total_posts == 0

    def test_add_another_not_promoted(self):
        """A genuine ADD ('another one') stays none, and the planner's quoted
        count of 1 for 'another one' stands."""
        state = _auto_state(
            posts=[{"id": "p1", "post": "old"}],
            selected_post_id="p1",
            _turn_message="add another one",
        )
        plan = PostPlan(brief="x", archive_first="none", count=1, count_explicit=True,
                        count_quote="another one")
        norm = normalize_plan(state, plan)
        assert plan.archive_first == "none"
        assert norm.total_posts == 1

    def test_recreate_without_selection_not_promoted(self):
        """Recreate phrasing with NO selection must not promote (nothing to replace)."""
        state = _auto_state(_turn_message="regenerate")
        plan = PostPlan(brief="x", archive_first="none")
        norm = normalize_plan(state, plan)
        assert plan.archive_first == "none"

    def test_coerce_from_json_string(self):
        plan = coerce_post_plan('{"brief": "hello", "count": 2, "count_explicit": true}')
        assert plan is not None and plan.count == 2

    def test_coerce_garbage_returns_none(self):
        assert coerce_post_plan("not json at all {") is None


class TestSubModeIsThePlanners:
    """Whether the message is the user's own text (FROM_TEXT) or a topic (CREATE)
    is the planner's sub_mode. normalize_plan used to promote CREATE to FROM_TEXT
    by an opener-word list; it now never re-labels it.
    """

    @pytest.mark.parametrize("message", [
        "How long did it take you to get first 1k MRR on your saas?",
        "Shipping fast beats shipping perfect.",
    ])
    def test_the_planners_create_stands_for_own_text_looking_messages(self, message):
        state = _auto_state(_turn_message=message)
        plan = PostPlan(brief="x")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"
        assert plan.source_text == ""

    def test_skips_bare_topic_fragment(self):
        state = _auto_state(_turn_message="benefits of cold showers")
        plan = PostPlan(brief="Write about cold showers.")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"
        assert plan.source_text == ""

    def test_skips_write_command(self):
        state = _auto_state(_turn_message="write a post about cold showers")
        plan = PostPlan(brief="Write about cold showers.")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"

    def test_skips_assistant_directed_request(self):
        state = _auto_state(_turn_message="can you give me a post about pricing?")
        plan = PostPlan(brief="Write about pricing.")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"

    def test_skips_url_message(self):
        state = _auto_state(_turn_message="this thread is gold https://x.com/foo/status/123")
        plan = PostPlan(brief="Write from the link.")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"

    def test_skips_when_web_search_requested(self):
        state = _auto_state(_turn_message="What are the best SaaS pricing models in 2026?")
        plan = PostPlan(brief="Research pricing.", web_search_query="best saas pricing 2026")
        normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"

    def test_skips_thread(self):
        state = _auto_state(
            _turn_message="How long did it take you to get first 1k MRR?",
            post_type={"name": "Thread", "slug": "thread"},
            social_connection_platform="x",
        )
        plan = PostPlan(brief="x")
        norm = normalize_plan(state, plan)
        assert plan.sub_mode == "CREATE"
        assert norm.is_thread is True

    def test_no_op_when_planner_already_picked_from_text(self):
        state = _auto_state(_turn_message="My long story about the early days...")
        plan = PostPlan(brief="x", sub_mode="FROM_TEXT", source_text="My long story about the early days...")
        normalize_plan(state, plan)
        assert plan.sub_mode == "FROM_TEXT"
        assert plan.source_text == "My long story about the early days..."


def _from_text_norm(source_text="My original thoughts on shipping fast."):
    state = _auto_state(post_type={"name": "Post", "slug": "post"})
    plan = PostPlan(brief="b", sub_mode="FROM_TEXT", source_text=source_text)
    return state, normalize_plan(state, plan)


class TestBuildBriefFaithfulFirst:
    """The first FROM_TEXT post is the one option kept faithful to the user's
    original. It must NOT also receive the parallel divergence push, which
    directly contradicts FROM_TEXT_FIRST.

    The push is now TWO things, both suppressed for the faithful first post: the
    "option N of M written in parallel" line in the task section (it replaced the
    old single "make it DISTINCTLY different" sentence), and the "## This
    post's idea" section (``post_ideas``). A brief that keeps
    either one tells the writer to diverge from the text it is supposed to stay
    faithful to.
    """

    def test_faithful_first_post_omits_variety_push(self):
        state, norm = _from_text_norm()
        brief = build_brief(state, norm, 0, 3, None, "contrarian take", "", "", "")
        assert "This is the faithful option: preserve the original opening" in brief
        assert "written in parallel on the SAME topic" not in brief
        assert "## This post's idea" not in brief
        assert "contrarian take" not in brief
        # Still one post of the three: "Turn this into 3 posts: <article>" ahead of the
        # brief made it write all three as parts.
        assert "This is post 1 of 3, written in parallel" in brief
        assert "Write only this ONE post" in brief

    def test_a_lone_faithful_post_has_no_share_line(self):
        state, norm = _from_text_norm()
        assert "post 1 of" not in build_brief(state, norm, 0, 1, None, "", "", "", "")

    def test_other_from_text_posts_keep_variety_push(self):
        state, norm = _from_text_norm()
        brief = build_brief(state, norm, 1, 3, None, "personal story angle", "", "", "")
        assert "This is option 2 of 3 written in parallel on the SAME topic." in brief
        assert "## This post's idea\npersonal story angle" in brief
        assert "This is the faithful option: preserve the original opening" not in brief

    def test_create_first_post_keeps_variety_push(self):
        state = _auto_state(post_type={"name": "Post", "slug": "post"})
        norm = normalize_plan(state, PostPlan(brief="b"))  # CREATE
        brief = build_brief(state, norm, 0, 3, None, "stat-led listicle", "", "", "")
        assert "This is option 1 of 3 written in parallel on the SAME topic." in brief
        assert "## This post's idea\nstat-led listicle" in brief


def _norm(state=None, **plan_kwargs):
    return normalize_plan(state or _auto_state(), PostPlan(brief="x", **plan_kwargs))


class TestValidate:
    def test_valid_single_post(self):
        norm = _norm()
        rejection, category = _validate(norm, WriterOutput(text="short post"), 1)
        assert rejection is None and category == ""

    def test_empty_content_rejected(self):
        norm = _norm()
        rejection, category = _validate(norm, WriterOutput(text="   "), 1)
        assert rejection is not None and "empty" in rejection
        assert category == "empty"

    def test_char_limit_rejection_wording(self):
        norm = _norm(_auto_state(char_limit=10))
        rejection, category = _validate(norm, WriterOutput(text="x" * 30), 2)
        assert rejection is not None
        assert "30 characters (20 over the limit)" in rejection
        assert "(attempt 2/5)" in rejection
        assert category == "char_limit"

    def test_thread_part_count_enforced(self):
        norm = _norm(_auto_state(social_connection_platform="x"), is_thread=True, thread_parts=3)
        out = WriterOutput(text="a", parts=["a", "b"])
        rejection, category = _validate(norm, out, 1)
        assert rejection is not None and "EXACTLY 3" in rejection
        assert category == "thread_count"

    def test_thread_without_parts_rejected(self):
        norm = _norm(_auto_state(social_connection_platform="x"), is_thread=True)
        rejection, category = _validate(norm, WriterOutput(text="single"), 1)
        assert rejection is not None and category == "wrong_shape"

    def test_a_missing_parts_list_is_wrong_shape_even_with_a_named_count(self):
        """Ordering inside _validate picks the exhaustion CATEGORY, and the
        category decides what run_one_post does after 5 attempts: "thread_count"
        is accepted as-is, "wrong_shape" fails the post. A single-post reply to a
        thread request must therefore NEVER be categorised by the count check
        (bug B1: it was accepted as a "thread" and persisted as a plain post).
        The named count still reaches the retry feedback."""
        norm = _norm(_auto_state(social_connection_platform="x"),
                     is_thread=True, thread_parts=3)
        rejection, category = _validate(norm, WriterOutput(text="one single post"), 1)
        assert category == "wrong_shape"
        assert "exactly 3 entries" in rejection

    def test_thread_per_part_char_limit(self):
        norm = _norm(
            _auto_state(char_limit=15, social_connection_platform="x"),
            is_thread=True,
        )
        out = WriterOutput(text="ok part", parts=["ok part", "this part is way too long"])
        rejection, category = _validate(norm, out, 1)
        assert rejection is not None and "over the limit" in rejection
        assert category == "char_limit"


class TestFailureReasons:
    def test_categories_map_to_distinct_user_messages(self):
        from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE, FAILURE_REASONS
        from app.agents.graph.pipeline.post_runs import DEFAULT_FAILURE
        assert FAILURE_REASONS["char_limit"] == CHAR_LIMIT_FAILURE
        assert "invalid" in FAILURE_REASONS["invalid_json"]
        assert "empty" in FAILURE_REASONS["empty"]
        # Plain words a user reads in "1 failed: <reason>", never "post structure".
        assert "thread" in FAILURE_REASONS["wrong_shape"]
        assert "structure" not in FAILURE_REASONS["wrong_shape"]
        # unknown/never-set category gets the generic message, not char-limit
        assert FAILURE_REASONS.get("", DEFAULT_FAILURE) == DEFAULT_FAILURE


class TestNormalizedOutput:
    """What actually gets persisted. `parts` decides `is_thread` on the stored
    post, so a blank entry the model padded with must not create a 3-part thread
    out of a 2-part one, and a 1-entry list must not create a "thread" of one."""

    @pytest.mark.parametrize(
        "out, expected",
        [
            (WriterOutput(text="ignored", parts=["a", "", "  ", "b"]), ("a", ["a", "b"])),
            (WriterOutput(text="ignored", parts=["only"]), ("only", None)),
            (WriterOutput(text="body", parts=[]), ("body", None)),
        ],
    )
    def test_parts_normalization(self, out, expected):
        assert _normalized_output(out) == expected


class TestParseWriterOutput:
    def test_dict(self):
        out = parse_writer_output({"text": "hello", "parts": None})
        assert out.text == "hello"

    def test_json_string(self):
        out = parse_writer_output('{"text": "hi", "parts": ["hi", "two"]}')
        assert out.parts == ["hi", "two"]

    def test_code_fenced_json(self):
        out = parse_writer_output('```json\n{"text": "fenced"}\n```')
        assert out.text == "fenced"

    def test_json_with_prose_around(self):
        out = parse_writer_output('Here you go: {"text": "embedded", "parts": null} hope it helps')
        assert out.text == "embedded"

    def test_plain_text_fallback(self):
        out = parse_writer_output("Just a plain post with no JSON")
        assert out.text == "Just a plain post with no JSON"

    def test_none(self):
        assert parse_writer_output(None) is None


# ---------------------------------------------------------------------------
# Pure remove via the CREATE branch (planner backstop: count=0 explicit +
# archive_first=selected). The router should send removals to MANAGE, but when
# they land here the turn must archive, create NOTHING, and confirm — never
# report a failure or write replacement posts.
# ---------------------------------------------------------------------------

def _event_text(ev) -> str:
    content = getattr(ev, "content", None)
    if content is not None and getattr(content, "parts", None):
        return content.parts[0].text or ""
    return ""


class TestPureRemoveViaCreate:
    def test_count_zero_wins_over_thread_post_type(self):
        """A Thread post-type session must NOT force total=1 for a pure remove —
        that generated a brand-new unwanted thread after archiving."""
        state = _auto_state(
            post_type={"name": "Thread", "slug": "thread"},
            social_connection_platform="x",
            posts=[{"id": "p1", "post": "bye"}],
            selected_post_id="p1",
        )
        plan = PostPlan(
            brief="remove it", archive_first="selected", count=0, count_explicit=True
        )
        norm = normalize_plan(state, plan)
        assert norm.total_posts == 0
        assert norm.is_thread is False

    async def test_dispatch_offers_the_archive_and_skips_writers(self):
        """count=0 explicit: run NO writers and offer the selected post's archive —
        nothing moves before the click."""

        def _no_writer(*a, **kw):
            raise AssertionError("no writer must run for a pure remove")

        state = _auto_state(
            posts=[{"id": "p1", "post": "bye"}],
            selected_post_id="p1",
        )
        ctx = FakeCtx(state, run_node=_no_writer)
        plan = {
            "brief": "remove it",
            "archive_first": "selected",
            "count": 0,
            "count_explicit": True,
        }

        events = [ev async for ev in create_dispatch_node(ctx, plan)]
        summary = next(ev.output for ev in reversed(events) if getattr(ev, "output", None))
        assert summary["created"] == 0
        assert summary["failed"] == 0
        assert summary.get("archived") == 0 and summary.get("archive_offered") == 1
        assert [p["session_post_id"] for p in state[ARCHIVE_OFFER_KEY]["posts"]] == ["p1"]
        assert [p["id"] for p in state["posts"]] == ["p1"]
        assert not state.get("archived_posts")


class TestCreateFinalizePureRemove:
    async def test_archive_only_summary_reports_removed(self):
        ctx = FakeCtx()
        ev = await create_finalize_node(
            ctx, {"created": 0, "failed": 0, "failures": [], "archived": 1}
        )
        assert "Moved to archive" in _event_text(ev)
        # Billing unchanged: an archive-only turn stays non-billable (same as
        # the accidental behavior before the message fix).
        assert ctx.state.get("_noop") is True

    async def test_nothing_done_still_reports_failure(self):
        ctx = FakeCtx()
        ev = await create_finalize_node(ctx, {"created": 0, "failed": 0, "failures": []})
        assert "Failed" in _event_text(ev)


class TestWriterExceptionSanitized:
    async def test_create_loop_reason_hides_internal_details(self):
        def _boom(*a, **kw):
            raise RuntimeError("secret-internal-provider-detail https://x.test")

        norm = _norm()
        ctx = FakeCtx(_auto_state(), run_node=_boom)
        result = await run_one_post(ctx, "sonnet", "brief", norm, 0)
        assert result["success"] is False
        assert "secret-internal-provider-detail" not in result["reason"]
