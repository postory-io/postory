"""Graph engine: the EDIT branch's minimal-change op (``op="polish"``).

Regression cover for a reported case where every edit was a rewrite: a user who
hand-wrote a post and asked for a light touch got a from-scratch marketing
rewrite back, when what they wanted was nearly the same text, only smoothed.

The fix is one extra op whose whole job is to NOT rewrite. So what is tested here
is what the brief promises the user's text (nothing else can enforce it — the
writer is an LLM), that polish persists like a rewrite, and that the planner is
actually taught to choose between the two.

Sibling files: test_graph_edit_loop.py (control flow), test_graph_edit_output_shape.py
(reply shapes).
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.edit_planner_prompt import _EDIT_PLANNER_INSTRUCTION
from app.agents.graph.pipeline.edits import (
    _build_edit_brief,
    _run_edit_op,
    edit_dispatch_node,
)
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"

# The user's own post: quirky punctuation and casing a rewrite would "clean up".
USER_TEXT = "shipped the thing today. took 3 weeks, worth it — ship small, ship often"


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """Pin what WRITER_SLUG resolves to — see test_graph_edit_loop.py for the full
    rationale. `db` is requested only so the live-registry check runs for real."""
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


def _state(*posts, **extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": list(posts)}
    state.update(extra)
    return state


def _post(post_id="p1", text=USER_TEXT):
    return {"id": post_id, "post": text, "model": WRITER_SLUG}


def _script_by_op(mapping):
    """Answer per edit op (run_id prefix), not per call — dispatch fans ops out
    through asyncio.gather, so call order is nondeterministic."""

    def _run(node, node_input, *, run_id, override_isolation_scope=None, **_kw):
        return mapping[run_id.split("-")[0]]

    return _run


# ---------------------------------------------------------------------------
# The brief
# ---------------------------------------------------------------------------


class TestPolishBrief:
    """The brief is the entire mechanism. A polish that reads like the rewrite
    brief silently reintroduces the bug — the writer has no other signal that the
    text it was handed is the user's own."""

    def test_it_carries_the_instruction_and_forbids_everything_else(self):
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="polish", instruction="fix the grammar"),
            USER_TEXT, "",
        )
        assert "fix the grammar" in brief
        assert "NOTHING else" in brief
        assert "byte-for-byte identical" in brief

    def test_a_tone_instruction_changes_the_sentences_that_carry_it(self):
        """"make it a bit punchier" came back word for word, and the reply said the post already did it."""
        brief = " ".join(_build_edit_brief(
            EditOperation(post_id="p1", op="polish", instruction="make it a bit punchier"), USER_TEXT, "").split())
        assert "An instruction about tone or style (punchier, warmer, bolder) changes the wording" in brief
        assert "unchanged only where the instruction asks for nothing it lacks" in brief
        assert "leave the rest byte-for-byte identical" in brief

    def test_the_users_current_text_is_quoted_verbatim(self):
        """A minimal-change edit is impossible without the exact text to diff
        against — a paraphrased or truncated body guarantees a rewrite."""
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="polish", instruction="add one closing line"),
            USER_TEXT, "",
        )
        assert brief.endswith(f"\n\n## Current post text\n{USER_TEXT}")

    def test_rewrite_is_still_free_to_restate_the_post(self):
        """The two briefs must stay different. If polish's preservation clause
        leaked into rewrite, "give me a different version" would return the same
        post back — the opposite failure, equally user-visible."""
        brief = _build_edit_brief(
            EditOperation(post_id="p1", op="rewrite", instruction="another angle"),
            USER_TEXT, "",
        )
        assert "byte-for-byte identical" not in brief
        assert "applying this instruction EXACTLY: another angle" in brief


# ---------------------------------------------------------------------------
# The planner
# ---------------------------------------------------------------------------


class TestPlannerCanChoosePolish:
    """A new op the planner is never told about is dead code: the model keeps
    emitting the only op it knows, and the defect survives the fix."""

    def test_the_schema_accepts_it(self):
        assert EditOperation(post_id="p1", op="polish", instruction="fix a typo").op == "polish"

    def test_the_instruction_documents_the_op_and_the_discriminator(self):
        assert 'op="polish"' in _EDIT_PLANNER_INSTRUCTION
        # The discriminator, not just the op: whose post the user wants back.
        assert "polish vs rewrite" in _EDIT_PLANNER_INSTRUCTION

    def test_language_rewrite_replaces_but_translation_adds_a_copy(self):
        assert "translate vs rewrite in another language" in _EDIT_PLANNER_INSTRUCTION
        assert '"Add X translation."' in _EDIT_PLANNER_INSTRUCTION
        assert "target language named in the instruction" in _EDIT_PLANNER_INSTRUCTION
        assert "rewrite in another language" in EditOperation.model_fields["op"].description


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_polish_updates_the_post_in_place_like_a_rewrite():
    """Same persistence contract as rewrite (staged update, history keeps the old
    copy) — polish differs only in what the writer is asked for. A polish that
    created a NEW post would leave the user with two copies to reconcile."""
    ctx = FakeCtx(
        _state(_post()),
        responses=['{"text": "Shipped the thing today. Took 3 weeks, worth it — ship small, ship often", "parts": null}'],
    )
    op = EditOperation(post_id="p1", op="polish", instruction="fix the capitalisation")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    assert ctx.state["_pending_update:p1"]["content"].startswith("Shipped the thing today.")
    assert not [k for k in ctx.state if k.startswith("_pending_post:")]


@pytest.mark.asyncio
async def test_language_rewrite_updates_only_second_post_in_place():
    instruction = "Rewrite only the second post in Ukrainian; keep its decision-ownership angle"
    ctx = FakeCtx(
        _state(_post("p1", "FIRST"), _post("p2", "SECOND"), _post("p3", "THIRD")),
        responses=['{"text": "Український пост", "parts": null}'],
    )
    plan = EditPlan(operations=[EditOperation(post_id="p2", op="rewrite", instruction=instruction)])

    event = await edit_dispatch_node(ctx, plan)

    assert event.output["updated"] == 1
    assert event.output["created"] == 0
    assert ctx.state["_pending_update:p2"]["content"] == "Український пост"
    assert not [k for k in ctx.state if k.startswith("_pending_post:")]
    assert [post["post"] for post in ctx.state["posts"]] == ["FIRST", "SECOND", "THIRD"]
    brief = _build_edit_brief(plan.operations[0], "SECOND", "")
    assert instruction in brief


@pytest.mark.asyncio
async def test_a_polish_and_a_rewrite_of_one_post_cannot_both_be_reported_as_applied():
    """Both ops stage `_pending_update:<id>`, so run in parallel one overwrites the
    other. The de-dupe used to key on op == "rewrite" alone, which let a polish and
    a rewrite through together and told the user two edits landed."""
    ctx = FakeCtx(_state(_post()), run_node=_script_by_op({
        "edit0": '{"text": "POLISHED", "parts": null}',
        "edit1": '{"text": "REWRITTEN", "parts": null}',
    }))
    plan = EditPlan(operations=[
        EditOperation(post_id="p1", op="polish", instruction="fix the typo"),
        EditOperation(post_id="p1", op="rewrite", instruction="another angle"),
    ])
    event = await edit_dispatch_node(ctx, plan)

    staged = [k for k in ctx.state if k.startswith("_pending_update:")]
    assert event.output["updated"] == len(staged) == 1
    assert event.output["failed"] == 1
