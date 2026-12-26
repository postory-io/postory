"""Graph engine: what the edit loop DOES with the shape a writer replies in.

Split out of ``test_graph_edit_loop.py`` (500-line cap). That file pins the loop's
control flow — run_id/isolation scope, retries, exhaustion categories. This one
pins the branch it feeds: how ``parsed.parts`` is turned into a persisted post,
and which texts the character limit is enforced against.

These are the paths where a wrong answer is SILENT: a thread whose tail is over
the platform limit is accepted and fails at publish time; a one-part reply
becomes a "thread"; a multi-part rewrite is truncated with no failure reported.
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline.edits import MAX_ATTEMPTS, _run_edit_op, edit_dispatch_node
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan
from app.agents.graph.pipeline.writers import FAILURE_REASONS
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """Pin what WRITER_SLUG resolves to (see test_graph_edit_loop.py for the full
    rationale): create_graph_writer runs for real, so _get_config must state a
    non-Google provider — the JSON-contract writer the scripted replies match —
    instead of inheriting whatever the ai_models row happens to say. `db` is
    requested only so the live-registry check below runs against a real session."""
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


def _single_state(**extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [{"id": "p1", "post": "Original text here", "model": WRITER_SLUG}],
    }
    state.update(extra)
    return state


def _thread_state(**extra):
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [{
            "id": "p1",
            "post": "PART_ONE",
            "parts": ["PART_ONE", "PART_TWO", "PART_THREE"],
            "is_thread": True,
            "model": WRITER_SLUG,
        }],
    }
    state.update(extra)
    return state


@pytest.mark.asyncio
async def test_char_limit_is_enforced_on_every_translated_part_not_just_the_first():
    """A thread translate is the one edit op that returns a whole parts list, and
    the limit is PER PART (the brief says so). Checking only part 1 lets an
    over-limit tail through: the post looks fine in the app and the platform
    rejects the thread at publish time, long after the turn was billed.

    Part 1 here is well under the limit, so only iterating past it can catch part 2.
    """
    over_limit_part = "D" * 50
    ctx = FakeCtx(
        _thread_state(char_limit=30),
        responses=[
            '{"text": "UNO", "parts": ["UNO", "' + over_limit_part + '", "TRES"]}',
            '{"text": "UNO", "parts": ["UNO", "DOS", "TRES"]}',
        ],
    )
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    assert len(ctx.run_calls) == 2, "the over-limit second part must be rejected and retried"
    assert "Post is 50 characters" in ctx.run_calls[1]["node_input"]
    assert result["success"] is True and result["kind"] == "created"
    pending = [k for k in ctx.state if k.startswith("_pending_post:")]
    assert ctx.state[pending[0]]["parts"] == ["UNO", "DOS", "TRES"]


@pytest.mark.asyncio
async def test_a_one_element_parts_reply_is_persisted_as_a_single_post():
    """Models routinely wrap a single post in a one-element `parts` list. Storing
    that as `parts=["Solo"], is_thread=True` would show a thread badge on a single
    post and send it down the multi-tweet publish path. `parts[0]` still wins over
    `text` — the list is authoritative when present."""
    ctx = FakeCtx(_single_state(), responses=['{"text": "ignored", "parts": ["Solo"]}'])
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "created"
    new_post = ctx.state[next(k for k in ctx.state if k.startswith("_pending_post:"))]
    assert new_post["post"] == "Solo"
    assert new_post["parts"] is None
    assert new_post["is_thread"] is False


@pytest.mark.asyncio
async def test_a_single_post_translated_into_parts_stays_one_post():
    """The source is one post, so its translation is one: a writer that answers in `parts` made the copy a
    thread the user never asked for. Every part's text stays, joined."""
    ctx = FakeCtx(_single_state(), responses=['{"text": "UNO", "parts": ["UNO", "DOS"]}'])
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "created"
    new_post = ctx.state[next(k for k in ctx.state if k.startswith("_pending_post:"))]
    assert new_post["post"] == "UNO\n\nDOS"
    assert new_post["parts"] is None and new_post["is_thread"] is False


@pytest.mark.asyncio
async def test_a_translated_thread_is_still_a_thread():
    ctx = FakeCtx(_thread_state(), responses=['{"text": "UNO", "parts": ["UNO", "DOS", "TRES"]}'])
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "created"
    new_post = ctx.state[next(k for k in ctx.state if k.startswith("_pending_post:"))]
    assert new_post["parts"] == ["UNO", "DOS", "TRES"] and new_post["is_thread"] is True


@pytest.mark.asyncio
async def test_a_multi_part_rewrite_reply_is_joined_into_one_post():
    """Pins the branch boundary: the EDIT branch never converts a single post into
    a thread — "turn this into a thread" belongs to THREAD_EDIT. A writer that
    answers a rewrite with a parts list has them joined into one post (dropping
    parts 2..N would lose content; a retry for the shape failed 5 of 5 on GPT-6
    Luna, 11), checked as one, and the staged update must carry NO
    `parts` key: writing one would make persist_post_update stamp `parts=[content]`
    onto a post that is not a thread."""
    ctx = FakeCtx(_single_state(), responses=[
        '{"text": "NEW", "parts": ["NEW", "EXTRA"]}',
    ])
    op = EditOperation(post_id="p1", op="rewrite", instruction="turn it into a thread")
    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] is True and result["kind"] == "updated"
    staged = ctx.state["_pending_update:p1"]
    assert staged["content"] == "NEW\n\nEXTRA"
    assert "parts" not in staged


@pytest.mark.asyncio
async def test_translating_a_thread_never_silently_degrades_it_to_one_post():
    """The brief tells the writer "Keep the same number of parts", and that prompt
    line is the ONLY thing enforcing it — nothing checks the reply. When a model
    ignores it, the user asked to translate a 3-part thread and gets a 1-part post
    back, with a success message and a billed generation."""
    ctx = FakeCtx(_thread_state(), responses=['{"text": "SOLO", "parts": null}'])
    op = EditOperation(post_id="p1", op="translate", instruction="t", target_language="Spanish")
    result = await _run_edit_op(ctx, op, 0)

    pending = [k for k in ctx.state if k.startswith("_pending_post:")]
    assert result["success"] is False or ctx.state[pending[0]]["parts"] is not None


class TestContentEditOfAThreadIsAllOrNothing:
    """A polish/rewrite OVERWRITES the post it targets, so its reply shape decides
    what the user keeps. Half-applying is invisible: the summary says "Updated!"
    either way. Changing the part count is THREAD_EDIT's job — this branch must
    hand back exactly the thread it was given, edited, or fail.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize("op_name", ["polish", "rewrite"])
    async def test_every_part_is_edited_and_persisted(self, op_name):
        ctx = FakeCtx(
            _thread_state(),
            responses=['{"text": "A", "parts": ["A", "B", "C"]}'],
        )
        op = EditOperation(post_id="p1", op=op_name, instruction="fix the typos")
        result = await _run_edit_op(ctx, op, 0)

        assert result["success"] is True and result["kind"] == "updated"
        assert "PART_THREE" in ctx.run_calls[0]["node_input"], "the writer never saw the tail"
        assert ctx.state["_pending_update:p1"]["parts"] == ["A", "B", "C"]

    @pytest.mark.asyncio
    async def test_a_single_post_reply_is_rejected_and_retried(self):
        """The exact prod shape: the writer answers a thread edit with one post.
        Persisting it would keep parts 2..N unedited under a success message."""
        ctx = FakeCtx(
            _thread_state(),
            responses=[
                '{"text": "ONLY_ONE", "parts": null}',
                '{"text": "A", "parts": ["A", "B", "C"]}',
            ],
        )
        op = EditOperation(post_id="p1", op="rewrite", instruction="punchier")
        result = await _run_edit_op(ctx, op, 0)

        assert "THREAD of 3 parts but you returned 1" in ctx.run_calls[1]["node_input"]
        assert result["success"] is True and result["kind"] == "updated"
        assert ctx.state["_pending_update:p1"]["parts"] == ["A", "B", "C"]

    @pytest.mark.asyncio
    async def test_a_wrong_part_count_fails_loudly_rather_than_reshaping_the_thread(self):
        """Two parts back for a three-part thread would DELETE part 3 (or, going the
        other way, invent one). After the retries are spent the op must report a
        failure — nothing may be staged, because a partial thread is not an edit."""
        ctx = FakeCtx(_thread_state(), responses=['{"text": "A", "parts": ["A", "B"]}'])
        op = EditOperation(post_id="p1", op="polish", instruction="fix the grammar")
        result = await _run_edit_op(ctx, op, 0)

        assert result == {"success": False, "reason": FAILURE_REASONS["wrong_shape"]}
        assert len(ctx.run_calls) == MAX_ATTEMPTS
        assert "_pending_update:p1" not in ctx.state


@pytest.mark.asyncio
async def test_plan_level_char_limit_reaches_every_operation_of_the_plan():
    """`user_char_limit` lives on the PLAN, not the op — "make them both under 100
    chars" is one planner field fanned out to N ops. Dropping the passthrough is
    invisible: every op still succeeds, just without the limit the user asked for.
    Two posts, so each op is checked (and no two ops share a post_id — see B3)."""
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [
            {"id": "p1", "post": "Original one", "model": WRITER_SLUG},
            {"id": "p2", "post": "Original two", "model": WRITER_SLUG},
        ],
        "_turn_message": "make them both under 100 chars",
    }
    ctx = FakeCtx(state, responses=['{"text": "Short body.", "parts": null}'])
    plan = EditPlan(
        length_counts="post_characters", user_char_limit=100, char_limit_quote="under 100 chars", char_limit_is_max=True,
        operations=[
            EditOperation(post_id="p1", op="rewrite", instruction="shorter"),
            EditOperation(post_id="p2", op="rewrite", instruction="shorter"),
        ],
    )
    event = await edit_dispatch_node(ctx, plan)

    assert event.output == {"updated": 2, "created": 0, "failed": 0, "failures": []}
    assert len(ctx.run_calls) == 2
    for call in ctx.run_calls:
        assert "at most 100 characters" in call["node_input"]
        assert "user-requested (100 chars)" in call["node_input"]


class TestEachPostsVersionsReadTheirOwnEdit:
    """"Make post 1 shorter and end post 2 with …": post 1's Facebook version read the whole message and took
    post 2's ending too."""

    MESSAGE = "make post 1 shorter and end post 2 with Link in bio"
    OPS = (("p1", "Make it shorter."), ("p2", "End it with Link in bio."))

    async def _versions(self, ops, **extra) -> dict[str, str]:
        """``{post id: what its Facebook version was told the user asked}``."""
        from app.services.sessions.accounts import CONTEXTS_KEY

        ig, fb = "ig-1", "fb-1"
        ctx = FakeCtx({
            "mode": {"name": "Auto", "slug": "auto"}, "_turn_message": self.MESSAGE,
            "social_connection_id": ig, "social_connection_platform": "instagram", "_social_connection_data": {},
            "social_connection_ids": [ig, fb], CONTEXTS_KEY: {fb: {"platform": "facebook", "username": "page"}},
            "posts": [{"id": pid, "post": f"Original text of {pid}", "parts": None, "is_thread": False,
                       "model": WRITER_SLUG, "per_connection_settings": {fb: {"parts_override": [f"{pid} on the page"]}}}
                      for pid in ("p1", "p2")],
            **extra,
        }, responses=['{"text": "Edited text.", "parts": null}'])
        plan = EditPlan(operations=[EditOperation(post_id=pid, op="rewrite", instruction=ask) for pid, ask in ops])
        event = await edit_dispatch_node(ctx, plan)
        assert event.output["updated"] == len(ops)
        briefs = {}
        for call in ctx.run_calls:
            _before, found, asked = str(call["node_input"]).partition("## What the creator asked for this post")
            if found:
                briefs[next(pid for pid in ("p1", "p2") if f"edit{pid}-version" in call["run_id"])] = asked
        return briefs

    @pytest.mark.asyncio
    async def test_two_posts_edited_read_each_its_own(self):
        briefs = await self._versions(self.OPS)
        assert set(briefs) == {"p1", "p2"}
        assert "Make it shorter." in briefs["p1"] and "Link in bio" not in briefs["p1"]
        assert "End it with Link in bio." in briefs["p2"] and "shorter" not in briefs["p2"].splitlines()[1]

    @pytest.mark.asyncio
    async def test_one_edit_keeps_the_users_exact_words(self):
        """The message itself, never the planner's reading of it."""
        briefs = await self._versions(self.OPS[:1])
        assert self.MESSAGE in briefs["p1"] and "Make it shorter." not in briefs["p1"]

    @pytest.mark.asyncio
    async def test_one_edit_of_a_chat_v2_batch_of_two_actions_reads_its_own(self):
        from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
        from app.agents.shared.constants import RUN_SCOPE_KEY

        two = {BATCH_KEY: {"actions": [{"kind": "edit"}, {"kind": "edit"}]}, RUN_SCOPE_KEY: "a1"}
        briefs = await self._versions(self.OPS[:1], **two)
        assert "Make it shorter." in briefs["p1"] and "Link in bio" not in briefs["p1"]
        alone = {BATCH_KEY: {"actions": [{"kind": "edit"}]}, RUN_SCOPE_KEY: "a1"}
        assert self.MESSAGE in (await self._versions(self.OPS[:1], **alone))["p1"]
