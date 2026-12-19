"""One "won't go out" line a chat v2 turn, about the board as its batch left it.

Seen: a create with a set_settings that changed nothing lost the line; set_accounts with a thread of the
same post kept "post 1 can't go out yet on X (too long)" though the thread had made it fit. Each action's
finalizer said its own line mid-batch and look-ahead keys guessed which later action speaks instead (the
one); now the finalizers of a batch of several actions record their posts and the executor reads the
blockers once. The real executor, adapters and finalizers; the model, the calendar's writes and card_issues are doubles.
"""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2 import calendar_adapters, executor
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import blocker_line
from app.agents.shared.constants import TURN_RECORD_KEY
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

X = "11111111-1111-1111-1111-111111111111"
LONG = "Every long release hides the bug that the next one ships. " * 6
PIECES = [LONG[:174].strip(), LONG[174:].strip()]
HEAD = "Heads-up:"


def _state(actions: list[dict], posts=(), **extra) -> dict:
    return {"_user_id": "u1", "_timezone": "UTC", "_reply_language": "English", "archived_posts": [],
            "_connected_accounts": [{"id": X, "platform": "x", "username": "me"}],
            "social_connection_id": X, "social_connection_platform": "x", "_social_connection_data": {},
            "posts": [dict(p) for p in posts], "_turn_message": "make them",
            BATCH_KEY: {"turn": "i1", "actions": actions, "message": "", "said_beside": False, "held": []}, **extra}


def _post(pid: str, text: str = "short") -> dict:
    return {"id": pid, "post": text, "parts": None, "social_connection_id": X, "accounts_set": True,
            "updated_at": "u0", "per_connection_settings": {}}


def _issue(code="text_too_long", kind="text", account=X):
    return {"account_id": account, "code": code, "field": "parts[0].text", "kind": kind, "message": "m"}


@pytest.fixture
def world(monkeypatch):
    """``card_issues`` reads the board: a part over 280 is too long, a post marked ``lacks`` lacks that; every read is
    kept in ``reads``. The calendar's ops answer ``results`` in turn."""
    from types import SimpleNamespace

    w = SimpleNamespace(reads=[], results=[], blocked={})

    def read(user_id, state, posts):
        w.reads.append([p["id"] for p in posts])
        return [[*([_issue()] if max(len(t) for t in (p.get("parts") or [p.get("post") or ""])) > 280 else []),
                 *w.blocked.get(p["id"], [])] for p in posts]

    def run_plan(user_id, state, plan):
        out = w.results.pop(0)
        return (out(state) if callable(out) else out), {}

    async def no_list(state, calendar_ids, settings):
        state["_schedule_list"] = []

    async def none(*a, **k):
        return None

    monkeypatch.setattr(blocker_line, "read_blockers", read)
    monkeypatch.setattr("app.agents.graph.pipeline.schedule.run_plan", run_plan)
    monkeypatch.setattr(calendar_adapters, "_list", no_list)
    monkeypatch.setattr("app.agents.graph.schedule_reply.written_reply", none)
    monkeypatch.setitem(executor.ADAPTERS, "create", _create)
    monkeypatch.setitem(executor.ADAPTERS, "edit", _edit)
    return w


async def _create(ctx, action, made=None):
    """Today's create's end: its staged post, its finalizer's line."""
    state = ctx.state
    pid = f"n{len(state['posts']) + 1}"
    state[f"_pending_post:{pid}"] = {**_post(pid, action.brief), "created_at": pid}
    line = await blocker_line.create_line(state)
    yield ActionResult(ok=True, noop=False, text="\n\n".join(t for t in (f"Wrote {pid}.", line) if t), post_ids=[pid])


async def _edit(ctx, action, made=None):
    from app.agents.graph.agent_v2.refs import resolve

    targets = await resolve(ctx.state, action.targets, made, on_board=True)
    for pid in targets.board:
        ctx.state[f"_pending_update:{pid}"] = {"post_id": pid, "content": action.instruction, "updated_at": "u1"}
    line = await blocker_line.edit_line(ctx.state)
    yield ActionResult(ok=True, noop=False, text="\n\n".join(t for t in ("Updated.", line) if t))


async def _run(state) -> str:
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    texts = [p.text for e in events if e.content is not None and not e.isolation_scope
             for p in e.content.parts or [] if p.text]
    return texts[-1] if texts else ""


def _result(op, code, pid, ok=True, **extra):
    return {"op": op, "ok": ok, "code": code, "session_post_id": pid, "connection_ids": [X], "params": {}, **extra}


def _setting(code, pid):
    return _result("set_settings", code, pid, params={"key": "reply_settings", "network": "x", "value": "following"})


SET = {"kind": "schedule", "op": "set_settings", "settings": [{"key": "reply_settings", "value": "\"following\"",
                                                               "value_quote": "followers"}]}
CREATE = {"kind": "create", "brief": "short"}


# --- the Seen cases ------------------------------------------------------------------------------
async def test_a_create_whose_set_settings_changed_nothing_still_gets_its_line(world):
    world.blocked = {f"n{i}": [_issue("media_required", "media")] for i in (1, 2, 3)}
    world.results = [[_setting("setting_set", "n1")], [_setting("setting_unchanged", "n2")],
                     [_setting("setting_unchanged", "n3")]]
    state = _state([CREATE, CREATE, CREATE, {**SET, "targets": ["$1"]}, {**SET, "targets": ["$2"]},
                    {**SET, "targets": ["$3"]}])
    reply = await _run(state)
    assert reply.endswith("Heads-up: posts 1–3 can't go out yet on X @me (needs media) — say \"fix them\" and I'll "
                          "fix what I can.")
    assert reply.count(HEAD) == 1
    assert world.reads == [["n1", "n2", "n3"]]  # read once, after the last action


async def test_set_accounts_then_a_thread_that_made_it_fit_says_no_stale_too_long(world):
    world.results = [[_result("set_accounts", "accounts_set", "p1", params={"added": [X], "removed": [], "mode": "only"})]]
    accounts = {"kind": "schedule", "op": "set_accounts", "targets": ["1"], "accounts": [X], "accounts_mode": "only",
                "accounts_quote": "for X"}
    thread = {"kind": "thread", "target": "1", "ops": [{"op": "edit", "part": 1, "text": PIECES[0]},
                                                       {"op": "add", "text": PIECES[1]}]}
    state = _state([accounts, thread], [_post("p1", LONG.strip())])
    reply = await _run(state)
    assert len(state["posts"][0]["parts"]) == 2 and HEAD not in reply, reply
    assert world.reads == [["p1"]]
    # A batch of one action reads as today: the same set_accounts alone says it.
    world.results = [[_result("set_accounts", "accounts_set", "p1", params={"added": [X], "removed": [], "mode": "only"})]]
    alone = await _run(_state([accounts], [_post("p1", LONG.strip())]))
    assert "post 1 can't go out yet on X @me (too long)" in alone


# --- what the earlier patches fixed ------------------------------------------------------------------
async def test_a_create_then_an_edit_of_it_says_the_line_once_and_about_the_text_it_is_left_with(world):
    world.blocked = {"n1": [_issue("reconnect_required", "reconnect")]}
    batch = [CREATE, {"kind": "edit", "targets": ["$1"], "instruction": "shorter"}]
    reply = await _run(_state(batch))
    assert reply.startswith("Wrote n1.\n\nUpdated.") and reply.count(HEAD) == 1
    # A new issue the edit leaves is in that one line.
    world.blocked = {}
    reply = await _run(_state([CREATE, {"kind": "edit", "targets": ["$1"], "instruction": LONG}]))
    assert reply.count(HEAD) == 1 and "post 1 can't go out yet on X @me (too long)" in reply
    # …and one it took away is not.
    reply = await _run(_state([{"kind": "create", "brief": LONG}, batch[1]]))
    assert HEAD not in reply


async def test_an_edit_then_its_schedule_leaves_the_post_to_the_schedule(world):
    world.blocked = {p: [_issue("no_channel", "accounts", None)] for p in ("p1", "p2")}
    edit = {"kind": "edit", "targets": ["1", "2"], "instruction": "shorter"}
    send = {"kind": "schedule", "op": "schedule", "targets": ["1"], "at": "2026-12-30T09:00", "at_quote": "9"}
    world.results = [[_result("schedule", "scheduled", "p1", at="2026-12-30T09:00:00+00:00")]]
    reply = await _run(_state([edit, send], [_post("p1"), _post("p2")]))
    assert "post 2 goes to no account yet" in reply and "post 1 goes" not in reply and "posts 1" not in reply
    assert reply.count(HEAD) == 1 and reply.index("Scheduled") < reply.index(HEAD)
    # A post changed after it was answered for is in.
    world.results = [[_result("schedule", "scheduled", "p1", at="2026-12-30T09:00:00+00:00")]]
    reply = await _run(_state([send, edit], [_post("p1"), _post("p2")]))
    assert "posts 1 and 2 go to no account yet" in reply


async def test_a_created_posts_own_set_settings_fixed_it_no_line_first(world):
    world.blocked = {"n1": [_issue("setting_required", "settings")]}

    def fixes(state):
        world.blocked = {}
        return [_setting("setting_set", "n1")]

    world.results = [fixes]
    reply = await _run(_state([CREATE, {**SET, "targets": ["$1"]}]))
    assert HEAD not in reply and "Wrote n1." in reply


@pytest.mark.parametrize("op, code", [("publish_now", "offered"), ("save_draft", "draft_saved"),
                                      ("schedule_next_slot", "queued"), ("fix_issues", "fix_needs_you")])
async def test_a_post_a_later_action_answered_for_is_left_out(world, op, code):
    world.blocked = {"n1": [_issue("media_required", "media")]}
    world.results = [[_result(op, code, "n1", ok=code != "fix_needs_you", params={"items": []})]]
    later = {"kind": "publish", "target": "$1"} if op == "publish_now" else {
        "kind": "schedule", "op": "fix_issues" if op == "fix_issues" else "next_slot", "targets": ["$1"]}
    if op == "fix_issues":
        async def fixes(ctx, user_id, plan):
            return world.results.pop(0), {}
        import app.agents.graph.pipeline.schedule as branch
        import app.agents.graph.pipeline.schedule_fix_ops as fix
        mp = pytest.MonkeyPatch()
        mp.setattr(fix, "run_with_fixes", fixes)
        if hasattr(branch, "run_with_fixes"):
            mp.setattr(branch, "run_with_fixes", fixes)
        try:
            reply = await _run(_state([CREATE, later]))
        finally:
            mp.undo()
    else:
        reply = await _run(_state([CREATE, later]))
    assert HEAD not in reply, reply


@pytest.mark.parametrize("on", ([X], []))
async def test_a_board_posts_save_answers_for_it_only_when_it_is_on_no_account(world, monkeypatch, on):
    """"Saved to drafts!" names nothing that holds the post: an edit of an over-limit post saved with it lost its line.
    On no account the save's own reply says so."""
    from app.agents.graph.pipeline import manage

    world.blocked = {p: [_issue("media_required", "media")] for p in ("p1", "p2")}

    async def saved(state, op):
        return {"success": True, "saved_on": on, "connection_ids": on} if op.post_id == "p1" else {
            "success": False, "error": "no room"}

    monkeypatch.setattr(manage, "save_draft_op", saved)
    edit = {"kind": "edit", "targets": ["1", "2"], "instruction": "x"}
    save = {"kind": "manage", "op": "save_draft", "targets": ["1", "2"], "targets_quote": "save both"}
    board = [_post("p1"), _post("p2")]
    reply = await _run(_state([edit, save], board, _turn_message="save both"))
    assert ("posts 1 and 2 can't go out yet" if on else "post 2 can't go out yet") in reply
    reply = await _run(_state([edit, {**save, "targets": ["1"], "targets_quote": ""}], board[:1]))
    assert reply.count("post 1 can't go out yet on X @me (needs media)") == (1 if on else 0)
    world.blocked = {}
    reply = await _run(_state([{**edit, "targets": ["1"], "instruction": LONG}, {**save, "targets": ["1"],
                               "targets_quote": ""}], board[:1]))
    assert ("post 1 can't go out yet on X @me (too long)" in reply) is bool(on)


# --- a step that failed, was skipped, or a run cut off --------------------------------------------------
async def test_a_failed_or_refused_later_step_does_not_lose_the_earlier_ones_line(world, monkeypatch):
    world.blocked = {"n1": [_issue("media_required", "media")]}
    send = {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": "2026-12-30T09:00", "at_quote": "9"}

    def boom(state):
        raise RuntimeError("calendar down")

    for outcome in (boom, [_result("schedule", "too_soon", "n1", ok=False)]):
        world.results = [outcome]
        assert "post 1 can't go out yet on X @me (needs media)" in await _run(_state([CREATE, send]))
    # A refusal that says the post has no account already said it.
    world.blocked = {"n1": [_issue("no_channel", "accounts", None)]}
    world.results = [[_result("schedule", "needs_account", "n1", ok=False)]]
    assert HEAD not in await _run(_state([CREATE, send]))

    # A step skipped because the one it waits on failed.
    async def fails(ctx, action, made=None):
        raise RuntimeError("no model")
        yield

    world.blocked = {"n1": [_issue("media_required", "media")]}
    monkeypatch.setitem(executor.ADAPTERS, "edit", fails)
    reply = await _run(_state([CREATE, {"kind": "edit", "targets": ["$1"], "instruction": "x"}, send]))
    assert executor.SKIPPED_LINE in reply and reply.count("post 1 can't go out yet") == 1


async def test_a_resumed_batch_ends_with_the_line_for_the_posts_done_before_the_cut(world, monkeypatch):
    world.blocked = {"n1": [_issue("media_required", "media")]}

    class Stop(BaseException):
        pass

    async def cut(ctx, action, made=None):
        raise Stop
        yield

    state = _state([CREATE, {"kind": "edit", "targets": ["$1"], "instruction": "x"}])
    monkeypatch.setitem(executor.ADAPTERS, "edit", cut)
    with pytest.raises(Stop):
        await _run(state)

    async def nothing(ctx, action, made=None):
        yield ActionResult(ok=True, noop=True, text="Nothing to change.")

    monkeypatch.setitem(executor.ADAPTERS, "edit", nothing)
    reply = await _run(state)
    assert reply.startswith("Wrote n1.") and reply.count("post 1 can't go out yet on X @me (needs media)") == 1
    assert state[blocker_line.RECORD_KEY] is None


async def test_a_cut_off_batch_never_mutes_the_next_turns_line(monkeypatch):
    from app.agents.graph.agent_v2 import nodes

    async def shortcut(ctx):
        return nodes.Event(output=None, route="X")

    monkeypatch.setattr(nodes, "entry_shortcut", shortcut)
    state = {blocker_line.RECORD_KEY: {"changed": [], "answered": []}}
    async for _ in nodes.agent_entry_node(FakeCtx(state), None):
        break
    assert state[blocker_line.RECORD_KEY] is None


# --- as before ---------------------------------------------------------------------------------------
async def test_one_action_a_v1_turn_and_a_format_batch_read_as_before(world, monkeypatch):
    world.blocked = {p: [_issue("media_required", "media")] for p in ("n1", "p1", "p2")}
    reply = await _run(_state([CREATE]))
    assert reply.startswith("Wrote n1.\n\nHeads-up: the new post can't go out yet on X @me (needs media)")
    v1 = {"_user_id": "u1", "posts": [], "_pending_post:n1": {"id": "n1"}}
    assert (await blocker_line.create_line(v1)).startswith("Heads-up: the new post")

    async def ok(*a, **k):
        return None

    async def formatted(state, post, user_id, timing):
        return "formatted", 0

    world.reads.clear()
    monkeypatch.setattr("app.agents.graph.format_turn.open_bill", ok)
    monkeypatch.setattr("app.agents.graph.format_turn.close_bill", ok)
    monkeypatch.setattr("app.agents.graph.format_post.format_board_post", formatted)
    from app.agents.graph.agent_v2.edit_adapters import run_edit

    monkeypatch.setitem(executor.ADAPTERS, "edit", run_edit)
    fmt = [{"kind": "edit", "mode": "format", "targets": [n]} for n in ("1", "2")]
    assert HEAD not in await _run(_state(fmt, [_post("p1"), _post("p2")])) and world.reads == []


async def test_a_too_long_the_reply_already_said_stays_out_of_the_line(world):
    from app.agents.graph.pipeline.held_text import mark_said

    async def kept(ctx, action, made=None):
        async for item in _create(ctx, action, made):
            mark_said(ctx.state, "n1", [X])
            yield item

    executor.ADAPTERS["create"] = kept  # the fixture's setitem puts the real one back
    world.results = [[_setting("setting_unchanged", "n1")]]
    reply = await _run(_state([{"kind": "create", "brief": LONG}, {**SET, "targets": ["$1"]}],
                              **{TURN_RECORD_KEY: {"task_id": "i1"}}))
    assert HEAD not in reply and "Wrote n1." in reply


async def test_a_post_gone_from_the_board_and_a_lone_noop_setup_get_no_line(world):
    world.blocked = {"p1": [_issue("media_required", "media")]}
    world.results = [[_setting("setting_unchanged", "p1")], [_setting("setting_unchanged", "p1")]]
    reply = await _run(_state([{**SET, "targets": ["1"]}, {**SET, "targets": ["1"]}], [_post("p1")]))
    assert HEAD not in reply
    assert await blocker_line.batch_line(_state([]), [{"changed": ["gone"], "answered": []}]) == ""


async def test_the_line_goes_in_the_replys_language(world, monkeypatch):
    world.blocked = {"n1": [_issue("media_required", "media")]}
    said = []

    async def localize(state, text, verbatim=None, model_written=False):
        said.append(text)
        return f"<{text}>"

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", localize)
    world.results = [[_setting("setting_unchanged", "n1")]]
    reply = await _run(_state([CREATE, {**SET, "targets": ["$1"]}]))
    assert said[-1].startswith(HEAD) and reply.endswith(f"<{said[-1]}>")


async def test_many_posts_are_all_read(world):
    board = [_post(f"p{i}") for i in range(1, 15)]
    world.blocked = {p["id"]: [_issue("media_required", "media")] for p in board}
    first = {"kind": "edit", "targets": [str(i) for i in range(1, 8)], "instruction": "x"}
    reply = await _run(_state([first, {**first, "targets": [str(i) for i in range(8, 15)]}], board))
    assert "posts 1–14 can't go out yet" in reply
