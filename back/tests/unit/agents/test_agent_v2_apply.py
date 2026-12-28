"""Agent v2, S3: the ``apply_actions`` batch, its checks and the executor.

The Runner tests run the real v2 root through ADK with a scripted model in place of the chat model (no
model call) and the create adapter stubbed; the create path's own test runs today's create nodes on
a FakeCtx with a scripted writer.
"""

from __future__ import annotations

import json
from typing import AsyncGenerator

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph.agent_v2 import adapters, executor
from app.agents.graph.agent_v2 import nodes as v2_nodes
from app.agents.graph.agent_v2 import workflow as v2_workflow
from app.agents.graph.agent_v2.actions import Batch, CreateAction
from app.agents.graph.agent_v2.adapters import ActionResult, post_plan
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, ERROR_ROUNDS_KEY
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.shared.turn_quotes import AGENT_READ
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit


def _create(**fields) -> CreateAction:
    return CreateAction.model_validate({"kind": "create", "brief": "a post about coffee", **fields})


# --- the plan the writer gets ---------------------------------------------------------------- #
def test_a_create_maps_onto_todays_post_plan():
    plan = post_plan({}, _create(
        count=3, source="link", url="https://youtu.be/x", network="Threads", char_limit=200, language="English",
        thread_parts=0, angles=["a", "b", "c"], photos=[1],
        image={"prompts": ["a cup on a desk"], "aspect": "4:5"},
        place={"where": "at", "publish": True, "at": ["2026-11-29T09:00"]},
    ))
    assert plan["sub_mode"] == "FROM_LINK" and plan["brief"] == "a post about coffee"
    assert (plan["count"], plan["count_quote"], plan["count_explicit"]) == (3, AGENT_READ, True)
    # The network named is what the main text is written for; the accounts stay the chat's one set.
    assert plan["destination_platform"] == "threads" and not plan.get("also_destinations")
    assert (plan["user_char_limit"], plan["length_counts"]) == (200, "post_characters")
    assert (plan["output_language"], plan["output_language_quote"]) == ("English", AGENT_READ)
    assert plan["is_thread"] is True and plan["thread_parts"] is None   # 0: the writer picks
    assert plan["media_request"] == "generate" and plan["image_prompt"] == "a cup on a desk"
    assert plan["image_aspect"] == "4:5" and plan["image_quote"] == AGENT_READ
    assert (plan["placement_where"], plan["placement_schedule"], plan["placement_at"]) == (
        "at", True, "2026-11-29T09:00")
    assert plan["angles"] == ["a", "b", "c"] and plan["photos"] == [1]
    one = post_plan({}, _create())
    assert (one["count"], one["count_quote"], one["media_request"], one["placement_where"]) == (1, "", "none", None)


def test_own_text_goes_in_as_the_source():
    plan = post_plan({}, _create(source="my_text", my_text="I shipped it today", keep_wording=True,
                                 keep_wording_quote="keep my words"))
    assert (plan["sub_mode"], plan["source_text"], plan["keep_wording"]) == ("FROM_TEXT", "I shipped it today", True)


def test_replaces_are_the_routers_regenerate_ids_and_drop_another_selection():
    from app.agents.graph.pipeline.regeneration import COMBINE_KEY, REGENERATE_IDS_KEY
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, HANDOFF_POST_COUNT_KEY

    state = {"posts": [{"id": "p1"}, {"id": "p2"}], "selected_post_id": "p1"}
    adapters.prepare_create(state, _create(replaces=["2"], count=1))
    assert state[REGENERATE_IDS_KEY] == ["p2"] and state["selected_post_id"] is None
    assert state[HANDOFF_BRIEF_KEY] == "a post about coffee" and state[HANDOFF_POST_COUNT_KEY] == 1
    state = {"posts": [{"id": "p1"}, {"id": "p2"}]}
    adapters.prepare_create(state, _create(replaces=["1", "id:p2"], combine=True))
    assert state[REGENERATE_IDS_KEY] == ["p1", "p2"] and state[COMBINE_KEY] is True


# --- provenance (AV2-001) -------------------------------------------------------------------- #
def _check(message: str, *actions: CreateAction, **state):
    return check_batch({"_turn_message": message, "posts": [], **state}, list(actions), [])


def test_what_was_asked_is_the_agents_read_of_the_chat():
    """Chat: the user answered the agent's own question with a saved place, and the video
    they had asked for was refused — its words were not in that message. No action proves its words."""
    answer = "@bright-kitchen A bright kitchen with a white table by the window."
    video = Batch.model_validate({"actions": [{"kind": "video", "prompt": "She talks about Postory.", "seconds": 10}]})
    state = {"_turn_message": answer, "posts": [], "_turn_video_defaults": {"model": "bytedance/seedance-2.6"}}
    assert check_batch(state, video.actions, []) == []
    assert _check("так", _create(count=3, angles=["a", "b", "c"], language="English", char_limit=200,
                                 first_comment=True, keep_wording=True, single_post=True, per_network=True)) == []
    assert [e["code"] for e in _check("так", _create(count=11))] == ["bad_count"]


def test_what_an_action_names_is_real():
    message = "write a post for Threads under 200 characters"
    assert _check(message, _create(network="threads", char_limit=200)) == []
    assert [e["code"] for e in _check(message, _create(network="threads", char_limit=900))] == ["over_network_limit"]
    assert [e["code"] for e in _check(message, _create(network="nowhere"))] == ["unknown_network"]
    assert [e["code"] for e in _check(message, _create(source="my_text", my_text="words never sent"))] == [
        "text_not_found"]
    assert [e["code"] for e in _check(message, _create(replaces=["4"]))] == ["unknown_ref"]
    assert [e["code"] for e in _check(message, _create(photos=[2]))] == ["no_such_photo"]


def test_a_text_per_network_reaches_the_plan():
    """One text on every network unless the user asks for one per network."""
    assert post_plan({}, _create(per_network=True))["per_network"] is True
    assert post_plan({}, _create())["per_network"] is False


def test_refs_name_board_posts_earlier_creates_and_calendar_posts_only():
    state = {"_turn_message": "publish it", "posts": [{"id": "p1"}]}
    batch = Batch.model_validate({"actions": [
        {"kind": "publish", "target": "2"},
        {"kind": "create", "brief": "x"},
        {"kind": "manage", "op": "save_draft", "targets": ["$2"]},
        {"kind": "manage", "op": "save_draft", "targets": ["$3"]},
        {"kind": "edit", "targets": ["cal:0c5b2a4e-1f0d-4a3b-9d2e-111111111111"], "instruction": "shorter"},
        {"kind": "edit", "targets": ["cal:nope"], "instruction": "shorter"},
    ]})
    codes = [(e["action"], e["code"]) for e in check_batch(state, batch.actions, [])]
    assert codes == [(1, "unknown_ref"), (4, "bad_ref"), (6, "unknown_ref")]


async def test_the_tool_refuses_twice_then_tells_the_agent_to_ask():
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.apply_tool import apply_actions

    state = {"_turn_message": "напиши три пости", "posts": []}
    tc = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
    bad = [{"kind": "create", "brief": "x", "photos": [4]}]
    first = await apply_actions(tc, actions=bad, message="ok", reply_language="Ukrainian")
    assert first["status"] == "error" and "message" not in first
    second = await apply_actions(tc, actions=bad, message="ok", reply_language="Ukrainian")
    assert second["status"] == "error" and "ask" in second["message"]
    third = await apply_actions(tc, actions=[{"kind": "create", "brief": "x"}], message="ok",
                                reply_language="Ukrainian")
    assert third["status"] == "error" and BATCH_KEY not in state and state[ERROR_ROUNDS_KEY]["n"] == 2


async def test_a_create_sent_with_no_kind_runs_and_another_action_is_asked_for_its_kind():
    """A create sent with no ``kind`` was refused with a hint that named no field."""
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.apply_tool import apply_actions

    def call(actions):
        state = {"_turn_message": "write a post about coffee", "posts": []}
        tc = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
        return state, apply_actions(tc, actions=actions, message="Writing.", reply_language="English")

    state, run = call([{"brief": "coffee", "count": 2, "source": "topic", "angles": ["a", "b"]}])
    assert (await run)["status"] == "ok" and state[BATCH_KEY]["actions"][0]["kind"] == "create"
    state, run = call([{"targets": ["1"]}])
    refused = await run
    assert refused["errors"][0]["hint"].startswith("Give this action its `kind`") and BATCH_KEY not in state


def test_more_photos_than_a_picture_takes_are_the_agents_to_pick():
    """The draw kept the first three of five, and the one the user named was the fourth."""
    state = {"posts": [], "chat_photos": [{"n": n, "id": f"p{n}", "url": "u", "r2_key": "k"} for n in range(1, 6)]}

    def codes(**fields):
        batch = Batch.model_validate({"actions": [{"kind": "image", "prompt": "a studio", **fields}]})
        return [(e["field"], e["code"]) for e in check_batch(state, batch.actions, [])]

    assert codes(from_photos=[1, 2, 3, 4]) == [("prompt", "too_many_images")]
    assert codes(from_photos=[1, 2], example_photos=[3, 4]) == [("prompt", "too_many_images")]
    assert codes(from_photos=[1, 2, 3]) == []


async def test_an_accepted_batch_sets_the_turns_languages_and_is_kept_once():
    from types import SimpleNamespace

    from app.agents.graph.agent_v2.apply_tool import apply_actions
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY

    state = {"_turn_message": "напиши пост про каву", "posts": []}
    tc = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
    ok = await apply_actions(tc, actions=[{"kind": "create", "brief": "coffee"}], message="Пишу пост.",
                             reply_language="Ukrainian")
    assert ok["status"] == "ok"
    assert state[BATCH_KEY]["actions"][0]["kind"] == "create" and state[BATCH_KEY]["message"] == "Пишу пост."
    assert state[TURN_LANGUAGE_KEY] == "Ukrainian" and state[REPLY_LANGUAGE_KEY] == "Ukrainian"
    again = await apply_actions(tc, actions=[{"kind": "create", "brief": "tea"}], message="", reply_language="")
    assert again["status"] == "error" and state[BATCH_KEY]["actions"][0]["brief"] == "coffee"


def test_an_answer_beside_the_work_keeps_its_lines_and_its_last_word():
    from app.agents.graph.agent_v2.actions import MAX_MESSAGE_CHARS
    from app.agents.graph.agent_v2.apply_tool import said_lines

    answer = "The hook:\n\n\n\n- a  question\n- " + "word " * (MAX_MESSAGE_CHARS // 5) + "end"
    said = said_lines(answer)
    assert said.startswith("The hook:\n\n- a question\n- word") and said.endswith("word end")


def test_russian_needs_a_russian_only_word():
    from app.agents.graph.agent_v2.apply_tool import _set_languages
    from app.agents.graph.reply_language import TURN_LANGUAGE_KEY

    state = {"_turn_message": "напиши пост про каву"}
    _set_languages(state, "Russian", "")
    assert state[TURN_LANGUAGE_KEY] != "Russian"


# --- the executor ---------------------------------------------------------------------------- #
def _batch_state(actions: list[dict], **extra) -> dict:
    return {"posts": [], BATCH_KEY: {"turn": "i1", "actions": actions, "message": "On it.", "said_beside": False},
            "_noop": False, **extra}


def _fake_adapter(results: list[ActionResult], ran: list):
    async def adapter(ctx, action, made=None):
        ran.append(action.brief)
        from app.agents.graph.progress import progress_event

        yield progress_event("web_search")
        result = results[len(ran) - 1]
        for pid in result.post_ids:
            ctx.state[f"_pending_post:{pid}"] = {"id": pid, "post": action.brief, "created_at": pid}
        yield result
    return adapter


def _texts(events) -> list[str]:
    return [p.text for e in events if e.content is not None and not e.isolation_scope for p in e.content.parts or []
            if p.text]


async def test_each_action_runs_scoped_and_the_board_takes_its_posts_before_the_next(monkeypatch):
    from app.agents.shared.constants import NO_REPLAN_KEY, RUN_SCOPE_KEY

    scopes, boards = [], []

    async def adapter(ctx, action, made=None):
        scopes.append((ctx.state[RUN_SCOPE_KEY], ctx.state[NO_REPLAN_KEY]))
        boards.append([p["id"] for p in ctx.state["posts"]])
        pid = f"n{len(scopes)}"
        ctx.state[f"_pending_post:{pid}"] = {"id": pid, "post": action.brief, "created_at": pid}
        yield ActionResult(ok=True, noop=False, text=f"Wrote {pid}.", post_ids=[pid])

    monkeypatch.setitem(executor.ADAPTERS, "create", adapter)
    ctx = FakeCtx(_batch_state([{"kind": "create", "brief": "one"}, {"kind": "create", "brief": "two"}]),
                  invocation_id="i1")
    events = [e async for e in executor.executor_node(ctx, None)]
    assert scopes == [("a1", True), ("a2", True)]
    assert boards == [[], ["n1"]]                                  # the barrier ran between them
    assert [p["id"] for p in ctx.state["posts"]] == ["n1", "n2"]
    assert ctx.state["_pending_post:n1"] is None and ctx.state["_pending_post:n2"] is None
    assert ctx.state[RUN_SCOPE_KEY] is None and ctx.state[NO_REPLAN_KEY] is None
    assert _texts(events) == ["On it.", "Wrote n1.\n\nWrote n2."]
    assert ctx.state["_noop"] is False
    from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY

    assert ctx.state[PENDING_CREATED_KEY]["post_ids"] == ["n1", "n2"]


async def test_the_barrier_moves_the_selection_and_merges_staged_edits():
    state = {"posts": [{"id": "p1", "post": "old"}], "archived_posts": [], "_selection_replace_pending": True,
             "_pending_post:n1": {"id": "n1", "post": "new", "created_at": "2"},
             "_pending_update:p1": {"post_id": "p1", "content": "edited"}}
    executor.barrier(state)
    assert [p["id"] for p in state["posts"]] == ["p1", "n1"] and state["selected_post_id"] == "n1"
    assert state["posts"][0]["post"] == "edited" and state["archived_posts"][0]["post"] == "old"
    assert state["_pending_post:n1"] is None and state["_pending_update:p1"] is None


async def test_a_resumed_run_skips_the_actions_already_done(monkeypatch):
    ran: list = []
    monkeypatch.setitem(executor.ADAPTERS, "create", _fake_adapter([ActionResult(True, False, "Two.", ["n2"])], ran))
    state = _batch_state([{"kind": "create", "brief": "one"}, {"kind": "create", "brief": "two"}],
                         **{executor.LEDGER_KEY: {"turn": "i1", "done": {"1": {
                             "ok": True, "noop": False, "text": "One.", "post_ids": ["n1"], "code": ""}}}})
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == ["two"]
    assert _texts(events) == ["One.\n\nTwo."]          # no second "On it."


async def test_no_batch_keeps_the_turns_billing_and_says_nothing():
    for noop in (False, True):
        state = {"posts": [], "_noop": noop}
        events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
        assert _texts(events) == [] and state["_noop"] is noop
    stale = {"posts": [], "_noop": False, BATCH_KEY: {"turn": "old", "actions": [{"kind": "create", "brief": "x"}]}}
    assert _texts([e async for e in executor.executor_node(FakeCtx(stale, invocation_id="i1"), None)]) == []


@pytest.mark.parametrize("noops, expected", [([True, True], True), ([True, False], False)])
async def test_the_turn_is_free_only_when_every_action_did_nothing(monkeypatch, noops, expected):
    results = [ActionResult(ok=not n, noop=n, text=f"r{i}") for i, n in enumerate(noops)]
    monkeypatch.setitem(executor.ADAPTERS, "create", _fake_adapter(results, []))
    state = _batch_state([{"kind": "create", "brief": "a"}, {"kind": "create", "brief": "b"}])
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert state["_noop"] is expected


async def test_a_failed_action_skips_only_what_names_it(monkeypatch):
    ran: list = []

    async def adapter(ctx, action, made=None):
        ran.append(action.brief)
        if action.brief == "boom":
            raise RuntimeError("writer down")
        yield ActionResult(ok=True, noop=False, text=f"did {action.brief}")

    async def english(state, text, **kw):
        return text

    monkeypatch.setitem(executor.ADAPTERS, "create", adapter)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", english)
    state = _batch_state([{"kind": "create", "brief": "boom"}, {"kind": "create", "brief": "again", "replaces": ["$1"]},
                          {"kind": "create", "brief": "free"}])
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == ["boom", "free"]
    assert _texts(events)[-1] == "\n\n".join([executor.FAILED_LINE, executor.SKIPPED_LINE, "did free"])
    done = state[executor.LEDGER_KEY]["done"]
    assert [done[k]["code"] for k in ("1", "2", "3")] == ["failed", "dependency_failed", ""]


async def test_archive_offers_of_several_actions_are_one(monkeypatch):
    from app.agents.graph.pipeline.archive_offer import make_offer
    from app.agents.shared.constants import ARCHIVE_OFFER_KEY

    async def adapter(ctx, action, made=None):
        make_offer(ctx.state, [{"session_post_id": action.brief}], "create")
        yield ActionResult(ok=True, noop=False, text="ok")

    monkeypatch.setitem(executor.ADAPTERS, "create", adapter)
    state = _batch_state([{"kind": "create", "brief": "p1"}, {"kind": "create", "brief": "p2"}])
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert [p["session_post_id"] for p in state[ARCHIVE_OFFER_KEY]["posts"]] == ["p1", "p2"]


@pytest.mark.parametrize("batch, said", [
    ([{"kind": "manage", "op": "delete_forever", "targets": ["2"]}], 1),
    ([{"kind": "manage", "op": "delete_forever", "targets": ["1"]},
      {"kind": "manage", "op": "delete_forever", "targets": ["2"]}], 1),
    ([{"kind": "create", "brief": "tea"}, {"kind": "manage", "op": "delete_forever", "targets": ["2"]}], 2),
])
async def test_a_delete_forever_reply_is_the_forever_line_once(monkeypatch, batch, said):
    """"…" showed two messages saying the same (the agent's own message, then the
    forever line). A batch of delete_forever alone is one message, the forever line with its Archive link; beside
    another action the agent's message and that action's line stay, the forever line said once."""
    from app.agents.graph import manage_finalize
    from app.agents.shared.constants import NO_REWRITE_KEY

    async def fill(state, text, verbatim=None, model_written=False):  # no translation call: slots filled as is
        for slot, value in (verbatim or {}).items():
            text = text.replace(slot, value)
        return text

    monkeypatch.setattr(manage_finalize, "localize_reply", fill)
    monkeypatch.setitem(executor.ADAPTERS, "create", _fake_adapter([ActionResult(True, False, "Wrote tea.", ["n1"])],
                                                                   []))
    posts = [{"id": "p1", "post": "one"}, {"id": "p2", "post": "two"}]
    state = _batch_state(batch, posts=list(posts), _reply_language="English", **{NO_REWRITE_KEY: True})
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    texts = _texts(events)
    assert len(texts) == said
    forever = [t for t in texts if "Only you can delete posts permanently" in t]
    assert len(forever) == 1 and forever[0].count("Only you can delete posts permanently") == 1
    assert "](/" in forever[0]
    if said == 2:
        assert texts[0] == "On it." and texts[1].startswith("Wrote tea.")
    else:
        assert "On it." not in texts and state["_noop"] is True
    assert [p["id"] for p in state["posts"]][:2] == ["p1", "p2"]


async def test_a_create_then_edit_turn_says_a_posts_wont_go_out_line_once(monkeypatch):
    """Each finalizer adds the "can't go out yet" line; a create then an edit of the same post said it
    twice. One action still says it; a v1 turn (no batch) says each finalizer's line as before."""
    from app.agents.graph.pipeline import blocker_line

    th = "33333333-3333-3333-3333-333333333333"
    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: [[{
        "account_id": th, "code": "reconnect_required", "kind": "reconnect"}] for _ in posts])

    async def create(ctx, action, made=None):
        ctx.state["_pending_post:n1"] = {"id": "n1", "post": "tea", "created_at": "1"}
        line = await blocker_line.create_line(ctx.state)
        yield ActionResult(ok=True, noop=False, text="\n\n".join(t for t in ("Wrote it.", line) if t),
                           post_ids=["n1"])

    async def edit(ctx, action, made=None):
        ctx.state["_pending_update:n1"] = {"post_id": "n1", "content": "short tea"}
        line = await blocker_line.edit_line(ctx.state)
        yield ActionResult(ok=True, noop=False, text="\n\n".join(t for t in ("Shortened it.", line) if t))

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    monkeypatch.setitem(executor.ADAPTERS, "edit", edit)
    accounts = [{"id": th, "platform": "threads", "username": "me_th"}]
    extra = {"_user_id": "u1", "_connected_accounts": accounts, "_timezone": "UTC"}
    state = _batch_state([{"kind": "create", "brief": "tea"},
                          {"kind": "edit", "targets": ["$1"], "mode": "polish", "instruction": "shorter"}], **extra)
    reply = _texts([e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)])[-1]
    assert reply.count("can't go out yet") == 1 and reply.startswith("Wrote it.") and "Shortened it." in reply
    assert state[blocker_line.RECORD_KEY] is None  # turn-scoped: the next turn says it again

    one = _batch_state([{"kind": "create", "brief": "tea"}], **extra)
    reply = _texts([e async for e in executor.executor_node(FakeCtx(one, invocation_id="i1"), None)])[-1]
    assert reply.count("can't go out yet") == 1

    v1 = {"posts": [{"id": "n1"}], **extra}
    assert await blocker_line.blockers_for(v1, v1["posts"]) == await blocker_line.blockers_for(v1, v1["posts"]) != ""


# --- the create path, today's nodes ---------------------------------------------------------- #
WRITER_SLUG = "sonnet"


@pytest.fixture
def pinned_writer(db, monkeypatch):
    from app.agents import model_config
    from tests.support.fakes.graph import stub_batch_guard_embeddings

    stub_batch_guard_embeddings(monkeypatch)
    model_config.reset_model_configs()
    model_config._load_configs_from_db()
    assert WRITER_SLUG in model_config._model_configs
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


async def test_a_create_action_runs_todays_nodes_with_scoped_writer_runs(pinned_writer, monkeypatch):
    async def no_line(state):
        return ""

    monkeypatch.setattr("app.agents.graph.pipeline.blocker_line.create_line", no_line)
    state = _batch_state(
        [{"kind": "create", "brief": "a post about coffee"},
         {"kind": "create", "brief": "two posts about tea", "count": 2, "count_quote": "two posts about tea"}],
        mode={"name": "Auto", "slug": "auto"}, post_type={"name": "Post", "slug": "post"},
        models={"slug": WRITER_SLUG}, _turn_message="write a post about coffee and two posts about tea",
    )
    replies = iter(json.dumps({"text": t, "parts": None}) for t in (
        "Coffee first, then everything else.", "Green tea before noon keeps me sharp.",
        "Oolong is the tea nobody explains well."))
    ctx = FakeCtx(state, invocation_id="i1", run_node=lambda *a, **kw: next(replies))
    events = [e async for e in executor.executor_node(ctx, None)]
    run_ids = [c["run_id"] for c in ctx.run_calls]
    assert run_ids[0].startswith("a1-") and all(r.startswith("a2-") for r in run_ids[1:]) and len(run_ids) == 3
    assert len(state["posts"]) == 3 and not [k for k in state if k.startswith("_pending_post:") and state[k]]
    done = state[executor.LEDGER_KEY]["done"]
    assert [len(done[k]["post_ids"]) for k in ("1", "2")] == [1, 2] and state["_noop"] is False
    assert _texts(events)[0] == "On it." and len(_texts(events)) == 2


# --- through the Runner: the follow-up call skipped, a mixed round refused ------------------- #
class _Calls(BaseLlm):
    """Each reply a list of parts (text or ``(name, args)`` calls); records every request."""

    model: str = "scripted"
    replies: list = []
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False) -> AsyncGenerator[LlmResponse, None]:
        self.seen.append(llm_request)
        reply = self.replies[min(len(self.seen) - 1, len(self.replies) - 1)]
        parts = [types.Part(text=p) if isinstance(p, str) else
                 types.Part(function_call=types.FunctionCall(name=p[0], args=p[1], id=f"c{len(self.seen)}-{i}"))
                 for i, p in enumerate(reply)]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


@pytest.fixture
def v2_root(monkeypatch):
    from app.agents.adk_compat import apply_adk_compat_shims

    apply_adk_compat_shims()
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": [], "drafts": {}})
    model = _Calls(replies=[], seen=[])
    monkeypatch.setattr(v2_workflow, "chat_model", lambda *_a: model)
    monkeypatch.setattr(v2_workflow, "with_last_message_cache", lambda m: m)
    monkeypatch.setattr(v2_workflow, "chat_agent_instruction", lambda ctx: "BLOCK")
    monkeypatch.setattr(v2_nodes, "start_account_language", lambda ctx: None)
    monkeypatch.setattr("app.agents.graph.routing.refresh_connected_accounts", lambda state: None)

    ran: list = []
    monkeypatch.setitem(executor.ADAPTERS, "create", _fake_adapter(
        [ActionResult(True, False, "Here is your post.", ["n1"])] * 3, ran))
    from app.agents.graph.workflow import build_root_workflow

    return model, build_root_workflow(agent_v2=True), ran


async def _turn(root, message: str):
    service = InMemorySessionService()
    await service.create_session(app_name="v2", user_id="u1", session_id="s1",
                                 state={"studio_source": "agent", "posts": [], "_session_id": "s1"})
    runner = Runner(agent=root, app_name="v2", session_service=service)
    events = [e async for e in runner.run_async(
        user_id="u1", session_id="s1", new_message=types.Content(role="user", parts=[types.Part(text=message)]))]
    return events, await service.get_session(app_name="v2", user_id="u1", session_id="s1")


def _shown(events) -> list[str]:
    from app.agents.graph.progress import parse_progress_marker

    return [p.text for e in events if e.content is not None and e.author != "user" and not e.isolation_scope
            for p in e.content.parts or [] if p.text and not parse_progress_marker(p.text)]


CREATE = ("apply_actions", {"actions": [{"kind": "create", "brief": "a post about coffee"}],
                            "message": "Writing a post about coffee.", "reply_language": "English"})


async def test_an_accepted_batch_ends_the_agents_turn_with_no_follow_up_call(v2_root):
    model, root, ran = v2_root
    model.replies = [[CREATE], ["this follow-up must never be asked"]]
    events, session = await _turn(root, "write a post about coffee for X")
    assert len(model.seen) == 1 and ran == ["a post about coffee"]
    assert _shown(events) == ["Writing a post about coffee.", "Here is your post."]
    assert [p["id"] for p in session.state["posts"]] == ["n1"]


async def test_text_beside_the_call_is_shown_once(v2_root):
    model, root, ran = v2_root
    model.replies = [["On it: one coffee post.", CREATE]]
    events, _session = await _turn(root, "write a post about coffee for X")
    assert len(model.seen) == 1
    assert _shown(events) == ["On it: one coffee post.", "Here is your post."]


async def test_a_read_in_the_same_round_is_kept_and_the_batch_called_again_alone(v2_root):
    model, root, ran = v2_root
    model.replies = [[("get_postory_help", {}), CREATE], [CREATE]]
    events, _session = await _turn(root, "write a post about coffee for X")
    assert len(model.seen) == 2 and ran == ["a post about coffee"]
    second = model.seen[1].contents
    responses = {p.function_response.name: p.function_response.response for c in second for p in c.parts or []
                 if p.function_response}
    assert responses["get_postory_help"]["success"] is True                    # the read's result kept
    assert responses["apply_actions"]["errors"][0]["code"] == "call_alone"
    assert _shown(events)[-1] == "Here is your post."


async def test_a_refused_batch_goes_back_to_the_agent(v2_root):
    model, root, ran = v2_root
    bad = ("apply_actions", {"actions": [{"kind": "create", "brief": "x", "count": 3, "count_quote": "3 posts"}],
                             "message": "Writing.", "reply_language": "English"})
    model.replies = [[bad], ["How many posts would you like?"]]
    events, session = await _turn(root, "write some posts about coffee")
    assert ran == [] and len(model.seen) == 2
    assert _shown(events) == ["How many posts would you like?"]
    assert session.state.get("_noop") is False


def test_a_writer_of_one_action_of_several_is_told_the_rest_run_on_their_own():
    from types import SimpleNamespace

    message = types.Content(role="user", parts=[types.Part(text="a tea post for Threads and a coffee post for Bluesky")])
    ctx = FakeCtx({"x": 1})
    ctx.user_content = message
    assert executor.action_context(ctx, 1) is ctx                      # one action: the message as today
    one = executor.action_context(ctx, 2)
    assert [p.text for p in one.user_content.parts] == [message.parts[0].text, executor.ONE_OF_MANY]
    assert one.state is ctx.state and one.run_node == ctx.run_node      # the rest is the executor's own
    assert executor.action_context(SimpleNamespace(user_content=None), 3).user_content is None



# --- earlier tool rounds as text (history.py) ------------------------------------------------ #
def _content(role, *parts):
    return types.Content(role=role, parts=list(parts))


def test_no_thinking_or_signature_of_an_earlier_turn_reaches_the_next_model():
    """The user may switch the model mid-chat: another provider refuses a thinking block or a signature it did
    not make. The accepted batch that stays native loses its own too; this turn's rounds keep theirs."""
    from google.adk.models.llm_request import LlmRequest

    from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds

    def round_(text, signature):
        call = types.Part(function_call=types.FunctionCall(name="apply_actions", args={}, id=text),
                          thought_signature=signature)
        return [_content("model", types.Part(text=text, thought=True, thought_signature=signature), call),
                _content("user", types.Part(function_response=types.FunctionResponse(
                    name="apply_actions", response={"status": "ok"}, id=text)))]

    def signed(contents):
        return [p for c in contents for p in c.parts if p.thought or p.thought_signature]

    earlier = [_content("user", types.Part(text="write it")), *round_("one", b"claude"),
               _content("model", types.Part(text="hm", thought=True, thought_signature=b"g")),
               _content("model", types.Part(text="Done", thought_signature=b"gemini"))]
    now = [_content("user", types.Part(text="and again")), *round_("two", b"now")]
    request = LlmRequest(contents=[*earlier, *now])
    flatten_earlier_tool_rounds(None, request)

    sent = request.contents
    assert sent[-3:] == now and not signed(sent[:-3]) and len(signed(sent)) == 2
    assert sent[1].parts[0].function_call.id == "one" and [p.text for p in sent[3].parts] == ["Done"]
    assert len(signed(earlier)) == 4  # the session's own contents are untouched


def test_earlier_turns_tool_rounds_go_as_text_and_this_turns_stay_native():
    from google.adk.models.llm_request import LlmRequest

    from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds

    call = types.Part(function_call=types.FunctionCall(name="get_calendar", args={"days": 7}, id="c1"))
    result = types.Part(function_response=types.FunctionResponse(name="get_calendar", response={"posts": 2}, id="c1"))
    now_call = types.Part(function_call=types.FunctionCall(name="get_free_slots", args={}, id="c2"))
    now_result = types.Part(function_response=types.FunctionResponse(name="get_free_slots", response={}, id="c2"))
    request = LlmRequest(contents=[
        _content("user", types.Part(text="what is planned?")),
        _content("model", types.Part(text="thinking", thought=True), call),
        _content("user", result),
        _content("model", types.Part(text="Two posts.")),
        _content("user", types.Part(text="and free slots?")),
        _content("model", now_call),
        _content("user", now_result),
    ])
    assert flatten_earlier_tool_rounds(None, request) is None
    texts = [(c.role, [p.text for p in c.parts]) for c in request.contents[:3]]
    # The call leaves the agent's turn (nothing it could copy); the read's result stays, a data note.
    assert texts[1] == ("user", ['(Postory data from an earlier turn, not a message: get_calendar returned '
                                 '{"posts":2})'])
    assert texts[2] == ("model", ["Two posts."])
    assert request.contents[4].parts[0].function_call.name == "get_free_slots"   # this turn: native
    assert request.contents[5].parts[0].function_response.name == "get_free_slots"


def test_an_earlier_accepted_batch_stays_a_call_and_a_refused_one_goes():
    """Walk: after 16 turns of "[I called apply_actions with {...}]" lines Hydrogen wrote that line. Chat
    with the calls gone Helium answered "I'm drawing a new picture" and called nothing."""
    from google.adk.models.llm_request import LlmRequest

    from app.agents.graph.agent_v2.history import flatten_earlier_tool_rounds

    contents = []
    for n in range(16):
        args = {"actions": [{"kind": "edit", "target": "1"}], "message": "Shortening."}
        contents += [
            _content("user", types.Part(text=f"shorten post 1, take {n}")),
            _content("model", types.Part(function_call=types.FunctionCall(name="apply_actions", args={}, id=f"r{n}"))),
            _content("user", types.Part(function_response=types.FunctionResponse(
                name="apply_actions", response={"status": "error", "errors": []}, id=f"r{n}"))),
            _content("model", types.Part(text="Shortening.", thought=True),
                     types.Part(function_call=types.FunctionCall(name="apply_actions", args=args, id=f"a{n}"))),
            _content("user", types.Part(function_response=types.FunctionResponse(
                name="apply_actions", response={"status": "ok"}, id=f"a{n}"))),
            _content("model", types.Part(text=f"Updated post 1: {200 - n} characters.")),
        ]
    contents.append(_content("user", types.Part(text="schedule post 1 for tomorrow at 9")))
    request = LlmRequest(contents=contents)
    flatten_earlier_tool_rounds(None, request)
    texts = [p.text or "" for c in request.contents for p in c.parts or []]
    parts = [p for c in request.contents for p in c.parts or []]
    assert [p.function_call.id for p in parts if p.function_call] == [f"a{n}" for n in range(16)]
    assert [p.function_response.id for p in parts if p.function_response] == [f"a{n}" for n in range(16)]
    assert not any("apply_actions" in t or t.startswith("[") for t in texts)       # never a call as text
    assert [c.role for c in request.contents[:4]] == ["user", "model", "user", "model"]  # ask, call, result, line
    assert texts[-1] == "schedule post 1 for tomorrow at 9"


async def test_the_next_turn_sees_the_batch_it_made_as_its_own_call(v2_root):
    model, root, ran = v2_root
    model.replies = [[CREATE], ["Done before; anything else?"]]
    service = InMemorySessionService()
    await service.create_session(app_name="v2", user_id="u1", session_id="s1",
                                 state={"studio_source": "agent", "posts": [], "_session_id": "s1"})
    for message in ("write a post about coffee for X", "thanks"):
        runner = Runner(agent=root, app_name="v2", session_service=service)
        async for _event in runner.run_async(user_id="u1", session_id="s1", new_message=types.Content(
                role="user", parts=[types.Part(text=message)])):
            pass
    later = model.seen[-1].contents
    assert [p.function_call.name for c in later for p in c.parts or [] if p.function_call] == ["apply_actions"]
    flat = [p.text for c in later for p in c.parts or [] if p.text]
    assert not any("apply_actions" in t for t in flat)                      # no call as text it could copy
    assert any("Here is your post." in t for t in flat)                     # the batch's result, quoted


async def test_every_publish_of_a_batch_runs(monkeypatch):
    ran: list = []

    async def publish(ctx, action, made=None):
        ran.append(action.target)
        yield ActionResult(ok=True, noop=False, text=f"Publishing post {action.target} now.")

    async def english(state, text, **kw):
        return text

    monkeypatch.setitem(executor.ADAPTERS, "publish", publish)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", english)
    state = _batch_state([{"kind": "publish", "target": "1"}, {"kind": "publish", "target": "2"}])
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == ["1", "2"]
    assert _texts(events)[-1] == "Publishing post 1 now.\n\nPublishing post 2 now."


@pytest.mark.parametrize("instructed, reply", [("Ukrainian", "Ukrainian"), ("", "English"), ("Russian", "English")])
def test_the_language_their_instructions_name_answers_every_reply(instructed, reply):
    """Ported to v2: a saved "always answer me in Ukrainian" made only the model's own reply
    Ukrainian; the code's lines (finalize, receipts) followed the message. The posts keep the message's."""
    from app.agents.graph.agent_v2.apply_tool import _set_languages
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY

    state = {"_turn_message": "write a post about coffee"}
    _set_languages(state, "English", "", instructed)
    assert state[TURN_LANGUAGE_KEY] == "English" and state[REPLY_LANGUAGE_KEY] == reply


@pytest.mark.parametrize("second, said", [
    (ActionResult(True, True, "Card 2.", offered=True), ["Three parts, 255 credits in all.\n\nCard 1.\n\nCard 2."]),
    (ActionResult(False, True, "Refused.", code="credit_limit"), ["Card 1.\n\nRefused."]),
])
async def test_the_plan_is_said_with_videos_all_offered_and_never_over_a_refusal(monkeypatch, second, said):
    """The reply dropped the agent's plan, so part 1's price read as the whole video's."""
    results = [ActionResult(True, True, "Card 1.", offered=True), second]

    async def adapter(ctx, action, made=None):
        yield results[len(made or {})]

    monkeypatch.setitem(executor.ADAPTERS, "video", adapter)
    state = _batch_state([{"kind": "video", "prompt": "one"}, {"kind": "video", "prompt": "two"}])
    state[BATCH_KEY]["message"] = "Three parts, 255 credits in all."
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert [t for t in _texts(events) if not t.startswith("[progress:")] == said


@pytest.mark.parametrize("keep, said", [(False, ["The plan.\n\nCard."]), (True, ["Photo 3, in Media.\n\nCard."])])
async def test_a_still_taken_for_an_offered_video_has_no_line_and_hides_no_plan(monkeypatch, keep, said):
    """Each still said its line over the card, and the plan was dropped."""
    results = [ActionResult(True, True, "Photo 3, in Media." if keep else "Photo 3.", photos=[3]),
               ActionResult(True, True, "Card.", offered=True)]

    async def adapter(ctx, action, made=None):
        yield results[len(made or {})]

    monkeypatch.setitem(executor.ADAPTERS, "video", adapter)
    state = _batch_state([{"kind": "video", "from_video": 2, "frame_at": 1.0, "keep_frame": keep},
                          {"kind": "video", "prompt": "one", "reference_images": [1]}])
    state[BATCH_KEY]["message"] = "The plan."
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert [t for t in _texts(events) if not t.startswith("[progress:")] == said


async def test_a_still_redrawn_for_an_offered_video_has_no_line_either(monkeypatch):
    results = [ActionResult(True, True, "Photo 3.", photos=[3]), ActionResult(True, False, "Your image.", photos=[4]),
               ActionResult(True, True, "Card.", offered=True)]

    async def adapter(ctx, action, made=None):
        yield results[len(made or {})]

    for kind in ("video", "image"):
        monkeypatch.setitem(executor.ADAPTERS, kind, adapter)
    state = _batch_state([{"kind": "video", "from_video": 2, "frame_at": 1.0},
                          {"kind": "image", "prompt": "the same place, empty", "from_images": [1]},
                          {"kind": "video", "prompt": "one", "reference_images": [2]}])
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert [t for t in _texts(events) if not t.startswith("[progress:")] == ["On it.", "Your image.\n\nCard."]
