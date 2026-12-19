"""A one-piece edit of a text already over its limit keeps the rest and stays over.

"replace X with Y, keep the post otherwise unchanged" on a 419-character X draft (over 280 on
purpose) saved 228: an over-limit source was no keep edit, so the writer cut the rest to fit.
The writer and the keep check are faked here.
"""

import json

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import edit_keep
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.reply_language import unmark
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"
SENTENCES = [f"Sentence number {n} of the intentionally long note stays as it is." for n in range(1, 8)]
POST = " ".join(SENTENCES)[:418] + "."  # 419 characters, X's limit is 280
EDITED = POST.replace("number 2 of the intentionally", "number 2 of the deliberately")


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


FREE_X = {"social_connection_platform": "x", "_social_connection_data": {"platform": "x"}}


def _ctx(*texts, post=POST, **state):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "_turn_message": "replace intentionally with deliberately",
             "posts": [{"id": "p1", "post": post, "model": WRITER_SLUG}, {"id": "p2", "post": "Other."}], **state}
    return FakeCtx(state, responses=[json.dumps({"text": t, "parts": None}) for t in texts])


def _verdicts(monkeypatch, *answers):
    calls = []

    async def fake(state, instruction, before, after):
        calls.append(after)
        return answers[len(calls) - 1]

    monkeypatch.setattr(edit_keep, "check_kept", fake)
    return calls


def _op(reach="part", **kw):
    return EditOperation(post_id="p1", op="polish", instruction="Replace 'intentionally' with 'deliberately'",
                         edit_reach=reach, **kw)


def _saved(ctx):
    return ctx.state["_pending_update:p1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [{"char_limit": 280}, FREE_X, {"social_connection_platform": "bluesky"}])
@pytest.mark.parametrize("reach", ["part", "move"])
async def test_the_piece_changes_and_the_post_stays_over(monkeypatch, limit, reach):
    calls = _verdicts(monkeypatch, [])
    ctx = _ctx(EDITED, **limit)

    result = await _run_edit_op(ctx, _op(reach), 0)

    brief = ctx.run_calls[0]["node_input"]
    assert "already over the limit" in brief and "never cut anything to fit" in brief
    assert "drop the least important" not in brief and "must cut at least" not in brief
    assert len(POST) == 419 and len(ctx.run_calls) == 1 and calls == [EDITED]
    assert result["success"] is True and "cut" not in result
    assert _saved(ctx)["content"] == EDITED and "requested_char_limit" not in _saved(ctx)


@pytest.mark.asyncio
async def test_an_add_that_goes_further_over_is_never_refused(monkeypatch):
    _verdicts(monkeypatch, [])
    ctx = _ctx(POST + " You?", char_limit=280)  # a token beside a first try: no refusal here

    result = await _run_edit_op(ctx, _op(), 0)

    assert result["success"] is True and _saved(ctx)["content"] == POST + " You?"


@pytest.mark.asyncio
async def test_lost_text_is_fed_back_once_and_the_kept_retry_staged(monkeypatch):
    calls = _verdicts(monkeypatch, [SENTENCES[4]], [])
    ctx = _ctx(EDITED[:228], EDITED, char_limit=280)  # 228: the qa's own cut, within the limit and far from it

    result = await _run_edit_op(ctx, _op(), 0)

    retry = ctx.run_calls[1]["node_input"]
    assert f"did not ask to change: “{SENTENCES[4]}”" in retry and "over the limit as it is" in retry
    assert "cannot fit within" not in retry and "You MUST remove" not in retry
    assert len(calls) == 2 and result["success"] is True and "cut" not in result
    assert _saved(ctx)["content"] == EDITED


@pytest.mark.asyncio
async def test_text_lost_twice_is_kept_and_named(monkeypatch):
    _verdicts(monkeypatch, [SENTENCES[4]], [SENTENCES[4]])
    ctx = _ctx(EDITED[:300], EDITED[:310], char_limit=280)

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(ctx.run_calls) == 2 and result["success"] is True and result["cut"] == [SENTENCES[4]]
    assert [unmark(n) for n in edit_keep.cut_notes(ctx.state, [result])] == [
        f'This edit also cut or shortened in post 1: “{SENTENCES[4]}” Say "undo" to get it back.']


@pytest.mark.asyncio
async def test_a_removal_that_brings_it_within_the_limit_is_accepted(monkeypatch):
    calls = _verdicts(monkeypatch, [])
    ctx = _ctx(POST[:200], char_limit=280)

    result = await _run_edit_op(ctx, _op(), 0)

    assert len(calls) == 1 and len(ctx.run_calls) == 1 and result["success"] is True
    assert _saved(ctx)["content"] == POST[:200]


@pytest.mark.asyncio
async def test_a_failed_check_takes_the_over_limit_result(monkeypatch):
    _verdicts(monkeypatch, None)
    ctx = _ctx(EDITED, char_limit=280)
    result = await _run_edit_op(ctx, _op(), 0)
    assert result["success"] is True and _saved(ctx)["content"] == EDITED and "cut" not in result


@pytest.mark.asyncio
@pytest.mark.parametrize("reach, kwargs", [("whole", {}), ("part", {"user_char_limit": 280})])
async def test_a_whole_rewrite_and_a_named_length_still_fit_the_limit(monkeypatch, reach, kwargs):
    calls = _verdicts(monkeypatch)
    ctx = _ctx(EDITED, POST[:200], char_limit=280)

    result = await _run_edit_op(ctx, _op(reach), 0, **kwargs)

    assert "must cut at least" in ctx.run_calls[0]["node_input"] and calls == []
    assert len(ctx.run_calls) == 2 and result["success"] is True and _saved(ctx)["content"] == POST[:200]


@pytest.mark.asyncio
async def test_a_stored_limit_the_text_is_over_is_cleared_and_never_cuts(monkeypatch):
    _verdicts(monkeypatch, [])
    ctx = _ctx(EDITED, **FREE_X, posts=[{"id": "p1", "post": POST, "model": WRITER_SLUG,
                                         "requested_char_limit": 200}])

    result = await _run_edit_op(ctx, _op(), 0)

    assert result["success"] is True and _saved(ctx)["content"] == EDITED
    assert _saved(ctx)["requested_char_limit"] is None


@pytest.mark.asyncio
async def test_a_length_setting_the_text_is_over_gives_way_to_its_network(monkeypatch):
    post = POST[:249] + "."  # over the chat's Length, within X's 280
    _verdicts(monkeypatch, [], [])
    ctx = _ctx(post + " Added line.", post=post, char_limit=200, **FREE_X)
    result = await _run_edit_op(ctx, _op(), 0)
    assert "at most 280 characters" in ctx.run_calls[0]["node_input"]
    assert result["success"] is True and _saved(ctx)["content"] == post + " Added line."

    long = post + " A whole added sentence past the network."  # over X: the refusal, as for any fitting text
    ctx = _ctx(long, long, post=post, char_limit=200, **FREE_X)
    _verdicts(monkeypatch, [], [])
    result = await _run_edit_op(ctx, _op(), 0)
    assert result["failure_kind"] == edit_keep.WONT_FIT and "X's 280" in result["reason"]


@pytest.mark.asyncio
async def test_a_networks_own_version_already_over_its_limit_keeps_its_text(monkeypatch):
    from app.agents.graph.pipeline import edits
    from app.agents.graph.pipeline.network_edit import NetworkScope

    scope = NetworkScope(platform="bluesky", account_ids=["b1"], parts=[POST], limit=300)
    staged = []
    monkeypatch.setattr(edits, "network_scope", lambda *a: scope)
    monkeypatch.setattr(edits, "stage_network_version", lambda state, post, scope, parts: staged.append(parts))
    _verdicts(monkeypatch, [])
    ctx = _ctx(EDITED, social_connection_platform="linkedin")

    result = await _run_edit_op(ctx, _op(network="bluesky"), 0)

    assert "limit of 300" in ctx.run_calls[0]["node_input"]
    assert result["success"] is True and staged == [[EDITED]]


@pytest.mark.asyncio
async def test_the_check_reads_a_long_text_whole(monkeypatch):
    seen = {}

    class Client:
        async def complete(self, prompt, **kw):
            seen["prompt"] = prompt
            return {"missing": []}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Client())
    await edit_keep.check_kept({}, "x", "a" * 7000 + " BEFORE-TAIL", "a" * 7000 + " AFTER-TAIL")
    assert "BEFORE-TAIL" in seen["prompt"] and "AFTER-TAIL" in seen["prompt"]
