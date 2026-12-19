"""An edit's shape target (one sentence, two lines) is met or said, never claimed.

"shorten post 2 to one sentence … schedule Friday 9" — the writer returned three
sentences and the reply said "Updated post 2: one-sentence version.". The shape is briefed,
a model checks the result (faked here: no model call in tests), a miss is fed back once, and a
result that still misses is said as what it is.
"""

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import edit_shape, edits
from app.agents.graph.pipeline.edit_shape import shape_change
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _ctx(*texts):
    state = {"mode": {"name": "Auto", "slug": "auto"},
             "posts": [{"id": "p1", "post": "First line. Second line. Third line.", "model": WRITER_SLUG}]}
    return FakeCtx(state, responses=['{"text": "' + t + '", "parts": null}' for t in texts])


def _verdicts(monkeypatch, *answers):
    calls = []

    async def fake(content, parts, shape):
        calls.append((content, shape))
        return answers[len(calls) - 1]

    monkeypatch.setattr(edits, "check_shape", fake)
    return calls


def _op(**extra):
    return EditOperation(post_id="p1", op="rewrite", instruction="Shorten this post to one sentence",
                         change_note="one-sentence version", **extra)


def test_the_planner_field_is_cleaned():
    assert EditOperation(post_id="p1", op="polish", instruction="x", shape_target=" one  sentence. ").shape_target \
        == "one sentence"
    assert EditOperation(post_id="p1", op="polish", instruction="x", shape_target="null").shape_target == ""
    assert EditOperation(post_id="p1", op="polish", instruction="x").shape_target == ""


@pytest.mark.asyncio
async def test_a_met_shape_is_briefed_checked_once_and_keeps_the_note(monkeypatch):
    calls = _verdicts(monkeypatch, {"meets": True, "actual": "one sentence"})
    ctx = _ctx("One line.")
    op = _op(shape_scope="whole", shape_target="one sentence")

    result = await _run_edit_op(ctx, op, 0)

    assert "## Shape: the user's target" in ctx.run_calls[0]["node_input"]
    assert "be one sentence" in ctx.run_calls[0]["node_input"]
    assert len(calls) == 1 and len(ctx.run_calls) == 1
    assert result["success"] is True and result["shape"]["met"] is True
    edit_done(ctx.state, [op], [result])
    assert edit_headline(ctx.state) == "Updated post 1: one-sentence version."


@pytest.mark.asyncio
async def test_a_miss_is_fed_back_once_and_the_retry_kept(monkeypatch):
    calls = _verdicts(monkeypatch, {"meets": False, "actual": "three sentences"},
                      {"meets": True, "actual": "one sentence"})
    ctx = _ctx("A. B. C.", "One line.")

    result = await _run_edit_op(ctx, _op(shape_scope="whole", shape_target="one sentence"), 0)

    assert len(ctx.run_calls) == 2 and len(calls) == 2
    retry = ctx.run_calls[1]["node_input"]
    assert "The result is three sentences, but the user asked for one sentence" in retry
    assert result["shape"]["met"] is True
    assert ctx.state["_pending_update:p1"]["content"] == "One line."


@pytest.mark.asyncio
async def test_a_second_miss_is_kept_and_said_never_claimed(monkeypatch):
    _verdicts(monkeypatch, {"meets": False, "actual": "three sentences"},
              {"meets": False, "actual": "two sentences"})
    ctx = _ctx("A. B. C.", "A. B.")
    op = _op(shape_scope="whole", shape_target="one sentence")

    result = await _run_edit_op(ctx, op, 0)

    assert len(ctx.run_calls) == 2  # one feedback retry, no more
    assert result["success"] is True and result["shape"] == {
        "target": "one sentence", "met": False, "actual": "two sentences"}
    edit_done(ctx.state, [op], [result])
    headline = edit_headline(ctx.state)
    assert headline == "Updated post 1: two sentences, not the one sentence asked for."
    assert "one-sentence version" not in headline


@pytest.mark.asyncio
async def test_a_failed_check_claims_nothing(monkeypatch):
    _verdicts(monkeypatch, None)
    ctx = _ctx("One line.")
    op = _op(shape_scope="whole", shape_target="one sentence")

    result = await _run_edit_op(ctx, op, 0)

    assert len(ctx.run_calls) == 1 and result["shape"]["met"] is None
    edit_done(ctx.state, [op], [result])
    assert edit_headline(ctx.state) == "Updated post 1."


@pytest.mark.parametrize("scope", ["piece", "none", None])
@pytest.mark.asyncio
async def test_a_piece_shape_is_never_forced_on_the_whole_post(monkeypatch, scope):
    # "add 3 short bullet points at the end" -> shape_target "three bullet points" was
    # briefed, checked and retried as the whole post's shape; only the bullets were saved.
    calls = _verdicts(monkeypatch)
    ctx = _ctx("First line. Second line. Third line. - a - b - c")
    extra = {"shape_scope": scope} if scope else {}
    op = EditOperation(post_id="p1", op="polish", instruction="Add 3 short bullet points at the end",
                       change_note="added bullet points", shape_target="three bullet points", **extra)

    result = await _run_edit_op(ctx, op, 0)

    assert op.whole_shape == "" and calls == [] and "shape" not in result
    assert "## Shape" not in ctx.run_calls[0]["node_input"]
    edit_done(ctx.state, [op], [result])
    assert edit_headline(ctx.state) == "Updated post 1: added bullet points."


def test_the_scope_is_cleaned():
    assert EditOperation(post_id="p1", op="polish", instruction="x", shape_scope="all").shape_scope == "none"
    assert EditOperation(post_id="p1", op="polish", instruction="x", shape_scope="whole",
                         shape_target="two lines").whole_shape == "two lines"


def test_a_long_missed_shape_is_said_whole():
    # Minor: the whole line was cut at 60 characters, ending "…, not the three".
    state = {"posts": [{"id": "p1", "post": "x"}]}
    op = _op(shape_scope="whole", shape_target="three short paragraphs plus a hashtag line")
    result = {"success": True, "kind": "updated", "post_id": "p1", "shape": {
        "target": op.shape_target, "met": False, "actual": "two long paragraphs and no hashtag line"}}
    edit_done(state, [op], [result])
    assert edit_headline(state) == ("Updated post 1: two long paragraphs and no hashtag line, "
                                    "not the three short paragraphs plus a hashtag line asked for.")
    very = {"target": "x " * 40, "met": False, "actual": "word " * 30}
    said = shape_change({"shape": very}, "")
    assert said.endswith("asked for") and "word word" in said and len(said) < 130


@pytest.mark.asyncio
async def test_no_shape_no_check(monkeypatch):
    calls = _verdicts(monkeypatch)
    ctx = _ctx("Shorter.")

    result = await _run_edit_op(ctx, _op(), 0)

    assert calls == [] and "shape" not in result
    assert "## Shape" not in ctx.run_calls[0]["node_input"]


def test_shape_change_keeps_measured_lengths_when_unchecked():
    result = {"lengths": [300, 90], "shape": {"target": "one sentence", "met": None, "actual": ""}}
    assert shape_change(result, "x") == "now 90 characters (was 300)"
    assert shape_change({"lengths": [300, 90]}, "now 90 characters (was 300)") == "now 90 characters (was 300)"


@pytest.mark.asyncio
async def test_check_shape_reads_the_model_verdict(monkeypatch):
    seen = {}

    class Client:
        async def complete(self, prompt, **kw):
            seen.update(prompt=prompt, **kw)
            return {"meets": False, "actual": "three sentences."}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Client())
    verdict = await edit_shape.check_shape("A. B. C.", None, "one sentence")
    assert verdict == {"meets": False, "actual": "three sentences"}
    assert "the result is: one sentence" in seen["prompt"] and seen["purpose"] == "edit_shape_check"

    class Broken:
        async def complete(self, prompt, **kw):
            raise TimeoutError

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Broken())
    assert await edit_shape.check_shape("A.", None, "one sentence") is None
