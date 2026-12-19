"""An add, move or copy near the limit never cuts the user's own text in silence.

r3: "add this sentence to the end of post 1" on a 263-character X post swapped the post's
last sentence for the new one, and the reply said "Updated post 1: added final sentence.". The brief
now keeps the user's text; a model (faked here: no model call in tests) lists what of it a near-limit
result lost; a kept result over the limit is sent back once to shorten what it adds, then refuses
the edit with its numbers, and a cut is said. r1: only a part edit (the planner's
``edit_reach``) is a keep edit — a whole-post rewrite in Spanish that fit was sent back and refused —
and an in-limit result is never traded for a refusal.
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import edit_keep
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.schemas import EditOperation
from tests.support.fakes.graph import FakeCtx
from app.agents.graph.reply_language import unmark  # code's quote marks

WRITER_SLUG = "sonnet"
POST = "First line here. Second line here. Third line here."  # 51 characters
LIMIT = 60


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _ctx(*texts, post=POST):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "char_limit": LIMIT,
             "_turn_message": "add 'Fourth.' at the end",
             "posts": [{"id": "p1", "post": post, "model": WRITER_SLUG}, {"id": "p2", "post": "Other."}]}
    return FakeCtx(state, responses=['{"text": "' + t + '", "parts": null}' for t in texts])


def _verdicts(monkeypatch, *answers):
    calls = []

    async def fake(state, instruction, before, after):
        calls.append(after)
        return answers[len(calls) - 1]

    monkeypatch.setattr(edit_keep, "check_kept", fake)
    return calls


def _op(reach="part"):
    return EditOperation(post_id="p1", op="polish", instruction="Add 'Fourth.' at the end",
                         change_note="added final sentence", edit_reach=reach)


@pytest.mark.asyncio
async def test_a_kept_add_is_briefed_to_keep_checked_once_and_staged(monkeypatch):
    calls = _verdicts(monkeypatch, [])
    ctx = _ctx(POST + " Fourth.")

    result = await _run_edit_op(ctx, _op(), 0)

    brief = ctx.run_calls[0]["node_input"]
    assert "never drop, shorten, merge or reword one" in brief
    assert "drop the least important sentence" not in brief
    assert len(calls) == 1 and result["success"] is True and "cut" not in result
    assert ctx.state["_pending_update:p1"]["content"] == POST + " Fourth."


@pytest.mark.asyncio
async def test_a_dropped_sentence_is_fed_back_once_and_the_kept_retry_staged(monkeypatch):
    calls = _verdicts(monkeypatch, ["Second line here."], [])
    ctx = _ctx("First line here. Third line here. Fourth.", "First line. Second line. Third line. Fourth.")

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(ctx.run_calls) == 2 and len(calls) == 2
    retry = ctx.run_calls[1]["node_input"]
    assert "did not ask to change: “Second line here.”" in retry
    assert result["success"] is True and "cut" not in result


@pytest.mark.asyncio
async def test_a_kept_text_over_the_limit_is_shortened_once_then_staged(monkeypatch):
    calls = _verdicts(monkeypatch, [], [])
    ctx = _ctx(POST + " Fourth sentence.", POST + " Fourth.")  # 68, then 59

    result = await _run_edit_op(ctx, _op(), 0)

    retry = ctx.run_calls[1]["node_input"]
    assert "shorten only what you add or change" in retry and "at most 9 characters longer" in retry
    assert len(calls) == 2 and result["success"] is True and "cut" not in result
    assert ctx.state["_pending_update:p1"]["content"] == POST + " Fourth."


@pytest.mark.asyncio
async def test_a_kept_text_over_the_limit_twice_is_refused_with_its_numbers(monkeypatch):
    long = POST + " Fourth sentence."  # 68
    calls = _verdicts(monkeypatch, [], [])
    ctx = _ctx(long, long)

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(ctx.run_calls) == 2 and len(calls) == 2
    assert result["success"] is False and result["failure_kind"] == edit_keep.WONT_FIT
    assert result["reason"].startswith("With that change post 1 would be 68 characters, 8 over the 60-character")
    assert "split it into a thread" in result["reason"]
    assert "_pending_update:p1" not in ctx.state


@pytest.mark.asyncio
async def test_a_move_that_cannot_fit_is_refused_without_a_shorten_retry(monkeypatch):
    calls = _verdicts(monkeypatch, [])
    ctx = _ctx(POST + " Fourth sentence.")

    result = await _run_edit_op(ctx, _op("move"), 0)

    assert len(ctx.run_calls) == 1 and len(calls) == 1 and result["failure_kind"] == edit_keep.WONT_FIT


@pytest.mark.asyncio
async def test_an_over_limit_cut_is_fed_back_and_the_kept_retry_refused(monkeypatch):
    long = POST + " Fourth sentence."
    _verdicts(monkeypatch, ["Second line here."], [], [])
    ctx = _ctx("First line here. Third line here. Fourth sentence, and much more text.", long, long)

    result = await _run_edit_op(ctx, _op(), 0)

    assert "dropped or shortened text the user did not ask to change" in ctx.run_calls[1]["node_input"]
    assert result["failure_kind"] == edit_keep.WONT_FIT and "68 characters" in result["reason"]
    assert "_pending_update:p1" not in ctx.state


@pytest.mark.asyncio
async def test_a_second_drop_is_kept_and_the_cut_named(monkeypatch):
    _verdicts(monkeypatch, ["Second line here."], ["Second line here."])
    ctx = _ctx("First line here. Third line here. Fourth.", "First line here. Third line here. Fourth!")

    result = await _run_edit_op(ctx, _op(), 0)

    assert result["success"] is True and result["cut"] == ["Second line here."]
    notes = edit_keep.cut_notes(ctx.state, [result])
    assert [unmark(n) for n in notes] == ['To fit the limit I cut or shortened in post 1: “Second line here.” Say "undo" to get it back.']


@pytest.mark.asyncio
async def test_an_in_limit_cut_is_kept_over_a_retry_that_went_over(monkeypatch):
    calls = _verdicts(monkeypatch, ["Second line here."])
    ctx = _ctx("First line here. Third line here. Fourth.", POST + " Fourth sentence.")

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(calls) == 1 and result["success"] is True and result["cut"] == ["Second line here."]
    assert ctx.state["_pending_update:p1"]["content"] == "First line here. Third line here. Fourth."


@pytest.mark.asyncio
async def test_a_whole_post_rewrite_is_never_a_keep_edit(monkeypatch):
    calls = _verdicts(monkeypatch)
    ctx = _ctx("Primera línea. Tercera línea, más corta.")

    result = await _run_edit_op(ctx, _op("whole"), 0)

    assert calls == [] and result["success"] is True
    assert "drop the least important sentence" in ctx.run_calls[0]["node_input"]


def test_edit_reach_is_read_from_the_plan_and_defaults_to_whole():
    assert EditOperation(post_id="p", op="polish", instruction="x").edit_reach == "whole"
    assert EditOperation(post_id="p", op="polish", instruction="x", edit_reach="bogus").keeps_rest is False
    assert EditOperation(post_id="p", op="polish", instruction="x", edit_reach="move").keeps_rest is True


@pytest.mark.asyncio
async def test_a_named_length_or_a_short_post_is_not_checked(monkeypatch):
    calls = _verdicts(monkeypatch)
    ctx = _ctx("First line.")
    await _run_edit_op(ctx, _op(), 0, user_char_limit=40)
    assert calls == [] and "drop the least important sentence" in ctx.run_calls[0]["node_input"]

    ctx = _ctx("Hi. Fourth.", post="Hi.")
    result = await _run_edit_op(ctx, _op(), 0)
    assert calls == [] and result["success"] is True


@pytest.mark.asyncio
async def test_a_failed_check_takes_the_result(monkeypatch):
    _verdicts(monkeypatch, None)
    ctx = _ctx("First line here. Third line here. Fourth.")
    result = await _run_edit_op(ctx, _op(), 0)
    assert result["success"] is True and len(ctx.run_calls) == 1 and "cut" not in result


def test_a_refusal_takes_back_every_staged_change_of_the_turn():
    state = {"posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}],
             "_pending_update:p1": {"post_id": "p1", "content": "a, minus a sentence"},
             "_pending_post:p9": {"id": "p9", "post": "copy"}}
    results = [{"success": True, "kind": "updated", "post_id": "p1"},
               {"success": True, "kind": "created", "post_id": "p9"},
               edit_keep.wont_fit_result(state, "p2", 300, 280, "x")]

    refusal = edit_keep.wont_fit_refusal(state, results)

    assert state["_pending_update:p1"] is None and state["_pending_post:p9"] is None
    assert refusal == ("With that change post 2 would be 300 characters, 20 over X's 280-character limit, "
                       "so I kept your text as it is. You can split it into a thread, post it from an X "
                       "Premium account, or tell me what to shorten. Nothing was changed.")
    assert edit_keep.wont_fit_refusal(state, results[:2]) is None


def test_an_every_post_add_stands_where_it_fit_and_a_move_is_all_or_nothing():
    def setup():
        state = {"posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}],
                 "_pending_update:p2": {"post_id": "p2", "content": "b?"}}
        return state, [edit_keep.wont_fit_result(state, "p1", 338, 300, "bluesky"),
                       {"success": True, "kind": "updated", "post_id": "p2"}]

    state, results = setup()
    refusal, notes = edit_keep.wont_fit_split(state, results, linked=False)
    assert refusal is None and state["_pending_update:p2"] is not None
    assert notes == ["I left 1 post as it was:\nPost 1 would be 338 characters, 38 over Bluesky's "
                     "300-character limit.\nYou can split it into a thread or tell me what to shorten."]
    assert edit_keep.is_unfit(results[0]) and not edit_keep.is_unfit(results[1])

    state, results = setup()
    refusal, notes = edit_keep.wont_fit_split(state, results, linked=True)
    assert refusal.endswith("Nothing was changed.") and notes == [] and state["_pending_update:p2"] is None

    state, results = setup()
    refusal, _notes = edit_keep.wont_fit_split(state, results[:1], linked=False)
    assert refusal.endswith("Nothing was changed.")


def test_several_unfit_posts_get_one_line_each_and_the_options_once():
    state = {"posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b"}, {"id": "p3", "post": "c"}],
             "_pending_update:p3": {"post_id": "p3", "content": "c?"}}
    results = [edit_keep.wont_fit_result(state, "p1", 338, 300, "bluesky"),
               edit_keep.wont_fit_result(state, "p2", 310, 300, "bluesky"),
               {"success": True, "kind": "updated", "post_id": "p3"}]

    _refusal, notes = edit_keep.wont_fit_split(state, results, linked=False)
    assert notes == ["I left 2 posts as they were:\nPost 1 would be 338 characters, 38 over Bluesky's 300-character "
                     "limit.\nPost 2 would be 310 characters, 10 over Bluesky's 300-character limit.\nYou can "
                     "split it into a thread or tell me what to shorten."]
    refusal = edit_keep.wont_fit_refusal(state, results[:2])
    assert refusal.count("You can split") == 1 and refusal.endswith("Nothing was changed.")


@pytest.mark.parametrize("failed", [
    {"success": False, "reason": "could not fit post within character limit."},  # a check None, a loss every try
    {"success": False, "reason": "the AI model failed to respond."},
])
def test_a_move_half_that_fails_any_way_takes_back_the_other(failed):
    state = {"posts": [{"id": "p1", "post": "a"}, {"id": "p2", "post": "b. c."}],
             "_pending_update:p2": {"post_id": "p2", "content": "b."}}
    results = [failed, {"success": True, "kind": "updated", "post_id": "p2"}]

    refusal, notes = edit_keep.wont_fit_split(state, results, linked=True, post_ids=["p1", "p2"])

    assert state["_pending_update:p2"] is None and notes == []
    assert refusal.startswith("I could not change post 1 (") and refusal.endswith("Nothing was changed.")
    state["_pending_update:p2"] = {"post_id": "p2", "content": "b."}
    assert edit_keep.wont_fit_split(state, results, linked=False) == (None, [])  # unlinked: stands
    assert state["_pending_update:p2"] is not None


@pytest.mark.asyncio
async def test_a_retry_that_fits_only_by_a_token_is_refused_with_the_first_count(monkeypatch):
    _verdicts(monkeypatch, [], [])
    ctx = _ctx(POST + " What is one thing you try?", POST + " You?")  # 78 (27 added), then 56 (5 added)

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(ctx.run_calls) == 2 and result["failure_kind"] == edit_keep.WONT_FIT
    assert result["reason"].startswith("With that change post 1 would be 78 characters, 18 over")
    assert "_pending_update:p1" not in ctx.state


@pytest.mark.asyncio
async def test_check_kept_reads_the_model_list_and_prefers_real_quotes(monkeypatch):
    seen = {}

    class Client:
        async def complete(self, prompt, **kw):
            seen.update(prompt=prompt, **kw)
            return {"missing": ["“Second  line here.”", "a paraphrase"]}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Client())
    got = await edit_keep.check_kept({"_turn_message": "add it"}, "Add it", POST, "First line here.")
    assert got == ["Second line here."]
    assert seen["purpose"] == "edit_keep_check" and "<user_message>" in seen["prompt"]

    class Broken:
        async def complete(self, prompt, **kw):
            raise TimeoutError

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Broken())
    assert await edit_keep.check_kept({}, "x", POST, "y") is None
