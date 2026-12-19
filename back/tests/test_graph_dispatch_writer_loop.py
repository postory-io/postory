"""Graph engine: `run_one_post` — the bounded retry loop around one writer run.

This loop is where a paid generation either becomes a post or becomes a user-
facing failure string. Four properties matter and none of them are observable
from the outside:

* attempts are capped at 5 and every attempt is billed,
* `run_id == override_isolation_scope` per attempt — the ONLY thing keeping
  parallel briefs from cross-contaminating,
* the exhaustion CATEGORY picks the user-facing reason (and, for threads,
  whether the post is accepted anyway),
* provider exception text is logged, never relayed.

Split from `test_graph_dispatch.py` on the 500-line rule; `create_dispatch_node`
lives in `test_graph_dispatch_node.py`.
"""

import asyncio

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE, FAILURE_REASONS
from app.agents.tools.post_order import order_pending_posts
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"
POST_TYPE = {"name": "Post", "slug": "post"}


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """Pin what WRITER_SLUG resolves to so these stay unit tests of the loop.

    `run_writer_attempt` builds a real writer Agent, which resolves the slug
    through `model_config._get_config` and lazily loads the ai_models table.
    Priming that cache states the provider this file assumes (non-Google, i.e.
    the JSON-contract writer the scripted replies match) instead of inheriting
    whatever a DB row happens to say.

    The real registry is loaded once first and asserted to contain WRITER_SLUG:
    without that, retiring 'sonnet' from ai_models would leave every test here
    green against a slug production no longer serves (`_get_config` falls back
    to DEFAULT_MODEL_SLUG silently). `db` is requested only for that check.
    """
    model_config.reset_model_configs()
    model_config._load_configs_from_db()
    assert WRITER_SLUG in model_config._model_configs, (
        f"WRITER_SLUG {WRITER_SLUG!r} is not a live ai_models slug "
        f"(registry has {sorted(model_config._model_configs)})."
    )
    model_config.reset_model_configs()
    monkeypatch.setattr(
        model_config,
        "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "post_type": POST_TYPE}
    state.update(extra)
    return state


def _norm(state, **plan_kwargs):
    """A plan whose character limit is this turn's (the planner quotes the
    words that asked for it, and code keeps an unquoted limit for no one)."""
    limit = plan_kwargs.get("user_char_limit")
    if limit is not None and "char_limit_quote" not in plan_kwargs:
        quote = f"under {limit} characters"
        state["_turn_message"] = f"{state.get('_turn_message') or 'Write it'}, {quote}"
        plan_kwargs["char_limit_quote"] = quote
    return normalize_plan(state, PostPlan(brief="write about pricing", **plan_kwargs))


def _pending(state):
    return [v for k, v in state.items() if k.startswith("_pending_post:")]


@pytest.mark.parametrize("sub_mode,source_text,user_limit", [
    ("CREATE", "", None), ("FROM_TEXT", "s" * 532, 600),
])
async def test_threads_500_retries_even_with_long_source_or_higher_user_limit(
    sub_mode, source_text, user_limit,
):
    state = _state(social_connection_platform="threads")
    norm = _norm(state, sub_mode=sub_mode, source_text=source_text,
                 length_counts="post_characters", user_char_limit=user_limit)
    ctx = FakeCtx(state, responses=[
        '{"text": "' + "x" * 532 + '", "parts": null}',
        '{"text": "' + "y" * 480 + '", "parts": null}',
    ])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
    assert result["success"] is True
    assert len(ctx.run_calls) == 2
    assert norm.char_limit == 500
    assert _pending(state)[0]["post"] == "y" * 480


async def test_threads_over_cap_exhaustion_does_not_stage_post():
    state = _state(social_connection_platform="threads")
    norm = _norm(state, length_counts="post_characters", user_char_limit=600)
    ctx = FakeCtx(state, responses=['{"text": "' + "x" * 532 + '", "parts": null}'] * MAX_ATTEMPTS)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
    assert result["success"] is False
    assert result["reason"] == CHAR_LIMIT_FAILURE
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert _pending(state) == []


@pytest.mark.parametrize("sub_mode,source_text", [
    ("CREATE", ""), ("FROM_TEXT", "s" * 532),
])
async def test_named_threads_without_account_is_hard_capped(sub_mode, source_text):
    state = _state(_turn_message="Write one Threads post about pricing",
                   social_connection_platform=None, social_connection_id=None)
    norm = _norm(state, sub_mode=sub_mode, source_text=source_text,
                 destination_platform="threads", destination_quote="Threads post")
    assert norm.char_limit == 500 and norm.char_limit_is_default is False
    ctx = FakeCtx(state, responses=[
        '{"text": "' + "x" * 532 + '", "parts": null}',
        '{"text": "' + "y" * 480 + '", "parts": null}',
    ])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
    assert result["success"] and len(ctx.run_calls) == 2
    assert _pending(state)[0]["content_platform"] == "threads"
    assert len(_pending(state)[0]["post"]) == 480


@pytest.mark.parametrize("explicit_limit,expected", [(300, 300), (None, None)])
async def test_each_created_post_remembers_only_an_explicit_limit(explicit_limit, expected):
    state = _state()
    norm = _norm(state, length_counts="post_characters", user_char_limit=explicit_limit)
    ctx = FakeCtx(
        state,
        responses=[
            '{"text": "First angle", "parts": null}',
            '{"text": "Second angle", "parts": null}',
            '{"text": "Third angle", "parts": null}',
        ],
    )

    for index in range(3):
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, index)
        assert result["success"] is True

    assert len(_pending(state)) == 3
    assert [post.get("requested_char_limit") for post in _pending(state)] == [expected] * 3
    if explicit_limit is None:
        assert norm.char_limit_is_default is True


async def test_configured_limit_is_enforced_but_not_saved_as_user_request():
    state = _state(char_limit=250)
    norm = _norm(state)
    ctx = FakeCtx(state, responses=['{"text": "Within the configured cap", "parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True
    assert norm.char_limit == 250
    assert "requested_char_limit" not in _pending(state)[0]


async def test_bare_selected_recreate_saves_the_selected_posts_limit():
    state = _state(
        posts=[{"id": "p2", "post": "An English post", "requested_char_limit": 300}],
        selected_post_id="p2", _turn_message="Recreate", language=[],
    )
    # The planner's 450 is not this turn's words (no quote): the post's own 300 holds.
    norm = _norm(state, archive_first="selected", length_counts="post_characters", user_char_limit=450,
                 output_language="Ukrainian", char_limit_quote="")
    ctx = FakeCtx(state, responses=['{"text": "An English replacement", "parts": null}'])

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True
    assert _pending(state)[0]["requested_char_limit"] == 300


async def test_parallel_writers_finishing_in_reverse_keep_planned_ordinals():
    state = _state()
    norm = _norm(state)

    async def finish_reverse(_node, _brief, *, run_id, **_kw):
        index = int(run_id.split("-")[0].removeprefix("post"))
        await asyncio.sleep((2 - index) * 0.01)
        return '{"text": "Angle ' + str(index) + '", "parts": null}'

    ctx = FakeCtx(state, run_node=finish_reverse)
    await asyncio.gather(*(
        run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, index)
        for index in range(3)
    ))

    assert [p["post"] for p in _pending(state)] == ["Angle 2", "Angle 1", "Angle 0"]
    assert [p["post"] for p in order_pending_posts(_pending(state))] == [
        "Angle 0", "Angle 1", "Angle 2",
    ]


def test_ordinal_sort_leaves_translation_slots_and_legacy_posts_in_place():
    pending = [
        {"id": "last", "planned_ordinal": 2},
        {"id": "translation"},
        {"id": "first", "planned_ordinal": 0},
        {"id": "legacy"},
    ]

    assert [post["id"] for post in order_pending_posts(pending)] == [
        "first", "translation", "last", "legacy",
    ]
    assert [post["id"] for post in pending] == ["last", "translation", "first", "legacy"]


@pytest.mark.parametrize(
    "user_limit,part_length,cap",
    [(300, 344, 300), (300, 280, None), (None, 540, 500)],
)
async def test_thread_count_exhaustion_respects_only_hard_character_limits(
    user_limit, part_length, cap
):
    """A wrong count that fits is kept as is; one over a hard cap is split to fit."""
    state = _state(social_connection_platform="threads")
    norm = _norm(state, is_thread=True, thread_parts=3, length_counts="post_characters", user_char_limit=user_limit)
    answer = '{"text": "' + "x" * part_length + '", "parts": ["' + "x" * part_length + '", "short"]}'
    ctx = FakeCtx(state, responses=[answer] * MAX_ATTEMPTS)

    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)

    assert result["success"] is True
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert len(_pending(state)) == 1
    if cap is None:
        assert result["note"] == "part count differs from requested"
    else:
        assert "split where they break" in result["fit_note"]
        parts = _pending(state)[0]["parts"]
        assert all(len(p) <= cap for p in parts) and "".join(parts) == "x" * part_length + "short"


class TestRetryFeedback:
    async def test_unparseable_reply_is_retried_with_a_json_reminder(self):
        """A model that ignores the JSON contract once usually complies when
        told; without the feedback the turn burns all 5 attempts and fails."""
        state = _state()
        ctx = FakeCtx(state, responses=["{ broken json", '{"text": "Fixed", "parts": null}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert result["success"] is True
        assert len(ctx.run_calls) == 2
        assert "could not be used as a complete post" in ctx.run_calls[1]["node_input"]
        assert len(_pending(state)) == 1

    async def test_provider_exception_clears_the_previous_rejection(self):
        """Rejection -> exception -> retry. The attempt after the exception got
        no output at all, so replaying the earlier rejection would tell the model
        to fix a post it never wrote — and the rejection text quotes that older
        attempt, which is exactly the content the retry must not anchor on."""
        state = _state(char_limit=20)
        too_long = '{"text": "' + "a" * 60 + '", "parts": null}'
        ctx = FakeCtx(state, responses=[
            too_long,                                  # attempt 1 -> rejected
            RuntimeError("upstream 502"),              # attempt 2 -> provider error
            '{"text": "short one", "parts": null}',    # attempt 3 -> accepted
        ])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert result["success"] is True
        briefs = [c["node_input"] for c in ctx.run_calls]
        assert len(briefs) == 3
        assert "## PREVIOUS ATTEMPT REJECTED" in briefs[1]
        assert briefs[2] == "BASE BRIEF"
        assert len(_pending(state)) == 1


class TestIsolationScope:
    async def test_every_attempt_carries_its_own_scope_equal_to_its_run_id(self):
        """Parallel writers share one session. If scope stops tracking run_id,
        attempt N of post A can see post B's brief — duplicate posts, timing
        dependent, and invisible without this assertion."""
        state = _state()
        ctx = FakeCtx(state, responses=["{ broken", "{ broken", "{ broken", "{ broken",
                                        '{"text": "done", "parts": null}'])
        await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 7)
        assert [c["run_id"] for c in ctx.run_calls] == [
            f"post7-try{i}" for i in range(1, MAX_ATTEMPTS + 1)
        ]
        assert all(c["scope"] == c["run_id"] for c in ctx.run_calls)


class TestSinglePostAsParts:
    """A single post a writer returns as thread parts is the post in the wrong shape:
    joined into one text, never retried five times on its shape."""

    async def test_parts_that_fit_are_saved_as_one_post_on_the_first_attempt(self):
        state = _state(social_connection_platform="x")
        norm = _norm(state)
        assert norm.is_thread is False
        ctx = FakeCtx(state, responses=['{"text": "Silence is data.", "parts": ["Silence is data.", "Ask why."]}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is True
        assert len(ctx.run_calls) == 1
        post = _pending(state)[0]
        assert post["post"] == "Silence is data.\n\nAsk why."
        assert post["is_thread"] is False

    async def test_joined_parts_past_the_limit_get_the_length_feedback(self):
        state = _state(social_connection_platform="x")
        norm = _norm(state)
        long_parts = '{"text": "' + "a" * 200 + '", "parts": ["' + "a" * 200 + '", "' + "b" * 200 + '"]}'
        ctx = FakeCtx(state, responses=[long_parts, '{"text": "short one", "parts": null}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is True
        assert len(ctx.run_calls) == 2
        retry_brief = ctx.run_calls[1]["node_input"]
        assert "over the limit" in retry_brief and "single post was requested" not in retry_brief
        assert _pending(state)[0]["post"] == "short one"


class TestExhaustion:
    async def test_char_limit_exhaustion_persists_nothing(self):
        """An over-limit post cannot be published, so a "created" that the
        platform will reject is worse than an honest failure."""
        state = _state(char_limit=10)
        too_long = '{"text": "' + "a" * 60 + '", "parts": null}'
        ctx = FakeCtx(state, responses=[too_long])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE}
        assert len(ctx.run_calls) == MAX_ATTEMPTS
        assert _pending(state) == []

    async def test_all_attempts_raising_hides_provider_detail(self):
        """Provider error strings carry URLs, model ids and key fragments. They
        go to the log/Analytics; the chat gets one sanitized sentence."""
        state = _state()
        boom = RuntimeError("litellm.BadRequestError: sk-XYZ rejected by https://openrouter.ai")
        ctx = FakeCtx(state, responses=[boom])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", _norm(state), 0)
        assert result == {"success": False, "reason": "the AI model failed to respond."}
        assert "openrouter" not in result["reason"] and "sk-XYZ" not in result["reason"]
        assert len(ctx.run_calls) == MAX_ATTEMPTS


class TestThreadDegradation:
    """A thread whose part count the model never matches is DELIBERATELY accepted
    after 5 attempts (classic behaviour). Which shape gets that mercy is the
    difference between a slightly-short thread and a single post sold as one."""

    async def test_wrong_part_count_is_accepted_as_a_real_thread(self):
        state = _state(social_connection_platform="x")
        norm = _norm(state, is_thread=True, thread_parts=3)
        ctx = FakeCtx(state, responses=['{"text": "a", "parts": ["a", "b"]}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is True
        assert result["note"] == "part count differs from requested"
        assert len(ctx.run_calls) == MAX_ATTEMPTS
        post = _pending(state)[0]
        assert post["is_thread"] is True
        assert post["parts"] == ["a", "b"]

    async def test_single_post_reply_to_a_thread_request_must_not_be_accepted(self):
        state = _state(social_connection_platform="x")
        norm = _norm(state, is_thread=True, thread_parts=3)
        ctx = FakeCtx(state, responses=['{"text": "just one post", "parts": null}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
        assert result["success"] is False
        assert result["reason"] == FAILURE_REASONS["wrong_shape"]
        assert _pending(state) == []
