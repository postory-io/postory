"""Graph engine: the edit branch's writer loop (_run_edit_op / edit_dispatch).

These pin the behavior the run_writer_attempt extraction must preserve — the
per-attempt run_id format, the override_isolation_scope contract (scope == run_id,
so parallel writer briefs never cross-contaminate), translate-vs-rewrite
persistence, invalid-JSON retry recovery, and char-limit exhaustion failure.

The shared ``FakeCtx`` (tests/support/fakes/graph.py) fakes ctx.run_node so no LLM
runs; create_graph_writer still runs (opaque to the loop) using the slug pinned by
the _pinned_model_config fixture.
"""

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app import edition
from app.agents import model_config
from app.agents.graph.pipeline import edits, same_language
from app.agents.graph.pipeline.edits import (
    MAX_ATTEMPTS,
    POST_NOT_FOUND,
    _build_edit_brief,
    _current_text_block,
    _quick_translation_operations,
    _run_edit_op,
    _writer_slug_for_post,
    edit_dispatch_node,
)
from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.shared.constants import TRANSLATE_INTENT, TURN_INTENT_KEY, TURN_TRANSLATE_LANGUAGES_KEY
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.edit_planner_recovery import should_retry_false_post_error
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.summaries import build_posts_summary
from app.services.sessions.post_updates import merge_post_update
from app.agents.graph.pipeline.writers import FAILURE_REASONS
from tests.support.fakes.graph import FakeCtx
from app.agents.graph.pipeline.edit_plan_resolution import NO_POSTS, UNCLEAR_EDIT, UNPARSEABLE_PLAN
from app.agents.graph.reply_language import unmark  # code's quote marks

WRITER_SLUG = "sonnet"  # the slug pinned below and set on every test post


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """Pin what WRITER_SLUG resolves to, so these stay unit tests of the loop.

    create_graph_writer -> get_model_for_agent -> model_config._get_config lazily
    loads the ai_models table into a module cache. Priming that cache states the
    model this file expects (a resolvable OpenRouter row, i.e. the JSON-contract
    writer the scripted run_node replies match) instead of inheriting a DB row
    happens to say.

    Before pinning, load the REAL registry once and assert WRITER_SLUG is in it.
    Without that check the pin is an undefended coupling: if 'sonnet' were retired
    from ai_models, every test here would keep passing green against a slug
    production no longer has, and _get_config's silent fall back to
    DEFAULT_MODEL_SLUG would hide it. `db` is requested only for this check.

    Both globals are left cold (empty, not loaded) for the next test: the reset
    below runs *before* the patches, so that is the state monkeypatch restores.
    """
    model_config.reset_model_configs()
    model_config._load_configs_from_db()
    assert WRITER_SLUG in model_config._model_configs, (
        f"WRITER_SLUG {WRITER_SLUG!r} is not a live ai_models slug "
        f"(registry has {sorted(model_config._model_configs)}). Repoint this file "
        "at a slug production actually serves."
    )
    model_config.reset_model_configs()

    monkeypatch.setattr(
        model_config,
        "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _edit_state(post, **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [post]}
    state.update(extra)
    return state


def _post(**extra):
    p = {"id": "p1", "post": "Original text here", "model": WRITER_SLUG}
    p.update(extra)
    return p


def _thread_post(**extra):
    """A 3-part thread. Part texts are distinctive so a brief can be asserted
    to carry (or NOT carry) a specific part."""
    p = {
        "id": "p1",
        "post": "PART_ONE",
        "parts": ["PART_ONE", "PART_TWO", "PART_THREE"],
        "is_thread": True,
        "model": WRITER_SLUG,
    }
    p.update(extra)
    return p


def _multi_state(*posts, **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": list(posts)}
    state.update(extra)
    return state


def _translate_turn(*languages):
    """The Translate quick action's turn state: its button intent and languages."""
    return {TURN_INTENT_KEY: TRANSLATE_INTENT, TURN_TRANSLATE_LANGUAGES_KEY: list(languages)}


def _script_by_op(mapping):
    """A run_node that answers per EDIT OP rather than per call.

    edit_dispatch_node fans its operations out through ``asyncio.gather`` and every
    op first awaits ``asyncio.to_thread`` for slug resolution, so the ORDER in which
    the ops reach run_node is genuinely nondeterministic. A positional response
    script would make such a test flaky; keying on the ``edit<i>`` prefix of run_id
    makes each op's answer independent of scheduling.
    """

    def _run(node, node_input, *, run_id, override_isolation_scope=None, **_kw):
        value = mapping[run_id.split("-")[0]]
        if isinstance(value, Exception):
            raise value
        return value

    return _run


@pytest.mark.asyncio
async def test_rewrite_stages_update():
    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "New shorter text", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="make it shorter")
    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] is True and result["kind"] == "updated"
    assert ctx.state["_pending_update:p1"]["content"] == "New shorter text"
    assert "_pending_post:" not in "".join(ctx.state.keys())
    # run_id + isolation-scope contract (the fragile bit the refactor must keep)
    assert ctx.run_calls[0]["run_id"] == "edit0-try1"
    assert ctx.run_calls[0]["scope"] == "edit0-try1"


@pytest.mark.asyncio
async def test_an_identical_result_is_fed_back_then_retried():
    """The writer handed the post back (whitespace aside);
    the next attempt is told so with the instruction, and its change is kept."""
    ctx = FakeCtx(_edit_state(_post()), responses=[
        '{"text": "Original   text\\nhere ", "parts": null}',
        '{"text": "Shorter text", "parts": null}',
    ])
    op = EditOperation(post_id="p1", op="polish", instruction="Make this post shorter")
    result = await _run_edit_op(ctx, op, 0)
    assert result == {"success": True, "kind": "updated", "post_id": "p1"}
    assert ctx.state["_pending_update:p1"]["content"] == "Shorter text"
    retry_brief = ctx.run_calls[1]["node_input"]
    assert "identical to the original" in retry_brief
    assert "Make this post shorter" in retry_brief


@pytest.mark.asyncio
async def test_a_post_handed_back_twice_is_unchanged_and_stages_nothing():
    ctx = FakeCtx(_edit_state(_post()), responses=[
        '{"text": "Original text here", "parts": null}',
        '{"text": "Original text here", "parts": null}',
    ])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make this post shorter")
    result = await _run_edit_op(ctx, op, 0)
    assert result == {"success": True, "kind": "unchanged", "post_id": "p1", "already_fits": False, "change": ""}
    assert len(ctx.run_calls) == 2
    assert not [k for k in ctx.state if k.startswith("_pending_")]


@pytest.mark.asyncio
async def test_an_unchanged_post_within_the_named_limit_already_fits():
    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "Original text here", "parts": null}'] * 2)
    op = EditOperation(post_id="p1", op="polish", instruction="Make this post under 400 characters")
    result = await _run_edit_op(ctx, op, 0, user_char_limit=400)
    assert result["kind"] == "unchanged" and result["already_fits"] is True
    assert not [k for k in ctx.state if k.startswith("_pending_")]


@pytest.mark.asyncio
async def test_a_thread_is_unchanged_only_when_every_part_is():
    same = '{"text": "PART_ONE", "parts": ["PART_ONE", "PART_TWO", "PART_THREE"]}'
    changed = '{"text": "PART_ONE", "parts": ["PART_ONE", "PART_TWO", "PART 3, shorter"]}'
    ctx = FakeCtx(_edit_state(_thread_post()), responses=[same, changed])
    op = EditOperation(post_id="p1", op="polish", instruction="Shorten the last part")
    result = await _run_edit_op(ctx, op, 0)
    assert result["kind"] == "updated"
    assert ctx.state["_pending_update:p1"]["parts"][2] == "PART 3, shorter"


@pytest.mark.asyncio
async def test_dispatch_counts_unchanged_and_mixed_turns_keep_the_update():
    state = _multi_state(_post(id="p1", post=EN_ONE), _post(id="p2", post=EN_TWO))
    ctx = FakeCtx(state)
    scripted = _script_by_op({
        "edit0": '{"text": "Walks clear my head.", "parts": null}',
        "edit1": f'{{"text": "{EN_TWO}", "parts": null}}',
    })

    async def run_node(*args, **kwargs):
        return scripted(*args, **kwargs)
    ctx.run_node = run_node
    plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="polish", instruction="Make this post shorter"),
        EditOperation(post_id="p2", op="polish", instruction="Make this post shorter"),
    ])
    result = await edit_dispatch_node(ctx, plan)
    assert result.output == {
        "updated": 1, "created": 0, "failed": 0, "failures": [],
        "unchanged": 1, "unchanged_positions": [2], "unchanged_fits": False,
    }
    assert "_pending_update:p1" in state and "_pending_update:p2" not in state


@pytest.mark.asyncio
async def test_an_edit_writer_is_sent_its_op_brief_alone():
    """ADK opens a single_turn writer's request with the user's
    whole message. An edit op's writer must get only its own brief, or the
    "English" op of "Add English, Ukrainian translations." writes both."""
    ctx = FakeCtx(_edit_state(_post(post=EN_ONE)), responses=['{"text": "Hola", "parts": null}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="Spanish")
    await _run_edit_op(ctx, op, 0)
    call = ctx.run_calls[0]
    request = LlmRequest(contents=[
        types.Content(role="user", parts=[types.Part(text="Add English, Ukrainian translations.")]),
        types.Content(role="user", parts=[types.Part(text=call["node_input"])]),
    ])
    assert call["node"].before_model_callback(None, request) is None
    assert [p.text for c in request.contents for p in c.parts] == [call["node_input"]]
    assert "Translate the post below to Spanish." in call["node_input"]


@pytest.mark.asyncio
async def test_translate_creates_new_post_and_keeps_original():
    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "Hola mundo", "parts": null}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] is True and result["kind"] == "created"
    pending = [k for k in ctx.state if k.startswith("_pending_post:")]
    assert len(pending) == 1
    assert ctx.state[pending[0]]["post"] == "Hola mundo"
    assert ctx.state[pending[0]]["translated_from"] == "p1"
    assert ctx.state[pending[0]]["translation_language"] == "Spanish"
    assert "_pending_update:p1" not in ctx.state  # original untouched


@pytest.mark.asyncio
async def test_quick_translation_covers_rewritten_non_english_original_and_repeat_dedupes():
    posts = [
        _post(id="p1", post="English original"),
        _post(id="p2", post="Український переписаний пост"),
        _post(id="p3", post="Another English original"),
    ]
    state = _multi_state(*posts, **_translate_turn("Spanish"))
    ctx = FakeCtx(state)
    scripted = _script_by_op({
        "edit0": '{"text": "Español uno", "parts": null}',
        "edit1": '{"text": "Español dos", "parts": null}',
        "edit2": '{"text": "Español tres", "parts": null}',
    })
    async def run_node(*args, **kwargs):
        return scripted(*args, **kwargs)
    ctx.run_node = run_node
    # The planner omitted p2 because its text is Ukrainian; dispatch must not.
    incomplete_plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="translate", instruction="translate", target_language="Spanish"),
        EditOperation(post_id="p3", op="translate", instruction="translate", target_language="Spanish"),
    ])
    result = await edit_dispatch_node(ctx, incomplete_plan)
    assert result.output == {"updated": 0, "created": 3, "failed": 0, "failures": []}
    created = [value for key, value in state.items() if key.startswith("_pending_post:")]
    assert {post["translated_from"] for post in created} == {"p1", "p2", "p3"}
    assert {post["translation_language"] for post in created} == {"Spanish"}
    assert [post["post"] for post in posts] == [
        "English original", "Український переписаний пост", "Another English original",
    ]
    state["posts"] = posts + created
    assert "[TRANSLATION from=p2 language=Spanish]" in build_posts_summary(state, full_text=True)
    repeat = await edit_dispatch_node(ctx, incomplete_plan)
    assert repeat.output["created"] == 0
    assert "already exist" in repeat.output["error"]


EN_ONE = "Morning walks clear my head before work."
EN_TWO = "Twenty minutes outside and the day looks smaller."


def _two_english_posts(*languages):
    return _multi_state(_post(id="p1", post=EN_ONE), _post(id="p2", post=EN_TWO),
                        **_translate_turn(*languages))


@pytest.mark.asyncio
async def test_translate_into_the_posts_own_language_makes_no_copy():
    """The writer hands the post back (here with a comma
    added), so the post was already in that language: no duplicate post."""
    ctx = FakeCtx(_edit_state(_post(post=EN_ONE)),
                  responses=['{"text": "Morning walks, clear my head before work.", "parts": null}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="English")
    result = await _run_edit_op(ctx, op, 0)
    assert result == {"success": True, "kind": "same_language", "language": "English", "post_id": "p1"}
    assert not [k for k in ctx.state if k.startswith("_pending_post:")]


@pytest.mark.asyncio
async def test_a_bilingual_translate_result_makes_no_copy():
    """qa saw an "English" op of an English post return the post plus a Ukrainian
    version (twice the length, so the ratio check passed it): it is the post
    handed back, so no copy is saved."""
    bilingual = f"English:\\n\\n{EN_ONE}\\n\\nУкраїнською:\\n\\nРанкові прогулянки прочищають мені голову перед роботою."
    ctx = FakeCtx(_edit_state(_post(post=EN_ONE)), responses=[f'{{"text": "{bilingual}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="translate", instruction="translate", target_language="English")
    result = await _run_edit_op(ctx, op, 0)
    assert result == {"success": True, "kind": "same_language", "language": "English", "post_id": "p1"}
    assert not [k for k in ctx.state if k.startswith("_pending_post:")]


LAUNCH = "Postory 2.0 is live! https://postory.io/features/studio #buildinpublic #indiehackers @janet"
PRODUCTS = ("New on Postory: Shadowban Recovery, Profile Audit and Ban Assistant for X, "
            "Threads and Bluesky. https://postory.io")


@pytest.mark.parametrize("before,after,same", [
    (EN_ONE, EN_ONE, True),
    (EN_ONE, "Morning walks, clear my head before work!", True),
    (EN_ONE, "Los paseos matutinos me despejan la mente antes del trabajo.", False),
    ("Los paseos matutinos me despejan la mente.", "As caminhadas matinais clareiam a minha mente.", False),
    (EN_ONE, "Ранкові прогулянки прочищають мені голову перед роботою.", False),
    (EN_ONE, "", False),
    # qa's en->es pairs: links, tags, handles and product names stay, the words change.
    (LAUNCH, "¡Postory 2.0 ya está en vivo! https://postory.io/features/studio #buildinpublic #indiehackers @janet",
     False),
    (PRODUCTS, "Novedad en Postory: Shadowban Recovery, Profile Audit y Ban Assistant para X, "
               "Threads y Bluesky. https://postory.io", False),
    # Too few words left to judge: make the copy even when it is unchanged.
    (LAUNCH, LAUNCH, False),
    # The post handed back with a second language added is the post.
    (EN_ONE, f"English:\n\n{EN_ONE}\n\nУкраїнською:\n\nРанкові прогулянки прочищають голову.", True),
    # Links and tags handed back unchanged around the same words.
    (f"{EN_ONE} https://postory.io #walks", f"{EN_ONE} https://postory.io/ #Walks", True),
])
def test_is_same_text_tells_a_copy_from_a_translation(before, after, same):
    assert same_language.is_same_text(before, after) is same


@pytest.mark.asyncio
async def test_quick_translate_mixed_targets_skip_the_posts_own_language():
    """Two en posts, English + Ukrainian ticked: 2 Ukrainian copies, not 4 posts,
    and the reply says why English was skipped. Ops are p1-uk, p1-en, p2-uk, p2-en."""
    state = _two_english_posts("Ukrainian", "English")
    ctx = FakeCtx(state)
    scripted = _script_by_op({
        "edit0": '{"text": "Ранкові прогулянки прочищають голову.", "parts": null}',
        "edit1": f'{{"text": "{EN_ONE}", "parts": null}}',
        "edit2": '{"text": "Двадцять хвилин надворі.", "parts": null}',
        "edit3": f'{{"text": "{EN_TWO}", "parts": null}}',
    })

    async def run_node(*args, **kwargs):
        return scripted(*args, **kwargs)
    ctx.run_node = run_node
    result = await edit_dispatch_node(ctx, None)
    created = [v for k, v in state.items() if k.startswith("_pending_post:")]
    assert {(p["translated_from"], p["translation_language"]) for p in created} == {
        ("p1", "Ukrainian"), ("p2", "Ukrainian"),
    }
    assert result.output["created"] == 2 and result.output["failed"] == 0
    assert result.output["notes"] == [
        "The posts are already in English, so I didn't make a copy in that language.",
    ]


@pytest.mark.asyncio
async def test_quick_translate_every_target_skipped_is_a_clear_answer():
    """Only the post's own language ticked: nothing created, and an answer —
    an `error`, which finalize shows and does not charge — never a silent no-op."""
    state = _two_english_posts("English")
    ctx = FakeCtx(state)
    scripted = _script_by_op({
        "edit0": f'{{"text": "{EN_ONE}", "parts": null}}',
        "edit1": f'{{"text": "{EN_TWO}", "parts": null}}',
    })

    async def run_node(*args, **kwargs):
        return scripted(*args, **kwargs)
    ctx.run_node = run_node
    result = await edit_dispatch_node(ctx, None)
    assert not [k for k in state if k.startswith("_pending_post:")]
    assert result.output == {
        "updated": 0, "created": 0, "failed": 0,
        "error": "The posts are already in English, so I didn't make a copy in that language.",
    }


@pytest.mark.asyncio
async def test_selected_translation_preserves_planner_target():
    state = _multi_state(_post(id="p1"), _post(id="p2"),
                         **_translate_turn("Spanish"), selected_post_id="p2")
    ctx = FakeCtx(state, responses=['{"text": "Español", "parts": null}'])
    plan = EditPlan(operations=[
        EditOperation(post_id="p2", op="translate", instruction="translate", target_language="Spanish"),
    ])
    result = await edit_dispatch_node(ctx, plan)
    assert result.output["created"] == 1
    created = [value for key, value in state.items() if key.startswith("_pending_post:")]
    assert created[0]["translated_from"] == "p2"


def test_quick_translation_only_claims_an_unselected_translate_intent_and_covers_two_languages():
    posts = [_post(id="p1"), _post(id="p2", post="Текст українською")]
    state = _multi_state(*posts, **_translate_turn("Spanish", "French"))
    assert {(op.post_id, op.target_language) for op in _quick_translation_operations(state)} == {
        ("p1", "Spanish"), ("p1", "French"),
        ("p2", "Spanish"), ("p2", "French"),
    }
    state["selected_post_id"] = "p2"
    assert _quick_translation_operations(state) is None
    state["selected_post_id"] = None
    state[TURN_INTENT_KEY] = None
    assert _quick_translation_operations(state) is None


def test_quick_translation_never_reads_the_message():
    """The quick action's own sentence, typed with no button intent,
    is the planner's to read — never parsed here."""
    for message in ("Add Spanish translation.", "Додай переклад: іспанська."):
        assert _quick_translation_operations(_multi_state(_post(), _turn_message=message)) is None


@pytest.mark.asyncio
async def test_invalid_json_then_valid_recovers():
    ctx = FakeCtx(
        _edit_state(_post()),
        responses=["{ broken json", '{"text": "Fixed", "parts": null}'],
    )
    op = EditOperation(post_id="p1", op="rewrite", instruction="fix")
    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] is True and result["kind"] == "updated"
    assert len(ctx.run_calls) == 2
    assert ctx.state["_pending_update:p1"]["content"] == "Fixed"


@pytest.mark.asyncio
async def test_char_limit_exhaustion_fails_after_max_attempts():
    too_long = '{"text": "' + ("a" * 50) + '", "parts": null}'
    # One response, and FakeCtx repeats the last entry — every retry stays too long.
    ctx = FakeCtx(_edit_state(_post(), char_limit=10), responses=[too_long])
    op = EditOperation(post_id="p1", op="rewrite", instruction="expand it")
    result = await _run_edit_op(ctx, op, 2, user_char_limit=10)
    assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE}
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert [c["run_id"] for c in ctx.run_calls] == [f"edit2-try{i}" for i in range(1, MAX_ATTEMPTS + 1)]
    assert all(c["scope"] == c["run_id"] for c in ctx.run_calls)  # scope isolation per attempt
    assert "_pending_update:p1" not in ctx.state  # nothing persisted


@pytest.mark.asyncio
async def test_missing_post_fails_without_writer_call():
    # No script at all: any run_node call is itself a failure.
    ctx = FakeCtx(_edit_state(_post()))
    op = EditOperation(post_id="nope", op="rewrite", instruction="x")
    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] is False
    assert unmark(result["reason"]) == f"{POST_NOT_FOUND}\n1. “Original text here”"  # no raw id; the posts
    assert ctx.run_calls == []  # never reached the writer


@pytest.mark.asyncio
async def test_edit_dispatch_summarizes_results():
    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "Updated body", "parts": null}'])
    plan = EditPlan(operations=[EditOperation(post_id="p1", op="rewrite", instruction="shorter")])
    event = await edit_dispatch_node(ctx, plan)
    assert event.output == {"updated": 1, "created": 0, "failed": 0, "failures": []}


@pytest.mark.asyncio
async def test_writer_exception_reason_hides_internal_details():
    """Provider exception text (URLs, model IDs, stack details) must never
    reach the user-facing failure reason — it is logged, not relayed."""
    boom = RuntimeError("litellm.BadRequestError: key sk-XYZ rejected by https://openrouter.ai")
    ctx = FakeCtx(_edit_state(_post()), responses=[boom])  # repeats every attempt
    op = EditOperation(post_id="p1", op="rewrite", instruction="shorter")
    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] is False
    # The exact replacement, not just "the secret is absent": a reason that merely
    # dropped the URL would still leak the rest of the provider's message.
    assert result["reason"] == "the AI model failed to respond."
    assert "openrouter" not in result["reason"]
    assert "sk-XYZ" not in result["reason"]
    assert len(ctx.run_calls) == MAX_ATTEMPTS  # every attempt was spent, then it gave up


# ---------------------------------------------------------------------------
# Which model edits the post
# ---------------------------------------------------------------------------


class TestWriterSlugResolution:
    """An edit writes with the session's model — the one the composer chip names
    and with the post's own model only when the session has
    none."""

    def test_session_model_wins_over_the_posts_own_and_is_normalized(self, monkeypatch):
        """A legacy session slug ("grok-4-5") maps to the live family slug, or
        create_graph_writer falls through _get_config to the default and a different
        model silently answers. The DB is not consulted on this path."""
        monkeypatch.setattr(
            edits, "get_active_model_slugs",
            lambda: pytest.fail("active-slug lookup must not run when a model is known"),
        )
        state = {"models": {"slug": "grok-4-5"}}
        assert _writer_slug_for_post(state, _post(model="sonnet")) == "grok"

    def test_the_posts_own_model_used_and_normalized_when_the_session_has_none(self, monkeypatch):
        """Second rung: a session whose model was never chosen edits a post with the
        model it was written on — through the same normalizer."""
        monkeypatch.setattr(
            edits, "get_active_model_slugs",
            lambda: pytest.fail("active-slug lookup must not run when a model is known"),
        )
        assert _writer_slug_for_post({}, _post(model="grok-4-1")) == "grok"

    def test_active_registry_is_the_last_rung_before_giving_up(self, monkeypatch):
        """Third rung. A post imported/restored with no model, in a session whose
        model was never chosen, must still be editable — the ladder has to reach
        the live ai_models registry rather than short-circuit to `None`, which
        would fail the op with "no AI model available" for a perfectly valid post."""
        monkeypatch.setattr(edits, "get_active_model_slugs", lambda: ["haiku", "sonnet"])
        assert _writer_slug_for_post({}, {"id": "p1", "post": "x"}) == "haiku"

    def test_a_non_dict_models_value_falls_through_instead_of_raising(self, monkeypatch):
        """Session state is free-form JSON that predates the current shape, so
        `models` can still be a bare slug string. Without the isinstance guard
        `"sonnet".get(...)` raises AttributeError inside asyncio.to_thread and
        takes down the whole turn instead of one operation."""
        monkeypatch.setattr(edits, "get_active_model_slugs", lambda: ["haiku"])
        assert _writer_slug_for_post({"models": "sonnet"}, {"id": "p1"}) == "haiku"


@pytest.mark.asyncio
async def test_no_model_anywhere_fails_the_op_without_calling_a_writer(monkeypatch):
    """With every model disabled, the op must fail BEFORE a writer is built —
    create_graph_writer would raise RuntimeError out of _get_config and take the
    whole turn down instead of failing one operation."""
    monkeypatch.setattr(edits, "get_active_model_slugs", lambda: [])
    # No response script: any run_node call is itself the failure.
    ctx = FakeCtx(_edit_state(_post(model=None)))
    op = EditOperation(post_id="p1", op="rewrite", instruction="shorter")
    result = await _run_edit_op(ctx, op, 0)
    assert result == {"success": False, "reason": "no AI model available"}
    assert ctx.run_calls == []


# ---------------------------------------------------------------------------
# Brief construction
# ---------------------------------------------------------------------------


class TestCurrentTextBlock:
    """Only a 2+-part post is a thread — a 1-element parts list is a single post,
    and treating it as a thread would send `parts` through persist_post_update."""

    def test_single_post_has_no_parts(self):
        assert _current_text_block({"post": "hello"}) == ("hello", None)

    def test_one_element_parts_list_is_not_a_thread(self):
        assert _current_text_block({"post": "only", "parts": ["only"]}) == ("only", None)

    def test_thread_returns_a_copy_of_the_parts(self):
        post = _thread_post()
        text, parts = _current_text_block(post)
        assert (text, parts) == ("PART_ONE", ["PART_ONE", "PART_TWO", "PART_THREE"])
        parts.append("MUTATED")
        assert post["parts"] == ["PART_ONE", "PART_TWO", "PART_THREE"]


class TestEditBrief:
    """The task line is the only thing telling the writer what the op IS."""

    def test_translate_names_the_target_language(self):
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="translate", instruction="t", target_language="Polish"),
            "body", "",
        )
        assert "Translate the post below to Polish" in brief

    def test_translate_without_a_language_falls_back_to_the_request(self):
        """The planner can emit translate with an empty target_language; the brief
        must stay grammatical rather than saying "translate to ."."""
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="translate", instruction="t"), "body", "",
        )
        assert "Translate the post below to the requested language" in brief

    def test_rewrite_carries_the_instruction_verbatim(self):
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="rewrite", instruction="add a CTA at the end"),
            "body", "",
        )
        assert "applying this instruction EXACTLY: add a CTA at the end" in brief


@pytest.mark.asyncio
async def test_translate_of_a_thread_sends_every_part_and_asks_for_the_same_count():
    """Translate is the ONE edit op that must see the whole thread: it recreates
    the post, so dropping parts 2..N would silently truncate the translation."""
    ctx = FakeCtx(
        _edit_state(_thread_post()),
        responses=['{"text": "UNO", "parts": ["UNO", "DOS", "TRES"]}'],
    )
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    brief = ctx.run_calls[0]["node_input"]
    assert "PART_ONE\n\n---PART BREAK---\n\nPART_TWO\n\n---PART BREAK---\n\nPART_THREE" in brief
    assert "Keep the same number of parts" in brief
    assert result["success"] is True and result["kind"] == "created"
    pending = [k for k in ctx.state if k.startswith("_pending_post:")]
    assert ctx.state[pending[0]]["parts"] == ["UNO", "DOS", "TRES"]


@pytest.mark.asyncio
async def test_rewrite_of_a_thread_applies_to_every_part():
    """A content edit on a thread is a WHOLE-thread edit. It used to build the brief
    from part 1 alone and then re-persist the ORIGINAL parts, so parts 2..N kept the
    text the user had just asked to change while the reply said "Updated!". The
    writer must see every part and every part it returns must be persisted."""
    ctx = FakeCtx(
        _edit_state(_thread_post()),
        responses=['{"text": "NEW_ONE", "parts": ["NEW_ONE", "NEW_TWO", "NEW_THREE"]}'],
    )
    op = EditOperation(post_id="p1", op="rewrite", instruction="make the whole thing punchier")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    brief = ctx.run_calls[0]["node_input"]
    assert "PART_ONE\n\n---PART BREAK---\n\nPART_TWO\n\n---PART BREAK---\n\nPART_THREE" in brief
    assert "Keep the same number of parts" in brief
    staged = ctx.state["_pending_update:p1"]
    assert staged["content"] == "NEW_ONE"
    assert staged["parts"] == ["NEW_ONE", "NEW_TWO", "NEW_THREE"]


@pytest.mark.asyncio
async def test_user_char_limit_reaches_the_brief_with_the_make_room_rule():
    """"make it under 100 chars" while ALSO adding a CTA is the conflict this
    paragraph resolves; without it the writer keeps every original word and
    burns all five attempts on char-limit rejections."""
    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "Short body. Read more.", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="add a CTA")
    result = await _run_edit_op(ctx, op, 0, user_char_limit=100)

    brief = ctx.run_calls[0]["node_input"]
    assert "at most 100 characters" in brief
    assert "user-requested (100 chars)" in brief
    assert "you MUST make room" in brief
    assert result["success"] is True and result["kind"] == "updated"


@pytest.mark.asyncio
async def test_rewrite_keeps_the_posts_requested_limit_without_repeating_it():
    ctx = FakeCtx(
        _edit_state(_post(requested_char_limit=300)),
        responses=[
            '{"text": "' + "x" * 344 + '", "parts": null}',
            '{"text": "' + "y" * 280 + '", "parts": null}',
        ],
    )
    op = EditOperation(post_id="p1", op="rewrite", instruction="Rewrite in Ukrainian")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    assert len(ctx.run_calls) == 2
    assert "at most 300 characters" in ctx.run_calls[0]["node_input"]
    assert "344 characters" in ctx.run_calls[1]["node_input"]
    assert ctx.state["_pending_update:p1"]["content"] == "y" * 280


@pytest.mark.asyncio
async def test_new_explicit_edit_limit_overrides_and_persists():
    ctx = FakeCtx(
        _edit_state(_post(requested_char_limit=300)),
        responses=['{"text": "' + "x" * 344 + '", "parts": null}'],
    )
    op = EditOperation(post_id="p1", op="rewrite", instruction="Use up to 400 characters")

    result = await _run_edit_op(ctx, op, 0, user_char_limit=400)

    assert result["success"] is True and result["kind"] == "updated"
    assert "at most 400 characters" in ctx.run_calls[0]["node_input"]
    assert ctx.state["_pending_update:p1"]["requested_char_limit"] == 400


class TestLengthTarget:
    """"make it about 295 characters" is a length to reach, never a cap."""

    @staticmethod
    def _text(n):
        return '{"text": "' + "x" * n + '", "parts": null}'

    @pytest.mark.asyncio
    async def test_a_target_is_briefed_as_about_n_and_kept_inside_its_band(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 268)), responses=[self._text(300)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Make this post about 295 characters")

        result = await _run_edit_op(ctx, op, 0, user_char_limit=295, char_limit_is_max=False)

        brief = ctx.run_calls[0]["node_input"]
        assert "about 295 characters per post" in brief and "between ~222 and ~369" in brief
        assert "at most 295" not in brief and "Aim for under 275" not in brief
        assert "The current text is 268 characters: make it LONGER, by about 27" in brief
        assert result["success"] is True and result["lengths"] == [268, 300]
        assert len(ctx.run_calls) == 1
        assert ctx.state["_pending_update:p1"]["requested_char_limit"] is None  # no cap kept

    @pytest.mark.asyncio
    async def test_a_result_that_moved_away_is_fed_back_once_then_kept(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 268)),
                      responses=[self._text(262), self._text(200), self._text(190)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Make this post about 295 characters")

        result = await _run_edit_op(ctx, op, 0, user_char_limit=295, char_limit_is_max=False)

        assert len(ctx.run_calls) == 2
        assert ("The result is 262 characters, shorter than the 268 it was, but the user asked for about 295"
                in ctx.run_calls[1]["node_input"])
        assert result["success"] is True and result["lengths"] == [268, 200]

    @pytest.mark.asyncio
    async def test_a_shorter_target_says_to_cut_and_the_platform_cap_still_holds(self):
        state = _edit_state(_post(post="y" * 260), char_limit=140)
        ctx = FakeCtx(state, responses=[self._text(150), self._text(130)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Make it about 150 characters")

        result = await _run_edit_op(ctx, op, 0, user_char_limit=150, char_limit_is_max=False)

        brief = ctx.run_calls[0]["node_input"]
        assert "about 140 characters" in brief and "HARD LIMIT: never more than 140" in brief
        assert "make it SHORTER" in brief
        assert "150 characters (10 over the limit)" in ctx.run_calls[1]["node_input"]
        assert result["success"] is True and result["lengths"] == [260, 130]

    @pytest.mark.asyncio
    async def test_a_target_clears_the_cap_an_earlier_turn_stored(self):
        # "keep it under 200" stored 200; "make it about 295" lengthened it: the next
        # number-less edit ("add an emoji") must not inherit 200 and cut the post.
        ctx = FakeCtx(_edit_state(_post(post="y" * 174, requested_char_limit=200)), responses=[self._text(294)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Make it about 295 characters")

        result = await _run_edit_op(ctx, op, 0, user_char_limit=295, char_limit_is_max=False)

        assert result["success"] is True
        update = ctx.state["_pending_update:p1"]
        assert "requested_char_limit" in update and update["requested_char_limit"] is None
        merged = merge_post_update(_post(post="y" * 174, requested_char_limit=200), update, "now")
        assert merged["requested_char_limit"] is None

        follow = FakeCtx(_edit_state(merged), responses=[self._text(296)])
        emoji = EditOperation(post_id="p1", op="rewrite", instruction="Add one fitting emoji at the end")
        await _run_edit_op(follow, emoji, 0)
        assert "at most 200" not in follow.run_calls[0]["node_input"]
        assert "requested_char_limit" not in follow.state["_pending_update:p1"]

    @pytest.mark.asyncio
    async def test_a_ceiling_then_a_numberless_edit_keeps_the_cap(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 180, requested_char_limit=200)), responses=[self._text(190)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Add an emoji")

        await _run_edit_op(ctx, op, 0)

        assert "200" in ctx.run_calls[0]["node_input"]
        assert "requested_char_limit" not in ctx.state["_pending_update:p1"]

    @pytest.mark.asyncio
    async def test_a_stored_cap_the_text_is_over_is_no_cut_and_is_cleared(self):
        # An undo put a 264-character text back under a stored 5 ("at most 5 words" read
        # as characters); "make the first line one sentence" names no length: no cut to 5.
        ctx = FakeCtx(_edit_state(_post(post="y" * 264, requested_char_limit=5)), responses=[self._text(250)])
        op = EditOperation(post_id="p1", op="polish", instruction="Make the first line one sentence")

        result = await _run_edit_op(ctx, op, 0)

        assert result["success"] is True
        assert "at most 5 characters" not in ctx.run_calls[0]["node_input"]
        update = ctx.state["_pending_update:p1"]
        assert "requested_char_limit" in update and update["requested_char_limit"] is None

    @pytest.mark.asyncio
    async def test_a_ceiling_stays_a_cap(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 260)), responses=[self._text(120)])
        op = EditOperation(post_id="p1", op="rewrite", instruction="Keep it under 200 characters")

        result = await _run_edit_op(ctx, op, 0, user_char_limit=200, char_limit_is_max=True)

        assert "at most 200 characters" in ctx.run_calls[0]["node_input"]
        assert len(ctx.run_calls) == 1 and result["lengths"] == [260, 120]
        assert ctx.state["_pending_update:p1"]["requested_char_limit"] == 200


class TestRelativeLength:
    """"make post 1 a bit shorter": a target code sizes from the post, fed back once, never stored."""

    _text = staticmethod(TestLengthTarget._text)

    @staticmethod
    def _op(relative="a_bit_shorter", **extra):
        return EditOperation(post_id="p1", op="rewrite", instruction="Make this post a bit shorter",
                             relative_length=relative, **extra)

    @pytest.mark.asyncio
    async def test_a_bit_shorter_is_briefed_as_a_target_and_a_three_percent_cut_is_fed_back(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 292)), responses=[self._text(282), self._text(250)])

        result = await _run_edit_op(ctx, self._op(), 0)

        brief = ctx.run_calls[0]["node_input"]
        assert "The user asked for it a bit shorter: about 248 characters per post" in brief
        assert "between ~226 and ~270" in brief and "make it SHORTER, by about 44" in brief
        assert "asked for it a bit shorter, about 248" in ctx.run_calls[1]["node_input"]
        assert result["success"] is True and result["lengths"] == [292, 250]
        assert "requested_char_limit" not in ctx.state["_pending_update:p1"]  # no limit stored

    @pytest.mark.asyncio
    async def test_a_second_miss_is_kept_never_a_failure(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 292)), responses=[self._text(282), self._text(280)])

        result = await _run_edit_op(ctx, self._op(), 0)

        assert len(ctx.run_calls) == 2
        assert result["success"] is True and result["lengths"] == [292, 280]

    @pytest.mark.asyncio
    async def test_longer_stays_under_the_hard_cap(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 120), char_limit=140), responses=[self._text(138)])

        result = await _run_edit_op(ctx, self._op("much_longer"), 0)

        brief = ctx.run_calls[0]["node_input"]
        assert "about 140 characters" in brief and "HARD LIMIT: never more than 140" in brief
        assert result["lengths"] == [120, 138]

    @pytest.mark.asyncio
    async def test_a_stored_limit_is_neither_replaced_nor_cleared(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 180, requested_char_limit=200)), responses=[self._text(150)])

        result = await _run_edit_op(ctx, self._op(), 0)

        assert result["success"] is True
        assert "requested_char_limit" not in ctx.state["_pending_update:p1"]

    @pytest.mark.asyncio
    async def test_a_named_number_wins(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 292)), responses=[self._text(190)])

        result = await _run_edit_op(ctx, self._op(), 0, user_char_limit=200, char_limit_is_max=True)

        brief = ctx.run_calls[0]["node_input"]
        assert "at most 200 characters" in brief and "a bit shorter: about" not in brief
        assert result["lengths"] == [292, 190]

    @pytest.mark.asyncio
    async def test_a_piece_only_edit_gets_no_relative_target(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 292)), responses=[self._text(285)])

        await _run_edit_op(ctx, self._op(edit_reach="part"), 0)

        assert "a bit shorter: about" not in ctx.run_calls[0]["node_input"]

    @pytest.mark.asyncio
    async def test_a_thread_keeps_the_instruction_alone(self):
        ctx = FakeCtx(_edit_state(_thread_post()),
                      responses=['{"text": "A", "parts": ["A", "B", "C"]}'])

        result = await _run_edit_op(ctx, self._op(), 0)

        assert "a bit shorter: about" not in ctx.run_calls[0]["node_input"]
        assert result["success"] is True and "lengths" not in result
        assert result["length_ask"] == "shorter"  # the reply says code's word, never the planner's note

    @pytest.mark.asyncio
    async def test_twenty_percent_shorter_is_a_target_and_an_eight_percent_cut_is_fed_back(self):
        # 243 -> 224 with no target, the reply "20% shorter".
        ctx = FakeCtx(_edit_state(_post(post="y" * 243)), responses=[self._text(224), self._text(196)])

        result = await _run_edit_op(ctx, self._op("", relative_percent=-20), 0)

        brief = ctx.run_calls[0]["node_input"]
        assert "The user asked for it 20% shorter: about 194 characters per post" in brief
        assert "between ~170 and ~218" in brief
        assert "asked for it 20% shorter, about 194" in ctx.run_calls[1]["node_input"]
        assert result["lengths"] == [243, 196] and result["length_ask"] == "shorter"
        assert "requested_char_limit" not in ctx.state["_pending_update:p1"]

    @pytest.mark.asyncio
    async def test_a_dropped_target_still_measures_the_lengths(self):
        # QA FIX 2: the percent dropped, the reply said change_note's "20% longer" on +36%.
        ctx = FakeCtx(_edit_state(_post(post="y" * 165)), responses=[self._text(225)])
        op = self._op("")
        op._dropped_length_ask = "longer"

        result = await _run_edit_op(ctx, op, 0)

        assert "The user asked for it" not in ctx.run_calls[0]["node_input"]  # no target
        assert len(ctx.run_calls) == 1
        assert result["lengths"] == [165, 225] and result["length_ask"] == "longer"

    @pytest.mark.asyncio
    async def test_thirty_percent_longer_is_a_target(self):
        ctx = FakeCtx(_edit_state(_post(post="y" * 200)), responses=[self._text(255)])

        result = await _run_edit_op(ctx, self._op("", relative_percent=30), 0)

        assert "The user asked for it 30% longer: about 260 characters" in ctx.run_calls[0]["node_input"]
        assert result["lengths"] == [200, 255] and result["length_ask"] == "longer"


@pytest.mark.asyncio
async def test_no_stored_or_new_edit_limit_keeps_existing_behavior():
    ctx = FakeCtx(
        _edit_state(_post()),
        responses=['{"text": "' + "x" * 344 + '", "parts": null}'],
    )
    op = EditOperation(post_id="p1", op="polish", instruction="Improve clarity")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    assert "Character limit: ABSOLUTE RULE" not in ctx.run_calls[0]["node_input"]
    assert "requested_char_limit" not in ctx.state["_pending_update:p1"]


# ---------------------------------------------------------------------------
# Retry feedback + exhaustion categories
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_empty_result_is_retried_with_empty_specific_feedback():
    """A whitespace-only reply parses fine, so only the emptiness check catches
    it. The retry must say WHAT was wrong — a bare re-ask reproduces it."""
    ctx = FakeCtx(
        _edit_state(_post()),
        responses=['{"text": "   ", "parts": null}', '{"text": "Real body", "parts": null}'],
    )
    op = EditOperation(post_id="p1", op="rewrite", instruction="shorter")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    assert len(ctx.run_calls) == 2
    assert "The result was empty" in ctx.run_calls[1]["node_input"]
    assert ctx.state["_pending_update:p1"]["content"] == "Real body"


class TestCharLimitRetryConvergence:
    """Regression. char_limit 280 was set
    AFTER three ~280-char posts existed, then the user asked to ADD a sentence to
    the 283-char one. All five attempts came back over the limit and the edit was
    dropped with "Failed: could not fit post within character limit."

    Two things made it unwinnable: the writer never saw the text it was rejected
    for (so it re-derived the same result five times), and it was never told the
    source was already over the limit.
    """

    @pytest.mark.asyncio
    async def test_rejected_text_is_shown_back_to_the_writer(self):
        ctx = FakeCtx(
            _edit_state(_post(), char_limit=10),
            responses=['{"text": "WAY TOO LONG TO FIT", "parts": null}', '{"text": "short", "parts": null}'],
        )
        op = EditOperation(post_id="p1", op="rewrite", instruction="add a CTA")
        result = await _run_edit_op(ctx, op, 0)

        retry_brief = ctx.run_calls[1]["node_input"]
        assert "Your previous attempt was:\nWAY TOO LONG TO FIT" in retry_brief
        assert result["success"] is True and result["kind"] == "updated"

    @pytest.mark.asyncio
    async def test_source_already_over_the_limit_is_stated_in_the_brief(self):
        """The exact prod shape: a 283-char post under a 280 limit."""
        ctx = FakeCtx(
            _edit_state(_post(post="a" * 283), char_limit=280),
            responses=['{"text": "' + "b" * 200 + '", "parts": null}'],
        )
        op = EditOperation(post_id="p1", op="rewrite", instruction="add a sentence")
        await _run_edit_op(ctx, op, 0)

        brief = ctx.run_calls[0]["node_input"]
        assert "current text is ALREADY 283 characters, over the limit" in brief
        assert "cut at least 3 characters" in brief

    @pytest.mark.asyncio
    async def test_last_attempt_drops_the_edit_and_only_asks_to_shorten(self):
        """Attempts 1-4 fight "apply the instruction AND fit". The last one is a
        single job — shrink the best over-limit result, which already carries the
        requested change."""
        over = '{"text": "' + ("a" * 40) + '", "parts": null}'
        shorter_over = '{"text": "' + ("b" * 20) + '", "parts": null}'
        fits = '{"text": "' + ("c" * 9) + '", "parts": null}'
        ctx = FakeCtx(
            _edit_state(_post(), char_limit=10),
            responses=[over, shorter_over, over, over, fits],
        )
        op = EditOperation(post_id="p1", op="rewrite", instruction="add a CTA")
        result = await _run_edit_op(ctx, op, 0, user_char_limit=10)

        final_brief = ctx.run_calls[-1]["node_input"]
        assert "Shorten the text below to at most 10 characters" in final_brief
        assert "add a CTA" not in final_brief  # the edit instruction is gone
        assert "b" * 20 in final_brief  # the SHORTEST over-limit attempt is the base
        assert "It is currently 20 characters" in final_brief
        assert result["success"] is True and result["kind"] == "updated"
        assert ctx.state["_pending_update:p1"]["content"] == "c" * 9

    @pytest.mark.asyncio
    async def test_shrink_brief_keeps_thread_shape_for_a_translation(self):
        """A thread translation that overruns must be shrunk PER PART and come
        back as a thread — a shrink brief that lost `parts` would silently
        collapse the user's thread into a single post."""
        long_parts = '{"text": "%s", "parts": ["%s", "%s"]}' % ("x" * 40, "x" * 40, "y" * 40)
        ok_parts = '{"text": "uno", "parts": ["uno", "dos"]}'
        ctx = FakeCtx(
            _edit_state(_thread_post(), char_limit=10),
            responses=[long_parts, long_parts, long_parts, long_parts, ok_parts],
        )
        op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
        result = await _run_edit_op(ctx, op, 0)

        final_brief = ctx.run_calls[-1]["node_input"]
        assert "THREAD of 2 parts" in final_brief
        assert "ordered, 2 entries" in final_brief
        assert result["success"] is True and result["kind"] == "created"

    @pytest.mark.asyncio
    async def test_exhaustion_is_logged_at_error_so_error_tracking_sees_it(self, caplog):
        """The user gets "Failed: ..." in chat; before this the backend recorded
        nothing at all, so the failure was invisible in product analytics Error Tracking."""
        too_long = '{"text": "' + ("a" * 50) + '", "parts": null}'
        ctx = FakeCtx(
            _edit_state(_post(), char_limit=10, _session_id="s1", _user_id="u1"),
            responses=[too_long],
        )
        op = EditOperation(post_id="p1", op="rewrite", instruction="expand it")
        with caplog.at_level("ERROR", logger="app.agents.graph.pipeline.edits"):
            result = await _run_edit_op(ctx, op, 0)

        assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE}
        errors = [r for r in caplog.records if r.levelname == "ERROR"]
        assert len(errors) == 1
        assert "exhausted 5 attempts" in errors[0].message
        assert errors[0].failure_kind == "edit_char_limit"
        assert errors[0].session_id == "s1"
        assert errors[0].user_id == "u1"


@pytest.mark.asyncio
async def test_unparseable_json_exhaustion_reports_the_invalid_output_reason():
    """A reply that opens with `{` is never salvaged as plain text, so this is the
    pure invalid_json path. The user must be told the model returned invalid
    output, not the generic 'something went wrong'."""
    ctx = FakeCtx(_edit_state(_post()), responses=["{ not json at all"])  # repeats
    op = EditOperation(post_id="p1", op="rewrite", instruction="shorter")
    result = await _run_edit_op(ctx, op, 0)

    assert result == {"success": False, "reason": FAILURE_REASONS["invalid_json"]}
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert "_pending_update:p1" not in ctx.state


# ---------------------------------------------------------------------------
# edit_dispatch_node
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "node_input, expected_error",
    [
        pytest.param("garbage", UNPARSEABLE_PLAN, id="unparseable"),
        pytest.param(EditPlan(error="The post you mean isn't here."), "The post you mean isn't here.", id="planner-error"),
        pytest.param(EditPlan(operations=[]), "There are no posts to edit in this chat.", id="no-operations"),
    ],
)
async def test_dispatch_bails_out_before_any_writer_run(node_input, expected_error):
    """Three different dead ends, three different messages — they are what the
    user reads, and finalize marks the turn non-billable off this shape. A shared
    string would make an unparseable plan indistinguishable from 'nothing to edit'.
    No writer may run in any of them (each writer run is a paid LLM call)."""
    state = _edit_state(_post()) if node_input == "garbage" else _multi_state()
    ctx = FakeCtx(state)  # no script: a writer run raises
    event = await edit_dispatch_node(ctx, node_input)
    assert event.output == {"updated": 0, "created": 0, "failed": 0, "error": expected_error}
    # An unparseable plan is re-planned once before its line; no writer runs.
    assert [c["run_id"] for c in ctx.run_calls] == (["edit-plan-retry"] if node_input == "garbage" else [])


@pytest.mark.asyncio
async def test_empty_plan_with_posts_on_board_retries_once_and_edits():
    """"make post 1 under 400 characters" with two posts on the board got
    an empty plan (no ops, no error) and the reply "no posts". Posts are there: the
    planner is asked once more, told it planned nothing, and its plan runs."""
    posts = [_post(id="p1", post="Post one"), _post(id="p2", post="Post two")]
    state = _multi_state(*posts, _turn_message="make post 1 under 400 characters")
    retry_plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="Make this post under 400 characters")
    ], referenced_position=1)

    def scripted(_node, _input, *, run_id, **_kw):
        if run_id == "edit-plan-retry":
            return retry_plan
        return '{"text": "Short post one", "parts": null}'

    ctx = FakeCtx(state, run_node=scripted)
    event = await edit_dispatch_node(ctx, EditPlan(operations=[]))

    assert event.output["updated"] == 1
    retry_calls = [call for call in ctx.run_calls if call["run_id"] == "edit-plan-retry"]
    assert len(retry_calls) == 1
    assert retry_calls[0]["node"].name == "edit_planner"
    assert "no operations and no error" in retry_calls[0]["node_input"]
    assert "[2] id=p2" in retry_calls[0]["node_input"]
    assert ctx.state["_pending_update:p1"]["content"] == "Short post one"
    assert "_pending_update:p2" not in ctx.state


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_response", [EditPlan(operations=[]), "not a plan", RuntimeError("failed")])
async def test_empty_plan_still_empty_after_retry_asks_to_rephrase_not_no_posts(retry_response):
    ctx = FakeCtx(_multi_state(_post(id="p1"), _post(id="p2")), responses=[retry_response])
    event = await edit_dispatch_node(ctx, EditPlan(operations=[]))

    # No "rephrase": what to say, with the posts to pick from.
    assert {**event.output, "error": unmark(event.output["error"])} == {"updated": 0, "created": 0, "failed": 0, "error": (
        f"{UNCLEAR_EDIT}\n1. “Original text here”\n2. “Original text here”")}
    assert UNCLEAR_EDIT != NO_POSTS
    assert [call["run_id"] for call in ctx.run_calls] == ["edit-plan-retry"]
    assert not [k for k in ctx.state if k.startswith("_pending_update:")]


@pytest.mark.asyncio
async def test_empty_plan_retry_that_refuses_keeps_its_error_without_a_second_retry():
    """One retry per turn: a re-plan that refuses (here a false post_not_found)
    answers with its error, never a second planner call."""
    ctx = FakeCtx(_multi_state(_post(id="p1"), _post(id="p2")),
                  responses=[EditPlan(error="That isn't a text edit.", error_code="post_not_found")])
    event = await edit_dispatch_node(ctx, EditPlan(operations=[]))

    assert event.output["error"] == "That isn't a text edit."
    assert [call["run_id"] for call in ctx.run_calls] == ["edit-plan-retry"]


@pytest.mark.asyncio
async def test_false_missing_post_error_retries_once_with_current_index_and_edits_third():
    posts = [_post(id=f"p{i}", post=f"Post {i}") for i in range(1, 4)]
    state = _multi_state(*posts, _turn_message="Перепиши третій пост українською")
    original_error = "Post 3 does not exist in the active posts list."
    retry_plan = EditPlan(operations=[
        EditOperation(post_id="p3", op="rewrite", instruction="Rewrite post 3 in Ukrainian")
    ])

    def scripted(_node, _input, *, run_id, **_kw):
        if run_id == "edit-plan-retry":
            return retry_plan
        return '{"text": "Український третій пост", "parts": null}'

    ctx = FakeCtx(state, run_node=scripted)
    event = await edit_dispatch_node(ctx, EditPlan(error=original_error, error_code="post_not_found",
                                                   referenced_position=3))

    assert event.output["updated"] == 1
    assert event.output["created"] == 0
    retry_calls = [call for call in ctx.run_calls if call["run_id"] == "edit-plan-retry"]
    assert len(retry_calls) == 1
    assert retry_calls[0]["node"].name == "edit_planner"
    assert "[3] id=p3" in retry_calls[0]["node_input"]
    assert original_error in retry_calls[0]["node_input"]
    assert ctx.state["_pending_update:p3"]["content"] == "Український третій пост"
    assert not [k for k in state if k.startswith("_pending_post:")]


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_response", [EditPlan(error="Still missing"), "not a plan", RuntimeError("failed")])
async def test_false_missing_post_retry_failure_preserves_original_error(retry_response):
    ctx = FakeCtx(_edit_state(_post()), responses=[retry_response])
    event = await edit_dispatch_node(ctx, EditPlan(error="Original missing-post error",
                                                   error_code="post_not_found"))

    assert event.output["error"] == "Original missing-post error"
    assert [call["run_id"] for call in ctx.run_calls] == ["edit-plan-retry"]
    assert "_pending_update:p1" not in ctx.state


@pytest.mark.asyncio
async def test_planner_error_with_operations_does_not_trigger_retry():
    ctx = FakeCtx(_edit_state(_post()))
    plan = EditPlan(
        operations=[EditOperation(post_id="p1", op="rewrite", instruction="Change")],
        error="Original error",
    )

    event = await edit_dispatch_node(ctx, plan)

    assert event.output["error"] == "Original error"
    assert ctx.run_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "add an image to post 1", "generate a video for post 1", "schedule post 2",
])
async def test_unsupported_non_text_edit_refusal_stands_without_retry(message):
    state = _multi_state(_post(), _post(id="p2"), _turn_message=message)
    ctx = FakeCtx(state)
    event = await edit_dispatch_node(ctx, EditPlan(error="I cannot do that here.",
                                                   error_code="not_text_edit"))
    assert event.output["error"] == "I cannot do that here."
    assert ctx.run_calls == []
    assert not any(key.startswith("_pending_update:") for key in state)


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "Rewrite all posts about video in English.",
    "Rewrite all posts about social media in English.",
])
async def test_media_topic_does_not_block_all_post_rewrite_recovery(message):
    state = _multi_state(_post(), _post(id="p2"), _turn_message=message, language=[])

    def answer(_node, _brief, *, run_id, **_kwargs):
        if run_id == "edit-plan-retry":
            return EditPlan(error="Bulk rewrite unsupported", output_language="English",
                            output_language_quote="in English", scope="all")
        return '{"text":"English","parts":null}'

    ctx = FakeCtx(state, run_node=answer)
    event = await edit_dispatch_node(
        ctx, EditPlan(error="Bulk rewrite unsupported", output_language="English",
                      output_language_quote="in English", scope="all"),
    )
    assert event.output["updated"] == 2
    assert [call["run_id"] for call in ctx.run_calls].count("edit-plan-retry") == 1
    assert "_pending_update:p1" in state and "_pending_update:p2" in state


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "Add a video to all posts in English",
    "Make a video for all posts in English",
])
async def test_media_action_keeps_planner_refusal(message):
    state = _multi_state(_post(), _post(id="p2"), _turn_message=message, language=[])
    ctx = FakeCtx(state)
    event = await edit_dispatch_node(
        ctx, EditPlan(error="Bulk rewrite unsupported", output_language="English",
                      output_language_quote="in English", scope="all", error_code="not_text_edit"),
    )
    assert event.output["error"] == "Bulk rewrite unsupported"
    assert ctx.run_calls == []
    assert not any(key.startswith("_pending_update:") for key in state)


def test_video_topic_allows_false_post_reference_retry():
    """A post ABOUT video is a text edit: the planner's code is post_not_found."""
    state = _multi_state(_post(), _post(id="p2"), _post(id="p3"),
                         _turn_message="Rewrite post 3 about video")
    assert should_retry_false_post_error(state, EditPlan(
        error="Post 3 not found", error_code="post_not_found", referenced_position=3))


@pytest.mark.asyncio
async def test_quick_translation_with_empty_board_does_not_report_updated():
    state = _multi_state(**_translate_turn("Spanish"))
    ctx = FakeCtx(state)
    hallucinated = EditPlan(operations=[
        EditOperation(post_id="nonexistent", op="translate", instruction="Translate", target_language="Spanish"),
    ])
    event = await edit_dispatch_node(ctx, hallucinated)
    assert "no posts" in event.output["error"].lower()
    assert event.output["updated"] == event.output["created"] == 0
    assert ctx.run_calls == []


@pytest.mark.parametrize(
    "raw, expected",
    [("null", ""), ("None", ""), ("n/a", ""), ("NA", ""), ("  undefined  ", ""),
     ("", ""), (None, ""), ("No post with that id.", "No post with that id.")],
)
def test_edit_plan_error_normalizes_nullish_tokens(raw, expected):
    """gemini-flash fills optional string fields with the literal "null". Since
    `if plan.error` gates the whole branch, an unnormalized token aborts a
    perfectly good plan and shows the user the word "null"."""
    assert EditPlan(operations=[], error=raw).error == expected


@pytest.mark.asyncio
async def test_dispatch_summary_counts_updated_created_and_failed_separately():
    """updated/created/failed drive three different finalize messages and the
    billing flag; collapsing them (e.g. counting a translation as an update)
    tells the user their original was overwritten when it wasn't."""
    state = _multi_state(_post(), _post(id="p2", post="Second post"))
    ctx = FakeCtx(state, run_node=_script_by_op({
        "edit0": '{"text": "Rewritten", "parts": null}',
        "edit1": '{"text": "Hola", "parts": null}',
    }))
    plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="shorter"),
        EditOperation(post_id="p2", op="translate", instruction="t", target_language="Spanish"),
        EditOperation(post_id="p9", op="rewrite", instruction="shorter"),
    ])
    event = await edit_dispatch_node(ctx, plan)

    assert {**event.output, "failures": [unmark(f) for f in event.output["failures"]]} == {
        # p9 is one char from p1 and p2: a tie, unresolved — the posts to pick from are listed
        "updated": 1, "created": 1, "failed": 1,
        "failures": [f"{POST_NOT_FOUND}\n1. “Original text here”\n2. “Second post”"],
    }
    assert "_pending_update:p1" in ctx.state
    assert "_pending_update:p2" not in ctx.state  # translate never touches the original


@pytest.mark.asyncio
async def test_all_post_language_rewrite_persists_for_later_create_and_explicit_override():
    state = _multi_state(
        _post(), _post(id="p2", post="Second post"),
        _turn_message="These posts should be in English", language=[],
    )
    ctx = FakeCtx(state, run_node=_script_by_op({
        "edit0": '{"text": "English first", "parts": null}',
        "edit1": '{"text": "English second", "parts": null}',
    }))
    plan = EditPlan(output_language="english", output_language_quote="in English", operations=[
        EditOperation(post_id=post_id, op="rewrite", instruction="Write in English")
        for post_id in ("p1", "p2")
    ])

    assert (await edit_dispatch_node(ctx, plan)).output["updated"] == 2
    assert state["_chat_output_language"] == "English"
    state["_turn_message"] = "Напиши ще один пост про маркетинг"
    assert normalize_plan(state, PostPlan(brief="marketing")).languages == ["English"]
    state["language"] = [{"name": "Polish"}]
    assert normalize_plan(state, PostPlan(brief="marketing")).languages == ["Polish"]
    state["language"] = []
    state["_turn_message"] = "Тепер ці пости зроби українською"
    ukrainian = EditPlan(output_language="Ukrainian", output_language_quote="українською", operations=[
        EditOperation(post_id=post_id, op="rewrite", instruction="Write in Ukrainian")
        for post_id in ("p1", "p2")
    ])
    assert (await edit_dispatch_node(ctx, ukrainian)).output["updated"] == 2
    assert state["_chat_output_language"] == "Ukrainian"


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", [
    "translate", "quick_translate", "no_language_cue", "selected", "failed", "planner_error",
])
async def test_edit_does_not_save_language_without_successful_all_post_rewrite(scenario):
    state = _multi_state(
        _post(), _post(id="p2", post="Second post"),
        _turn_message="These posts should be in English", language=[],
    )
    plan = EditPlan(output_language="English", output_language_quote="in English", operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="Write in English"),
        EditOperation(post_id="p2", op="rewrite", instruction="Write in English"),
    ])
    scripted = {
        "edit0": '{"text": "English first", "parts": null}',
        "edit1": '{"text": "English second", "parts": null}',
    }
    if scenario == "translate":
        plan.operations[0].op = "translate"
        plan.operations[0].target_language = "English"
    elif scenario == "quick_translate":
        state.update(_translate_turn("English"))
    elif scenario == "no_language_cue":
        state["_turn_message"] = "Make them shorter"
    elif scenario == "selected":
        state["selected_post_id"] = "p1"
    elif scenario == "failed":
        scripted = {"edit0": RuntimeError("writer down"), "edit1": RuntimeError("writer down")}
    elif scenario == "planner_error":
        plan.error = "Cannot edit these"
    ctx = FakeCtx(state, run_node=_script_by_op(scripted))

    await edit_dispatch_node(ctx, plan)

    assert "_chat_output_language" not in state


@pytest.mark.asyncio
async def test_all_post_language_rewrite_runs_after_two_false_planner_refusals():
    posts = [
        _post(id="p1", post="First"),
        _thread_post(id="p2", post="First thread", parts=["First thread", "Second thread"]),
        _post(id="p3", post="Third", requested_char_limit=280),
        _post(id="p4", post="Fourth", media=[{"url": "kept.png"}], db_post_id=41),
    ]
    state = _multi_state(*posts, _turn_message="Перепиши всі мої пости українською", language=[])

    def answer(_node, brief, *, run_id, **_kwargs):
        if run_id == "edit-plan-retry":
            return EditPlan(error="Bulk rewrite unsupported", output_language="Ukrainian",
                            output_language_quote="українською", scope="all")
        index = int(run_id.split("-")[0][4:])
        if index == 1:
            return '{"text":"Перший","parts":["Перший","Другий"]}'
        return f'{{"text":"Український {index}","parts":null}}'

    ctx = FakeCtx(state, run_node=answer)
    first = EditPlan(error="Bulk rewrite unsupported", output_language="Ukrainian",
                     output_language_quote="українською", scope="all")
    result = await edit_dispatch_node(ctx, first)

    assert result.output == {"updated": 4, "created": 0, "failed": 0, "failures": []}
    assert [post["id"] for post in state["posts"]] == ["p1", "p2", "p3", "p4"]
    assert posts[3]["media"] == [{"url": "kept.png"}]
    assert posts[3]["db_post_id"] == 41
    assert state["_pending_update:p2"]["parts"] == ["Перший", "Другий"]
    assert "280 characters" in next(call["node_input"] for call in ctx.run_calls if call["run_id"] == "edit2-try1")
    assert state["_chat_output_language"] == "Ukrainian"
    assert [call["run_id"] for call in ctx.run_calls].count("edit-plan-retry") == 1


@pytest.mark.asyncio
async def test_partial_all_post_rewrite_does_not_change_standing_language():
    state = _multi_state(*[_post(id=f"p{i}") for i in range(4)],
                         _turn_message="Rewrite all my posts in English", language=[])
    scripted = {f"edit{i}": '{"text":"English text","parts":null}' for i in range(3)}
    scripted["edit3"] = RuntimeError("writer down")
    ctx = FakeCtx(state, run_node=_script_by_op(scripted))
    plan = EditPlan(output_language="English", output_language_quote="in English", operations=[
        EditOperation(post_id=f"p{i}", op="rewrite", instruction="Rewrite in English")
        for i in range(4)
    ])

    result = await edit_dispatch_node(ctx, plan)

    assert result.output["updated"] == 3
    assert result.output["failed"] == 1
    assert "_chat_output_language" not in state


@pytest.mark.asyncio
@pytest.mark.parametrize("message, language, selected", [
    ("Перепиши п'ятий пост українською", "Ukrainian", None),
    ("Перепиши всі мої пости українською", "Ukrainian", "p1"),
    ("Додай українські переклади до всіх постів", "Ukrainian", None),
    ("Rewrite all my posts", None, None),
])
async def test_all_post_fallback_keeps_first_error_without_clear_scope_and_language(message, language, selected):
    state = _multi_state(_post(), _post(id="p2"), _turn_message=message,
                         selected_post_id=selected)
    ctx = FakeCtx(state, responses=[EditPlan(error="Still cannot", output_language=language)])
    first = EditPlan(error="Cannot", output_language=language)

    result = await edit_dispatch_node(ctx, first)

    assert result.output["error"] == "Cannot"
    assert not any(key.startswith("_pending_update:") for key in state)


@pytest.mark.asyncio
async def test_two_rewrites_on_one_post_do_not_report_a_lost_update():
    """The planner is instructed to emit one op per post, but nothing enforces it.
    Every op the summary counts as `updated` must correspond to a staged update —
    otherwise the user is told two edits landed and gets one."""
    ctx = FakeCtx(_edit_state(_post()), run_node=_script_by_op({
        "edit0": '{"text": "FIRST", "parts": null}',
        "edit1": '{"text": "SECOND", "parts": null}',
    }))
    plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="rewrite", instruction="make it shorter"),
        EditOperation(post_id="p1", op="rewrite", instruction="add an emoji"),
    ])
    event = await edit_dispatch_node(ctx, plan)

    staged = [k for k in ctx.state if k.startswith("_pending_update:")]
    assert event.output["updated"] == len(staged)


# ---------------------------------------------------------------------------
# Which route an edit's writer runs on, by who chose its model (the cloud's twin to
# GPT-6 Luna for a model no user chose, test_graph_edit_loop_cloud)
# ---------------------------------------------------------------------------
EDIT_WRITER_MODEL_CHOICES = [
    # Neither the post nor the session names a model: the first active row is
    # the system's choice.
    (None, None),
    # The post's own model is the one it was written on, the composer's
    # untouched default (a session model without `picked`) the system's.
    (WRITER_SLUG, None),
    (None, {"slug": WRITER_SLUG}),
    (WRITER_SLUG, {"slug": WRITER_SLUG, "picked": False}),
    # The session model the user picked in the picker: the user's choice.
    (None, {"slug": WRITER_SLUG, "picked": True}),
    (WRITER_SLUG, {"slug": WRITER_SLUG, "picked": True}),
]


async def edit_writer_routes(monkeypatch, post_model, session) -> list[str]:
    """The routes of the writer a rewrite runs, the post's model and the session's as given."""
    monkeypatch.setattr(edits, "get_active_model_slugs", lambda: [WRITER_SLUG])
    extra = {"models": session} if session else {}
    ctx = FakeCtx(
        _edit_state(_post(model=post_model), **extra),
        responses=['{"text": "New shorter text", "parts": null}'],
    )

    result = await _run_edit_op(ctx, EditOperation(post_id="p1", op="rewrite", instruction="shorter"), 0)

    assert result["success"] is True
    return [r.model for r in ctx.run_calls[0]["node"].model.routes()]


@pytest.mark.asyncio
@pytest.mark.skipif(edition.CLOUD, reason="the cloud's key route: test_graph_edit_loop_cloud")
@pytest.mark.parametrize("post_model, session", EDIT_WRITER_MODEL_CHOICES)
async def test_an_edit_writer_runs_claude_through_openrouter_whoever_chose_it(monkeypatch, post_model, session):
    """No key route and no system rule: Claude runs as Claude through OpenRouter."""
    assert await edit_writer_routes(monkeypatch, post_model, session) == ["openrouter/anthropic/claude-sonnet-4.5"]


@pytest.mark.asyncio
@pytest.mark.parametrize("other_posts", [True, False])
async def test_a_move_writer_is_told_the_other_post_is_edited_apart(other_posts):
    """Post 1's writer read "Move it to the bottom of the post about reading"
    and said in shortfall the post about reading "wasn't provided" — printed in the reply."""
    from app.agents.graph.pipeline.edit_post_ids import OTHER_POSTS_NOTE

    ctx = FakeCtx(_edit_state(_post()), responses=['{"text": "Original text", "parts": null}'])
    op = EditOperation(post_id="p1", op="polish", instruction='Remove the last word "here"')
    result = await _run_edit_op(ctx, op, 0, other_posts=other_posts)
    assert result["success"] is True
    assert (OTHER_POSTS_NOTE in str(ctx.run_calls[0]["node_input"])) is other_posts
