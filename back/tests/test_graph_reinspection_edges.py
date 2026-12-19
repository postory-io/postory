"""Focused regressions for factual edit recovery and platform limits."""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.turn_notes import turn_notes as _turn_notes
from app.agents.graph.pipeline.edit_planner_recovery import (
    _quick_translation_operations,
    all_posts_language_operations,
    false_error_feedback,
    position_not_found,
    referenced_post_id,
    should_retry_false_post_error,
)
from app.agents.graph.pipeline.edits import _run_edit_op, edit_dispatch_node
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, PostPlan
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.routing import route_mapper
from app.agents.shared.constants import TRANSLATE_INTENT, TURN_INTENT_KEY, TURN_TRANSLATE_LANGUAGES_KEY
from app.agents.tools.post_core import thread_part_limit
from app.agents.tools.post_limits import (
    content_platform_for_turn, platform_cap_note, resolve_char_limit, set_turn_destination,
    validated_destination,
)
from tests.support.fakes.graph import FakeCtx


def _state(message="", **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [
        {"id": "p1", "post": "Source", "model": "sonnet"},
    ], "_turn_message": message}
    state.update(extra)
    return state


@pytest.fixture
def writer_model(db, monkeypatch):
    model_config.reset_model_configs()
    model_config._load_configs_from_db()
    assert "sonnet" in model_config._model_configs
    model_config.reset_model_configs()
    monkeypatch.setattr(model_config, "_model_configs", {
        "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-4-5"},
    })
    monkeypatch.setattr(model_config, "_configs_loaded", True)


@pytest.mark.parametrize("message,quote,requested", [
    ("Rewrite post 2 in 150-character format", "150-character format", 150),
    ("Recreate post 2, не довше 200 символів", "не довше 200 символів", 200),
    ("Recreate post 2, ≤200 chars", "≤200 chars", 200),
    ("Перероби пост 2, 200 симв.", "200 симв.", 200),
])
def test_selected_recreate_accepts_current_turn_limit_despite_ordinal(message, quote, requested):
    """The ordinal "2" in the message is not the limit: the quoted limit is."""
    state = _state(message, posts=[{"id": "p1", "post": "One", "requested_char_limit": 300},
                                   {"id": "p2", "post": "Two", "requested_char_limit": 300}],
                   selected_post_id="p2")
    norm = normalize_plan(state, PostPlan(brief="rewrite", archive_first="selected",
                                          length_counts="post_characters", user_char_limit=requested, char_limit_quote=quote))
    assert norm.char_limit == requested


@pytest.mark.parametrize("message,error", [
    ("Перепиши другий пост", "Пост 2 не існує"),
    ("Перепиши второй пост", "Пост 2 не найден"),
])
def test_cyrillic_false_missing_post_error_retries(message, error):
    state = _state(message, posts=[{"id": "p1"}, {"id": "p2"}])
    plan = EditPlan(error=error, error_code="post_not_found", referenced_position=2)
    assert should_retry_false_post_error(state, plan)
    assert referenced_post_id(state, plan) == ("p2", False)


def test_out_of_range_reference_does_not_retry_and_code_answers():
    state = _state("Rewrite post 3", posts=[{"id": "p1"}, {"id": "p2"}])
    plan = EditPlan(error="Post 3 not found", error_code="post_not_found", referenced_position=3)
    assert referenced_post_id(state, plan) == (None, True)
    assert not should_retry_false_post_error(state, plan)
    assert position_not_found(state, plan) == (
        "There's no post 3 — this chat has 2 posts. Which one did you mean (1–2)?")


@pytest.mark.asyncio
async def test_a_position_beyond_the_board_is_answered_from_code_even_beside_ops():
    state = _state("Rewrite post 5", posts=[{"id": "p1", "post": "One"}, {"id": "p2", "post": "Two"}])
    ctx = FakeCtx(state)
    event = await edit_dispatch_node(ctx, EditPlan(referenced_position=5, operations=[
        EditOperation(post_id="p2", op="rewrite", instruction="guess")]))
    assert event.output["error"].startswith("There's no post 5")
    assert ctx.run_calls == []
    assert not any(key.startswith("_pending_update:") for key in state)


def test_the_last_post_resolves_in_code():
    state = _state("Rewrite the last post", posts=[{"id": "p1"}, {"id": "p2"}])
    assert referenced_post_id(state, EditPlan(referenced_position=-1)) == ("p2", False)


@pytest.mark.parametrize("code", ["not_text_edit", "out_of_range", "other", ""])
def test_other_refusals_do_not_retry(code):
    state = _state("Add a photo to post 2", posts=[{"id": "p1"}, {"id": "p2"}])
    assert not should_retry_false_post_error(
        state, EditPlan(error="No.", error_code=code, referenced_position=2))


@pytest.mark.asyncio
async def test_false_post_retry_cannot_mutate_a_different_post():
    state = _state("Rewrite post 2", posts=[{"id": "p1", "post": "One"},
                                             {"id": "p2", "post": "Two"}])
    ctx = FakeCtx(state, responses=[EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="wrong target")
    ])])
    event = await edit_dispatch_node(ctx, EditPlan(error="Post 2 not found"))
    assert event.output["error"] == "Post 2 not found"
    assert not any(key.startswith("_pending_update:") for key in state)


@pytest.mark.parametrize("message,error", [
    ("Перепиши другий пост коротше й чіткіше англійською. Збережи поради про зйомку.",
     "Немає вибраного поста."),
    ("Rewrite the second post shorter", "No post selected. Please select a post."),
])
@pytest.mark.asyncio
async def test_selection_refusal_retries_only_named_second_post(writer_model, message, error):
    posts = [{"id": f"p{i}", "post": f"Source {i}", "model": "sonnet"} for i in range(1, 6)]
    state = _state(message, posts=posts, selected_post_id=None)
    first = EditPlan(error=error, error_code="needs_selection", referenced_position=2)
    assert should_retry_false_post_error(state, first)
    ctx = FakeCtx(state, responses=[
        EditPlan(operations=[EditOperation(post_id="p2", op="rewrite", instruction="shorten")]),
        '{"text": "Shorter second post", "parts": null}',
    ])
    event = await edit_dispatch_node(ctx, first)
    assert event.output["updated"] == 1
    assert state["_pending_update:p2"]["content"] == "Shorter second post"
    assert not any(key.startswith("_pending_update:") and key != "_pending_update:p2" for key in state)


@pytest.mark.parametrize("message,position,code", [
    ("Make it shorter", None, "needs_selection"),
    ("Rewrite post 6", 6, "needs_selection"),
    ("Додай фото до другого поста", 2, "not_text_edit"),
])
def test_selection_refusal_does_not_retry_without_valid_text_ordinal(message, position, code):
    posts = [{"id": f"p{i}"} for i in range(1, 6)]
    assert not should_retry_false_post_error(
        _state(message, posts=posts),
        EditPlan(error="No post selected", error_code=code, referenced_position=position),
    )


@pytest.mark.asyncio
async def test_selection_refusal_wrong_retry_target_keeps_original_error():
    posts = [{"id": "p1", "post": "One"}, {"id": "p2", "post": "Two"}]
    state = _state("Rewrite the second post", posts=posts, selected_post_id="p1")
    ctx = FakeCtx(state, responses=[EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="wrong")
    ])])
    event = await edit_dispatch_node(ctx, EditPlan(error="No post selected",
                                                   error_code="needs_selection", referenced_position=2))
    assert event.output["error"] == "No post selected"
    assert not any(key.startswith("_pending_update:") for key in state)


@pytest.mark.asyncio
async def test_explicit_second_post_overrides_stale_first_selection(writer_model):
    posts = [{"id": "p1", "post": "One", "model": "sonnet"},
             {"id": "p2", "post": "Two", "model": "sonnet"}]
    state = _state("Rewrite the second post", posts=posts, selected_post_id="p1")
    ctx = FakeCtx(state, responses=[
        EditPlan(operations=[EditOperation(post_id="p2", op="rewrite", instruction="shorten")]),
        '{"text": "Changed second", "parts": null}',
    ])
    event = await edit_dispatch_node(ctx, EditPlan(error="No post selected",
                                                   error_code="needs_selection", referenced_position=2))
    assert event.output["updated"] == 1
    assert state["_pending_update:p2"]["content"] == "Changed second"
    assert "_pending_update:p1" not in state


def _translate_turn(*languages, **extra):
    """The Translate quick action's turn: its button intent and languages."""
    return _state(**{TURN_INTENT_KEY: TRANSLATE_INTENT,
                     TURN_TRANSLATE_LANGUAGES_KEY: list(languages)}, **extra)


@pytest.mark.parametrize("message", [
    "Add Spanish translation.", "Add Ukrainian, English translations.",
    "Додай переклад: українська.", "Додай переклади: українська, англійська.",
])
def test_quick_translate_never_reads_the_message(message):
    """The quick action's sentence typed by hand is the planner's to read."""
    assert _quick_translation_operations(_state(message)) is None


def test_quick_translate_without_languages_is_not_the_quick_path():
    assert _quick_translation_operations(_translate_turn()) is None


@pytest.mark.parametrize("languages,expected", [
    (["Ukrainian"], [("p1", "Ukrainian"), ("p2", "Ukrainian")]),
    (["Ukrainian", "English"],
     [("p1", "Ukrainian"), ("p1", "English"), ("p2", "Ukrainian"), ("p2", "English")]),
    # p1 already has its Spanish copy: only p2 gets one.
    (["Vietnamese", "Spanish"], [("p1", "Vietnamese"), ("p2", "Vietnamese"), ("p2", "Spanish")]),
])
def test_quick_translate_intent_covers_each_original(languages, expected):
    state = _translate_turn(*languages, posts=[
        {"id": "p1", "post": "One"}, {"id": "p2", "post": "Two"},
        {"id": "t1", "post": "Uno", "translated_from": "p1", "translation_language": "Spanish"},
    ])
    ops = _quick_translation_operations(state)
    assert [(op.post_id, op.op, op.target_language) for op in ops] == [
        (post_id, "translate", language) for post_id, language in expected
    ]
    assert all(op.instruction == f"Translate this post into {op.target_language}." for op in ops)


def test_future_language_preference_does_not_rewrite_existing_posts():
    state = _state("From now on, make all future posts in English")
    assert all_posts_language_operations(state, EditPlan(output_language="English")) is None


# The planner declares the writing destination and quotes the words that named it;
# code keeps it only when that quote is this turn's message or brief.
# Topic-vs-target is the planner's call (covered by the real-planner eval).
@pytest.mark.parametrize("message,declared,quote,expected", [
    ("Write a post for Threads at ~600 chars", "threads", "for Threads", "threads"),
    ("пост для Threads на 600 символів", "threads", "для threads", "threads"),
    ("Зроби версію для Блюскай", "bluesky", "для Блюскай", "bluesky"),
    ("Write a tweet about pricing", "x", " a TWEET ", "x"),
    ("Write a post about AI", "bluesky", "for Bluesky", None),  # quoted from history
    ("Write a post about AI", "bluesky", "", None),
    ("Write a post about Bluesky", None, "Bluesky", None),
    ("Write a post for Bluesky", "myspace", "for Bluesky", None),
])
def test_declared_destination_needs_its_quote_from_this_turn(message, declared, quote, expected):
    state = _state(message)
    assert validated_destination(state, declared, quote) == expected
    assert set_turn_destination(state, declared, quote) == expected
    assert state["_turn_destination_platform"] == expected


def test_a_destination_quoted_from_the_brief_counts():
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
    state = _state("ok", **{HANDOFF_BRIEF_KEY: "One post for Bluesky about tea."})
    assert validated_destination(state, "bluesky", "for Bluesky") == "bluesky"


def test_destination_schema_tolerates_aliases_and_junk():
    assert PostPlan(brief="b", destination_platform="Twitter").destination_platform == "x"
    assert EditPlan(destination_platform=" BlueSky ").destination_platform == "bluesky"
    assert ThreadEditPlan(destination_platform="null").destination_platform is None
    assert PostPlan(brief="b", destination_platform="myspace").destination_platform is None


def test_stale_destination_is_cleared_by_a_null_declaration():
    state = _state("Write a post for Bluesky")
    set_turn_destination(state, "bluesky", state["_turn_message"])
    state["_turn_message"] = "Write a post about AI at 600 chars"
    norm = normalize_plan(state, PostPlan(brief="topic", length_counts="post_characters", user_char_limit=600, char_limit_quote="600 chars"))
    assert norm.content_platform is None and norm.char_limit == 600


def test_false_error_feedback_says_no_ui_selection_needed_in_order():
    feedback = false_error_feedback(_state("Rewrite post 1"), "No post selected")
    assert "no UI selection is required. Re-plan from the user's request." in feedback


@pytest.mark.parametrize("message,declared,quote,account,expected", [
    ("Write a post for Threads at 600 chars", "threads", "for Threads", None, 500),
    ("пост для Threads на 600 символів", "threads", "для Threads", None, 500),
    ("Write a post about Threads at 600 chars", None, "", None, 600),
    # A destination whose quote is not in this turn's message is not honoured.
    ("Write a post about AI at 600 chars", "threads", "for Threads", None, 600),
    ("Write a post for Threads at 600 chars", "threads", "for Threads", "x", 500),
    ("Write a Bluesky post at 600 chars", "bluesky", "a Bluesky post", None, 300),
    ("Write a post at 600 chars", None, "", "bluesky", 300),
])
def test_declared_platform_hard_cap_without_mutating_account(message, declared, quote, account, expected):
    state = _state(message, social_connection_platform=account, social_connection_id=None,
                   _social_connection_data={"verified_type": "blue"})
    limit_quote = "600 символів" if "символів" in message else "600 chars"
    norm = normalize_plan(state, PostPlan(brief="topic", length_counts="post_characters", user_char_limit=600, char_limit_quote=limit_quote,
                                          destination_platform=declared, destination_quote=quote))
    assert norm.char_limit == expected
    assert norm.char_limit_is_default is False
    assert state["social_connection_platform"] == account
    assert state["social_connection_id"] is None


def test_handoff_brief_names_platform_without_scanning_old_conversation():
    state = _state("ok", _handoff_brief="Write one Threads post at ~600 characters")
    plan = PostPlan(brief="topic", length_counts="post_characters", user_char_limit=600, char_limit_quote="600 characters",
                    destination_platform="threads", destination_quote="Threads post")
    assert normalize_plan(state, plan).char_limit == 500
    state.pop("_handoff_brief")
    state["_turn_message"] = "Write it at ~600 characters"
    state["_turn_tail"] = "Earlier: Threads post"
    assert normalize_plan(state, plan).char_limit == 600


def test_bluesky_selected_account_is_hard_capped_without_number():
    state = _state("Write a post about pricing", social_connection_platform="bluesky")
    norm = normalize_plan(state, PostPlan(brief="topic"))
    assert norm.char_limit == 300
    assert norm.char_limit_is_default is False


def test_recreate_inherits_content_platform_and_thread_edit_limit():
    state = _state("Recreate it", posts=[{"id": "p1", "post": "Source",
        "content_platform": "threads", "requested_char_limit": 600}], selected_post_id="p1")
    norm = normalize_plan(state, PostPlan(brief="rewrite", archive_first="selected"))
    assert norm.content_platform == "threads" and norm.char_limit == 500
    assert thread_part_limit(state) == 500


def test_unrelated_selected_post_does_not_set_platform_for_new_posts():
    state = _state("Write 3 posts about pricing, 450 chars max", posts=[{
        "id": "p1", "post": "old", "content_platform": "bluesky",
    }], selected_post_id="p1")
    norm = normalize_plan(state, PostPlan(brief="pricing", length_counts="post_characters", user_char_limit=450,
                                          char_limit_quote="450 chars max"))
    assert norm.content_platform is None
    assert norm.char_limit == 450


def test_thread_limit_uses_target_post_not_unrelated_selection():
    state = _state("Edit part 2", posts=[
        {"id": "p1", "content_platform": "bluesky"},
        {"id": "p2", "content_platform": "threads"},
    ], selected_post_id="p1")
    assert thread_part_limit(state, "p2") == 500


def test_sole_thread_without_selection_gets_saved_platform_limit():
    state = _state("Turn this into a thread", posts=[{
        "id": "p1", "post": "Source", "content_platform": "bluesky",
    }], selected_post_id=None)
    assert thread_part_limit(state) == 300


def test_unknown_saved_platform_does_not_inherit_x_thread_limit():
    state = _state("Edit part 2", posts=[{
        "id": "p1", "post": "Source", "content_platform": "linkedin",
    }], selected_post_id=None)
    assert thread_part_limit(state) is None


def test_x_account_explicit_expansion_does_not_inherit_old_threads_hint():
    state = _state("Expand this to 900 characters", social_connection_platform="x",
                   _social_connection_data={"verified_type": "blue"})
    post = {"id": "p1", "content_platform": "threads"}
    assert content_platform_for_turn(state, post) == "x"
    assert resolve_char_limit(state, 900, content_platform_for_turn(state, post))[0] == 900


def test_platform_cap_note_only_when_user_number_was_reduced():
    state = _state("Write a Threads post at 600 chars")
    assert "600" in platform_cap_note(state, 600, 500, "threads")
    assert platform_cap_note(state, 300, 300, "threads") is None
    # A limit no platform cap set is the user's own: no note (read from the caps).
    assert platform_cap_note(state, 600, 400, None) is None


def test_no_account_edit_and_thread_target_get_hard_bluesky_cap():
    edit_state = _state("Rewrite it for Bluesky", social_connection_platform=None)
    set_turn_destination(edit_state, "bluesky", edit_state["_turn_message"])
    assert resolve_char_limit(edit_state, content_platform=content_platform_for_turn(edit_state))[0] == 300
    thread_state = _state("Turn this into a thread for Bluesky", social_connection_platform=None)
    set_turn_destination(thread_state, "bluesky", thread_state["_turn_message"])
    assert thread_part_limit(thread_state, "p1") == 300


@pytest.mark.parametrize("message,declared,limit", [
    ("Перепиши під Bluesky", "bluesky", 300), ("Зроби під Threads", "threads", 500),
    ("Rewrite it to fit Threads", "threads", 500), ("Shorten it to fit Bluesky", "bluesky", 300),
    ("Write a post about AI, then shorten it to fit Bluesky at 500 chars", "bluesky", 300),
    ("Напиши пост про AI для Bluesky довжиною 500 символів", "bluesky", 300),
])
def test_declared_destination_caps_explicit_500(message, declared, limit):
    state = _state(message, social_connection_platform=None, social_connection_id=None)
    set_turn_destination(state, declared, state["_turn_message"])
    assert content_platform_for_turn(state) == declared
    assert resolve_char_limit(state, 500, content_platform_for_turn(state))[0] == limit


@pytest.mark.parametrize("message", [
    "Write a 1000-character post about growth tips for Bluesky beginners",
    "Напиши пост про поради для Bluesky новачків до 1000 символів",
])
def test_null_destination_keeps_users_1000_characters(message):
    state = _state(message, social_connection_platform=None)
    set_turn_destination(state, None)
    assert content_platform_for_turn(state) is None
    assert resolve_char_limit(state, 1000, content_platform_for_turn(state))[0] == 1000


@pytest.mark.parametrize("message", [
    "Напиши пост про AI для Bluesky довжиною 500 символів",
    "Write a post about AI, then shorten it to fit Bluesky at 500 chars",
])
def test_original_bluesky_requests_emit_cap_note_after_normalization(message):
    state = _state(message, social_connection_platform=None, social_connection_id=None)
    plan = PostPlan(brief="AI", length_counts="post_characters", user_char_limit=500, destination_platform="bluesky",
                    char_limit_quote=message, destination_quote=message)
    norm = normalize_plan(state, plan)
    assert norm.content_platform == "bluesky"
    assert norm.char_limit == 300
    assert any("500" in note and "300" in note for note in _turn_notes(state, plan, norm, 1))


def test_create_summary_explains_platform_cap_for_a_ukrainian_request():
    # The note is English; finalize localizes it into the reply language.
    state = _state("Напиши допис для Threads на 600 символів")
    plan = PostPlan(brief="topic", length_counts="post_characters", user_char_limit=600, destination_platform="threads",
                    char_limit_quote="на 600 символів", destination_quote="для Threads")
    norm = normalize_plan(state, plan)
    assert any("500" in note and "600" in note for note in _turn_notes(state, plan, norm, 1))


@pytest.mark.asyncio
async def test_edit_summary_explains_platform_cap(writer_model):
    state = _state("Rewrite this Threads post at 600 chars", posts=[{
        "id": "p1", "post": "Source", "model": "sonnet", "content_platform": "threads",
    }])
    ctx = FakeCtx(state, responses=['{"text": "Short result", "parts": null}'])
    event = await edit_dispatch_node(ctx, EditPlan(
        operations=[EditOperation(post_id="p1", op="rewrite", instruction="shorten")],
        length_counts="post_characters", user_char_limit=600, char_limit_quote="at 600 chars",
    ))
    assert event.output["updated"] == 1
    assert "500" in event.output["notes"][0] and "600" in event.output["notes"][0]


@pytest.mark.asyncio
async def test_an_edit_char_limit_from_an_earlier_turn_is_dropped(writer_model):
    state = _state("Make it punchier", posts=[{"id": "p1", "post": "Source", "model": "sonnet"}])
    ctx = FakeCtx(state, responses=['{"text": "Punchy", "parts": null}'])
    event = await edit_dispatch_node(ctx, EditPlan(
        operations=[EditOperation(post_id="p1", op="rewrite", instruction="punchier")],
        length_counts="post_characters", user_char_limit=120, char_limit_quote="under 120 chars",
    ))
    assert event.output["updated"] == 1
    assert "120" not in ctx.run_calls[0]["node_input"]
    assert not event.output.get("notes")


@pytest.mark.asyncio
async def test_no_account_edit_stages_named_platform_for_future_turns(writer_model):
    state = _state("Rewrite it for Bluesky", posts=[{
        "id": "p1", "post": "Source", "model": "sonnet",
    }], social_connection_platform=None)
    ctx = FakeCtx(state, responses=['{"text": "Bluesky result", "parts": null}'])
    event = await edit_dispatch_node(ctx, EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="adapt for Bluesky"),
    ], destination_platform="bluesky", destination_quote="for Bluesky"))
    assert event.output["updated"] == 1
    assert state["_pending_update:p1"]["content_platform"] == "bluesky"


@pytest.mark.parametrize("message", ["Зроби з цього гілку", "Convertir en hilo", "Faire un fil"])
def test_thread_conversion_keeps_thread_edit_route_by_the_router_field(message):
    # Any language: the router's thread_structure decides, no thread-word list.
    ctx = FakeCtx(_state(message))
    decision = {"intent": "THREAD_EDIT", "thread_structure": True}
    assert route_mapper(ctx, decision).actions.route == "THREAD_EDIT"


@pytest.mark.asyncio
async def test_single_post_edit_joins_a_multi_part_reply_instead_of_discarding_tail(writer_model):
    # A single post back as parts is joined, never retried and never cut (item 11).
    state = _state("Rewrite the post")
    ctx = FakeCtx(state, responses=[
        '{"text": "first", "parts": ["first", "kept"]}',
        '{"text": "unused", "parts": null}',
    ])
    result = await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite",
                                                   instruction="rewrite"), 0)
    assert result["success"] is True
    assert len(ctx.run_calls) == 1
    assert state["_pending_update:p1"]["content"] == "first\n\nkept"


@pytest.mark.parametrize("op,target_language", [("rewrite", None), ("translate", "Spanish")])
@pytest.mark.parametrize("account", ["threads", None])
@pytest.mark.asyncio
async def test_threads_edit_and_translation_retry_at_500(writer_model, op, target_language, account):
    state = _state("Rewrite", social_connection_platform=account, posts=[{
        "id": "p1", "post": "Source", "model": "sonnet",
        "content_platform": "threads", "requested_char_limit": 600,
    }])
    ctx = FakeCtx(state, responses=[
        '{"text": "' + "x" * 532 + '", "parts": null}',
        '{"text": "' + "y" * 480 + '", "parts": null}',
    ])
    result = await _run_edit_op(ctx, EditOperation(post_id="p1", op=op,
        instruction="change", target_language=target_language or ""), 0)
    assert result["success"] is True
    assert len(ctx.run_calls) == 2
    if op == "rewrite":
        assert state["_pending_update:p1"]["content"] == "y" * 480
    else:
        copies = [value for key, value in state.items() if key.startswith("_pending_post:")]
        assert [value["post"] for value in copies] == ["y" * 480]
        assert copies[0]["content_platform"] == "threads"
