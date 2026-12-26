"""What a chat turn reserves before it runs (the review's round 2): an edit's network
versions, a translation's copy, a batch that formats or edits and draws an image; and a free action
done with a page the turn read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import executor
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import copy_versions, edits, schedule_fix_ops
from app.agents.graph.pipeline.edit_versions import VERSIONS_REFUSED_LINE, refresh_edited_versions
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, WriterOutput
from app.services import turn_credits as tc
from app.services.publish_credits import publish_credits_available
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.integration

X1, TH = "x-1", "threads-1"


def _funded(db, credits: float):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    db.commit()
    return user


async def _no_style(account_id, context, query):
    return ""


# --- an edit's network versions ---------------------------------------------------------------- #
def _edited(text="Edited text.") -> dict:
    return {
        "social_connection_id": X1, "social_connection_platform": "x", "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, TH],
        CONTEXTS_KEY: {TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"}},
        "posts": [{"id": "p1", "post": "Old text.", "parts": None, "is_thread": False,
                   "per_connection_settings": {TH: {"target": True, "parts_override": ["Old Threads text."]}}}],
        "_pending_update:p1": {"post_id": "p1", "content": text, "parts": None},
    }


# --- a copy for another network ----------------------------------------------------------------- #
async def test_a_copy_that_fits_keeps_its_text_and_reserves_nothing(db, monkeypatch):
    """A copy moved to Threads goes as written — no writer, no hold, no line."""
    user = _funded(db, 7)
    monkeypatch.setattr(copy_versions, "_accounts", lambda state, ids: [
        (X1, "x", {"platform": "x"}),
        (TH, "threads", {"platform": "threads", "text_limit": 500, "thread_state": "available"})])
    monkeypatch.setattr("app.agents.graph.pipeline.edit_versions._writer_slug", lambda state, post: "sonnet")

    async def write(brief, run_id, target):
        raise AssertionError("no rewrite")

    monkeypatch.setattr("app.agents.graph.pipeline.versions._model_writer", lambda ctx, slug: write)
    state = {"posts": [{"id": "c1", "post": "The X words.", "parts": None}], "_noop": True}
    done = [{"code": "duplicated", "params": {"retargeted": True, "source_account": X1}, "session_post_id": "c1",
             "connection_ids": [TH]}]
    with tc.metered(user.id) as meter:
        await tc.reserve({}, chat=True)
        line = await copy_versions.fit_copies(FakeCtx(state=state), state, done)
        assert list(meter.holds.values()) == [({}, 0)]  # the chat's own hold only
    assert line == "" and state["posts"][0]["post"] == "The X words." and not state.get(NETWORK_VERSIONS_KEY)


# --- a translation's copy ------------------------------------------------------------------------ #
MODEL = "gemini-hydrogen"


async def _translate(db, monkeypatch, credits, count, failed=0):
    user, ran = _funded(db, credits), []

    async def op(ctx, operation, index, **_k):
        ran.append(index)
        if index < failed:
            return {"success": False, "reason": "the AI model failed to respond."}
        return {"success": True, "kind": "created", "post_id": f"copy{index}", "writer": MODEL}

    async def plan(ctx, node_input):
        return EditPlan(operations=[EditOperation(post_id="p1", op="translate", instruction="translate",
                                                  target_language=f"L{i}") for i in range(count)]), None

    monkeypatch.setattr(edits, "_run_edit_op", op)
    monkeypatch.setattr(edits, "resolve_edit_plan", plan)
    state = {"posts": [{"id": "p1", "post": "Text.", "parts": None}], "_turn_message": "translate it",
             "models": {"slug": MODEL}}
    with tc.metered(user.id) as meter:
        event = await edits.edit_dispatch_node(FakeCtx(state=state), None)
        assert not meter.holds
        return ran, event.output, tc.owed_by(user.id), tc.parts_of(tc.turn_acts(state))


# --- a batch ------------------------------------------------------------------------------------- #
FORMAT = {"kind": "edit", "targets": ["1"], "mode": "format"}
IMAGE = {"kind": "image", "prompt": "a cat", "quote": "a cat", "target": "1"}
DRAFT = {"kind": "manage", "op": "save_draft", "targets": ["1"]}


@pytest.fixture()
def batch(db, monkeypatch):
    async def run(credits, actions, state=None, ok=True, image=5):
        user, ran, left = _funded(db, credits), [], []

        async def one(ctx, action, made=None):
            ran.append(action.kind)
            if action.kind == "image":
                left.append(publish_credits_available(db, user))
                done = left[-1] >= image
                yield ActionResult(ok=done, noop=True, text="Drawn." if done else "No credits for the image.")
                return
            yield ActionResult(ok=ok, noop=action.kind != "edit" or not ok, text=f"{action.kind} done.")

        for kind in ("edit", "image", "manage"):
            monkeypatch.setitem(executor.ADAPTERS, kind, one)
        state = {"posts": [{"id": "p1", "post": "Text."}], "_user_id": str(user.id), "_reply_language": "English",
                 BATCH_KEY: {"turn": "i1", "actions": actions, "message": "", "said_beside": False, "held": []},
                 **(state or {})}
        with tc.metered(user.id):
            events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
        said = [p.text for e in events if e.content for p in e.content.parts or [] if p.text]
        return ran, left, state, "\n".join(said)

    return run


LINK = {tc.TURN_CHARGES_KEY: {"link:u": {"part": "links"}}}


@pytest.mark.parametrize("actions,state,ok,free", [
    ([DRAFT], LINK, True, False),
    ([DRAFT], LINK, False, True),  # what was asked failed: free whole
    ([DRAFT], {}, True, True),
    ([DRAFT], {tc.TURN_CHARGES_KEY: {"photo:1": {"part": "photos"}}}, True, True),  # photos bill on their own
    ([FORMAT], LINK, True, False),  # a page read for a format: a turn as any other
])
async def test_a_free_action_done_with_what_the_turn_read_is_billed(batch, actions, state, ok, free):
    _ran, _left, after, _said = await batch(50, actions, state, ok)
    assert after["_noop"] is free
