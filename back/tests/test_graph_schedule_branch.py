"""The SCHEDULE branch through the real graph (slices 2–3).

Same harness as ``test_graph_pipeline_branches.py``: the real root workflow on a
real Runner, the router and the schedule planner replaced by stubs (the planner
seam), the ops' DB half (``schedule.run_plan``, ``schedule._accounts``) faked —
the ops themselves run on the database in
``tests/unit/agents/test_studio_schedule_actions.py``. No model is called.

What it pins: the reply is built from the result codes (en + uk, never the
model's words); each reply's cards are logged with its timestamp and bound to it
in the session detail; a calendar view becomes a ``plan`` card (the Plan tab),
a pace refusal a ``failure`` card with ``next_allowed_at``; a typed delete offers
the archive and only a click on that reply's offer archives; schedule turns are
never billed; the dev stub (``stub:`` + JSON) skips both models.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import schedule as schedule_mod
from app.agents.shared.constants import (
    ACTION_CARDS_LOG_KEY,
    ARCHIVE_OFFER_KEY,
    ARCHIVE_POSTS_INTENT,
    TURN_INTENT_KEY,
    TURN_OFFER_ID_KEY,
)
from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture import)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    reply,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

# asyncio_mode = auto (pytest.ini) runs the async tests.

CID = "11111111-1111-1111-1111-111111111111"
AT = "2026-11-17T09:30:00+00:00"


def _result(op, code, ok=True, **extra) -> dict:
    base = {"op": op, "ok": ok, "code": code, "params": {}, "post_id": None, "session_post_id": None,
            "scheduled_post_ids": [], "connection_ids": [CID], "at": None, "next_allowed_at": None,
            "issues": []}
    return {**base, **extra}


@pytest.fixture()
def schedule_env(monkeypatch):
    """Router → SCHEDULE; the calendar read and the ops' DB half replaced."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "SCHEDULE"}))
    monkeypatch.setattr(schedule_mod, "_accounts", lambda user_id, state, listing=True: ([], {CID: "x @me"}))
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [])
    seen: dict = {}

    def use(results, saved=None):
        def fake_run_plan(user_id, state, plan):
            seen["plan"] = plan
            return list(results), dict(saved or {})
        monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    return use, seen


def _planner(monkeypatch, plan: dict):
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", plan))


def _seed(**extra):
    return graph_state(posts=[make_post("p1", "A post about tea")], _user_id="22222222-2222-2222-2222-222222222222", _timezone="UTC",
                       social_connection_id=CID, **extra)


async def test_a_scheduled_post_answers_from_its_code_and_logs_a_receipt(monkeypatch, schedule_env):
    use, seen = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "schedule", "at_local": "2026-11-17T09:30",
                                           "at_quote": "Tue 9:30"}]})
    use([_result("schedule", "scheduled", post_id="d1", session_post_id="p1",
                 scheduled_post_ids=["s1"], at=AT)], saved={"p1": "d1"})

    events, state = await drive(_seed(), "schedule it for Tue 9:30")

    assert seen["plan"].operations[0].at_quote == "Tue 9:30"
    assert reply(events) == "Scheduled post 1 for Tue Nov 17, 9:30 on X."
    [entry] = state[ACTION_CARDS_LOG_KEY]
    assert entry["cards"] == [{
        "kind": "receipt", "action": "scheduled", "at": AT, "post_id": "d1", "session_post_id": "p1",
        "scheduled_post_ids": ["s1"], "connection_ids": [CID], "preview": "A post about tea", "status": "scheduled",
    }]
    # The board post remembers its draft: a later op reuses it while unchanged.
    assert state["posts"][0]["saved_draft_id"] == "d1"
    assert state["_noop"] is True  # schedule turns are never billed
    assert state["_turn_intent"] == "SCHEDULE"


async def test_ukrainian_replies_are_fixed_text(monkeypatch, schedule_env):
    use, _ = schedule_env
    monkeypatch.setattr(pw, "create_intent_router", agent_stub(
        "intent_router", {"intent": "SCHEDULE", "reply_language": "Ukrainian"}))
    _planner(monkeypatch, {"operations": [{"action": "schedule_next_slot"}]})
    use([_result("schedule_next_slot", "queued", post_id="d1", scheduled_post_ids=["s1"], at=AT)])

    events, _state = await drive(_seed(), "постав у чергу")

    assert reply(events) == "У черзі на вт 17 лист., 9:30 у X — найближчий вільний слот."


async def test_show_calendar_opens_the_plan_tab_card(monkeypatch, schedule_env):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "show_calendar",
                                           "range": {"from_date": "2026-11-16", "to_date": "2026-11-22"}}]})
    use([_result("show_calendar", "calendar_shown", params={
        "focus": "calendar", "from": "2026-11-16T00:00:00+00:00", "to": "2026-11-23T00:00:00+00:00",
        "scheduled": 2, "drafts": 1, "free_slots": 9,
    })])

    events, state = await drive(_seed(), "show my calendar next week")

    assert reply(events) == (
        "Your plan for Nov 16 – Nov 22 is open on the right: 2 scheduled, 1 drafts, 9 free slots."
    )
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card == {"kind": "plan", "focus": "calendar", "range_from": "2026-11-16T00:00:00+00:00",
                    "range_to": "2026-11-23T00:00:00+00:00", "connection_ids": [CID]}


async def test_a_pace_refusal_offers_the_next_allowed_time(monkeypatch, schedule_env):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "schedule", "at_local": "2026-11-17T09:30",
                                           "at_quote": "9:30"}]})
    use([_result("schedule", "posting_too_often", ok=False, post_id="d1",
                 next_allowed_at="2026-11-17T09:40:00+00:00")])

    events, state = await drive(_seed(), "schedule it at 9:30")

    assert reply(events) == "X can't take another post then — the next allowed time is Tue Nov 17, 9:40."
    [card] = state[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert card["kind"] == "failure" and card["code"] == "posting_too_often"
    assert card["next_allowed_at"] == "2026-11-17T09:40:00+00:00" and card["post_id"] == "d1"


async def test_refusals_read_as_questions_not_actions(monkeypatch, schedule_env):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "schedule"}, {"action": "cancel", "list": "calendar",
                                                                   "post_id": "nope"}]})
    use([_result("schedule", "needs_time", ok=False), _result("cancel", "unknown_post", ok=False)])

    events, state = await drive(_seed(), "schedule it and cancel that one")

    assert reply(events) == (
        'Which time? Tell me the day and time, e.g. "tomorrow at 9:30".\n\n'
        "I couldn't find that post — tell me its number on the board or in your calendar."
    )
    assert ACTION_CARDS_LOG_KEY not in state or not state[ACTION_CARDS_LOG_KEY]


@pytest.mark.parametrize("error, said", [
    ("", "I couldn't find that post"),
    # The planner's reason names what is not there ("edit my Sunday post", nothing that day).
    ("Nothing is scheduled on Sunday.", "Nothing is scheduled on Sunday."),
])
async def test_a_planner_with_no_operation_explains_itself(monkeypatch, schedule_env, error, said):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [], "error_code": "post_not_found", "error": error})
    use([])

    events, _state = await drive(_seed(), "schedule the cat post")

    assert reply(events).startswith(said)


def _entry(post_id: str, preview: str) -> dict:
    return {"session_post_id": None, "post_id": post_id, "preview": preview, "connection_ids": [CID],
            "status": "draft", "at": None}


def _offered(post_id: str, preview: str) -> dict:
    return _result("delete", "archive_offered", post_id=post_id, params={"_archive": _entry(post_id, preview)})


@pytest.fixture()
def archived_calls(monkeypatch):
    """The click's calendar archive (``archive_offer._archive_calendar``) recorded, never run."""
    calls: list = []

    def fake(user_id, ids, shadows=None):
        calls.append(list(ids))
        return ([{**_result("delete", "archived", post_id=i, params={"cancelled": []}), "session_post_id": f"card-{i}"}
                 for i in ids], [{"id": f"card-{i}", "post": "Dated draft", "saved_draft_id": i} for i in ids])

    monkeypatch.setattr("app.agents.graph.pipeline.archive_offer._archive_calendar", fake)
    return calls


async def test_a_typed_delete_offers_the_archive_and_only_its_click_archives(monkeypatch, schedule_env,
                                                                              archived_calls):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "delete", "list": "calendar", "position": 1}]})
    use([_offered("d9", "Dated draft")])

    events, state = await drive(_seed(), "delete tomorrow's draft")

    assert reply(events) == ("This post will go to your Archive:\n- Dated draft (X)\n\n"
                             "Nothing is archived yet — press Archive post below to confirm, or Cancel.")
    assert archived_calls == []  # nothing moves before the click
    offer = state[ARCHIVE_OFFER_KEY]
    assert offer["posts"] == [_entry("d9", "Dated draft")] and offer["offer_id"]

    click = dict(state, **{TURN_INTENT_KEY: ARCHIVE_POSTS_INTENT, TURN_OFFER_ID_KEY: offer["offer_id"]})
    events, after = await drive(click, "Archive post")
    assert archived_calls == [["d9"]]
    assert reply(events) == "Moved \u201cDated draft\u201d to your Archive."
    [card] = after[ACTION_CARDS_LOG_KEY][-1]["cards"]
    assert (card["kind"], card["action"], card["post_id"], card["preview"], card["status"]) == (
        "receipt", "archived", "d9", "Dated draft", "archived")
    assert after[ARCHIVE_OFFER_KEY] is None and after["_noop"] is True
    # The chat's archive holds it now: the History the panel opens on, its Restore brings the draft back.
    [held] = after["archived_posts"]
    assert (held["id"], held["saved_draft_id"], bool(held["archived_at"])) == ("card-d9", "d9", True)

    # A second click (the offer was spent with its reply) archives nothing.
    events, _ = await drive(dict(after, **{TURN_INTENT_KEY: ARCHIVE_POSTS_INTENT}), "Archive post")
    assert archived_calls == [["d9"]]
    assert reply(events) == "That button has expired — ask me again if you still want those posts archived."


async def test_a_stale_archive_click_never_spends_a_newer_offer(monkeypatch, schedule_env, archived_calls):
    """Tab A's old Archive button (its offer id) after tab B's turn made a newer offer for another
    post: the click archives nothing."""
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "delete", "list": "calendar", "position": 1}]})
    use([_offered("dA", "Draft A")])
    _events, tab_a = await drive(_seed(), "delete draft A")
    stale_offer = tab_a[ARCHIVE_OFFER_KEY]["offer_id"]
    use([_offered("dB", "Draft B")])
    _events, tab_b = await drive(tab_a, "delete draft B")
    assert tab_b[ARCHIVE_OFFER_KEY]["posts"][0]["post_id"] == "dB"

    for offer_id in (stale_offer, None):
        click = dict(tab_b, **{TURN_INTENT_KEY: ARCHIVE_POSTS_INTENT, TURN_OFFER_ID_KEY: offer_id})
        events, _ = await drive(click, "Archive post")
        assert reply(events) == "That button has expired — ask me again if you still want those posts archived."
    assert archived_calls == []


async def test_the_dev_stub_skips_the_router_and_the_planner(monkeypatch, schedule_env):
    from app.config import settings

    use, seen = schedule_env

    def no_model(*_a, **_k):
        raise AssertionError("a model ran under the dev stub")

    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", no_model))
    monkeypatch.setattr(pw, "create_schedule_planner", agent_stub("schedule_planner", no_model))
    monkeypatch.setattr(settings, "studio_stub_turn", True)
    use([_result("show_slots", "slots_shown", params={"from": "2026-11-16T00:00:00+00:00",
                                                       "to": "2026-11-23T00:00:00+00:00", "slots": []})])
    message = "stub:" + json.dumps({"intent": "SCHEDULE", "plan": {"operations": [{"action": "show_slots"}]}})

    events, state = await drive(_seed(), message)

    assert seen["plan"].operations[0].action == "show_slots"
    assert reply(events) == "No free slots for Nov 16 – Nov 22."
    assert state["_turn_intent"] == "SCHEDULE"


async def test_with_the_stub_off_a_stub_message_is_just_a_message(monkeypatch, schedule_env):
    from app.config import settings

    use, seen = schedule_env
    monkeypatch.setattr(settings, "studio_stub_turn", False)
    _planner(monkeypatch, {"operations": [], "error_code": "other"})
    use([])
    message = "stub:" + json.dumps({"intent": "SCHEDULE", "plan": {"operations": [{"action": "show_slots"}]}})

    await drive(_seed(), message)

    assert "plan" not in seen  # the planner's own (empty) plan ran, not the canned one


@pytest.mark.parametrize("message", [
    # Not structured: words never route, a bare JSON object lacks the prefix.
    "stub: show my slots",
    json.dumps({"intent": "SCHEDULE", "plan": {"operations": []}}),
    # A CREATE stub with no writer output, an intent the stub does not carry, a plan
    # that is not an object.
    "stub:" + json.dumps({"intent": "CREATE", "plan": {}}),
    "stub:" + json.dumps({"intent": "MANAGE", "plan": {}}),
    "stub:" + json.dumps({"intent": "SCHEDULE", "plan": "show_slots"}),
])
def test_only_a_structured_schedule_stub_is_read(monkeypatch, message):
    from app.config import settings
    from app.services.sessions.stub_turn import runs_graph, structured_stub

    monkeypatch.setattr(settings, "studio_stub_turn", True)

    assert structured_stub(message) is None
    assert schedule_mod.stub_plan({"_turn_message": message}) is None
    assert runs_graph(message, None) is False  # D5's canned writer takes it


def test_with_the_stub_on_buttons_and_stub_plans_run_the_graph(monkeypatch):
    from app.config import settings
    from app.services.sessions.stub_turn import runs_graph

    monkeypatch.setattr(settings, "studio_stub_turn", True)
    message = '  stub:{"intent": "SCHEDULE", "plan": {"operations": [{"action": "show_slots"}]}}\n'

    assert schedule_mod.stub_plan({"_turn_message": message}) == {"operations": [{"action": "show_slots"}]}
    assert runs_graph(message, None) is True
    for intent in ("offer_publish", "archive_posts"):
        assert runs_graph("", intent) is True
    assert runs_graph("write a post about tea", "recreate") is False


def test_cards_bind_to_the_reply_they_were_logged_before():
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.action_cards import attach_action_cards

    def msg(i, kind, ts):
        return ChatMessage(id=str(i), type=kind, content=str(i),
                           timestamp=datetime.fromtimestamp(ts, tz=timezone.utc))

    messages = [msg(1, MessageType.user, 100), msg(2, MessageType.agent, 110),
                msg(3, MessageType.user, 200), msg(4, MessageType.agent, 210)]
    state = {ACTION_CARDS_LOG_KEY: [
        {"ts": 105, "cards": [{"kind": "receipt", "action": "queued", "post_id": "d1"}]},
        {"ts": 205, "cards": [{"kind": "plan", "focus": "slots"}, {"kind": "bogus"}]},
    ]}

    out = attach_action_cards(messages, state)

    assert out[1].cards[0].action == "queued"
    assert [c.kind for c in out[3].cards] == ["plan"]  # a malformed card is dropped, not the reply
    assert out[0].cards is None and messages[1].cards is None  # copies only


async def test_the_turn_starts_without_the_cards_whose_draft_is_gone(monkeypatch, schedule_env):
    """posts_entry drops the gone cards before any branch numbers the board."""
    use, seen = schedule_env
    _planner(monkeypatch, {"operations": [{"action": "schedule_next_slot", "position": 1}]})
    boards: list = []

    def fake_run_plan(user_id, state, plan):
        boards.append([p["id"] for p in state.get("posts") or []])
        return [_result("schedule_next_slot", "queued", post_id="d2", scheduled_post_ids=["s1"], at=AT)], {}

    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)
    monkeypatch.setattr("app.services.sessions.board_view.turn_board", lambda state: {"gone": ["p1"], "drafts": {}})
    seed = graph_state(posts=[make_post("p1", "Deleted outside"), make_post("p2", "Still here")],
                       _user_id="22222222-2222-2222-2222-222222222222", _timezone="UTC",
                       social_connection_id=CID, selected_post_id="p1")

    _events, state = await drive(seed, "queue post 1")

    assert boards == [["p2"]]
    assert [p["id"] for p in state["posts"]] == ["p2"] and state.get("selected_post_id") is None


def _three_posts(**extra):
    return graph_state(posts=[make_post(f"p{n}", f"Post {n} about tea") for n in (1, 2, 3)],
                       _user_id="22222222-2222-2222-2222-222222222222", _timezone="UTC",
                       social_connection_id=CID, **extra)


def _gated_run_plan(monkeypatch):
    """The ops' DB half faked, the time gate real: an op schedules only when
    ``schedule_ops.resolve_time`` takes its quote, else asks (``needs_time``)."""
    from app.agents.graph.pipeline.schedule_ops import resolve_time

    def fake_run_plan(user_id, state, plan):
        results = []
        for op in plan.operations:
            post_id = state["posts"][op.position - 1]["id"]
            at = resolve_time(state, op)
            results.append(_result("schedule", "scheduled", session_post_id=post_id, at=at.isoformat()) if at
                           else _result("schedule", "needs_time", ok=False, session_post_id=post_id))
        return results, {}
    monkeypatch.setattr(schedule_mod, "run_plan", fake_run_plan)


def _ops(*pairs):
    return {"operations": [{"action": "schedule", "position": n, "at_local": at, "at_quote": quote}
                           for n, (at, quote) in enumerate(pairs, 1)]}


async def test_one_time_for_three_named_days_schedules_each_post_on_its_day(monkeypatch, schedule_env):
    """The walk's prompt and the planner's real ops: Mon, Wed and Fri at
    10:00 — not only Friday's post with "which time?" for the rest."""
    _gated_run_plan(monkeypatch)
    _planner(monkeypatch, _ops(("2026-11-23T10:00", "Monday at 10:00"), ("2026-11-25T10:00", "Wednesday at 10:00"),
                               ("2026-11-27T10:00", "Friday at 10:00")))

    events, _state = await drive(_three_posts(), "Schedule all three next week: Monday, Wednesday and Friday at 10:00")

    assert reply(events) == (
        "Scheduled post 1 for Mon Nov 23, 10:00 on X.\n\n"
        "Scheduled post 2 for Wed Nov 25, 10:00 on X.\n\n"
        "Scheduled post 3 for Fri Nov 27, 10:00 on X."
    )


async def test_which_time_names_the_posts_still_without_one(monkeypatch, schedule_env):
    _gated_run_plan(monkeypatch)
    _planner(monkeypatch, _ops(("2026-11-24T10:00", "Tuesday at 10:00"), ("", ""),
                               ("2026-11-27T10:00", "Friday at 10:00")))

    events, _state = await drive(_three_posts(), "Schedule all three next week: Monday, Wednesday and Friday at 10:00")

    assert reply(events) == (
        'Which time for posts 1 and 2? Tell me the day and time, e.g. "tomorrow at 9:30".\n\n'
        "Scheduled post 3 for Fri Nov 27, 10:00 on X."
    )


async def test_which_time_names_the_posts_in_ukrainian(monkeypatch, schedule_env):
    _gated_run_plan(monkeypatch)
    monkeypatch.setattr(pw, "create_intent_router", agent_stub(
        "intent_router", {"intent": "SCHEDULE", "reply_language": "Ukrainian"}))
    message = "Заплануй усі три на наступний тиждень: понеділок, середа, п'ятниця о 10:00"
    _planner(monkeypatch, _ops(("2026-11-23T10:00", "понеділок о 10:00"), ("2026-11-25T10:00", "середа о 10:00"),
                               ("", "")))

    events, _state = await drive(_three_posts(), message)

    assert reply(events) == (
        "Пост 1 заплановано на пн 23 лист., 10:00 у X.\n\n"
        "Пост 2 заплановано на ср 25 лист., 10:00 у X.\n\n"
        "На який час поставити пост 3? Назвіть день і час, наприклад «завтра о 9:30»."
    )


async def test_more_posts_than_times_schedules_the_timed_ones_and_asks_for_the_rest(monkeypatch, schedule_env):
    """"Schedule all three: Monday and Wednesday at 10:00" — the planner
    contract gives post 3 an operation with no time, so posts 1 and 2 are scheduled and the
    reply asks only post 3's time, never "I couldn't tell what to do"."""
    _gated_run_plan(monkeypatch)
    _planner(monkeypatch, _ops(("2026-11-23T10:00", "Monday at 10:00"), ("2026-11-25T10:00", "Wednesday at 10:00"),
                               ("", "")))

    events, _state = await drive(_three_posts(), "Schedule all three: Monday and Wednesday at 10:00")

    assert reply(events) == (
        "Scheduled post 1 for Mon Nov 23, 10:00 on X.\n\n"
        "Scheduled post 2 for Wed Nov 25, 10:00 on X.\n\n"
        'Which time for post 3? Tell me the day and time, e.g. "tomorrow at 9:30".'
    )


async def test_a_planner_refusal_with_a_question_is_asked_not_the_generic_line(monkeypatch, schedule_env):
    """The QA walk's planner answered no operation, error_code "other" and its own question:
    the reply was "I couldn't tell what to do in your calendar"; now it is the question."""
    use, _ = schedule_env
    question = "There are three posts but only two times named. Which day and time for post 3?"
    _planner(monkeypatch, {"operations": [], "error_code": "other", "error": question})
    use([])

    events, _state = await drive(_three_posts(), "Schedule all three: Monday and Wednesday at 10:00")

    assert reply(events) == question


async def test_a_planner_refusal_is_put_in_the_reply_language(monkeypatch, schedule_env):
    from app.agents.graph import schedule_finalize

    use, _ = schedule_env
    monkeypatch.setattr(pw, "create_intent_router", agent_stub(
        "intent_router", {"intent": "SCHEDULE", "reply_language": "Ukrainian"}))
    question = "There are three posts but only two times named. Which day and time for post 3?"
    _planner(monkeypatch, {"operations": [], "error_code": "other", "error": question})
    use([])
    asked: list = []

    async def fake_localize(state, text, verbatim=None, model_written=False):
        asked.append((text, verbatim, model_written))
        return "На який день і час поставити пост 3?"
    monkeypatch.setattr(schedule_finalize, "localize_reply", fake_localize)

    events, _state = await drive(_three_posts(), "Заплануй усі три: понеділок і середа о 10:00")

    assert asked == [(question, None, True)]  # model-written: translated, into English too
    assert reply(events) == "На який день і час поставити пост 3?"


async def test_a_refusal_with_no_question_keeps_the_generic_line(monkeypatch, schedule_env):
    use, _ = schedule_env
    _planner(monkeypatch, {"operations": [], "error_code": "other", "error": ""})
    use([])

    events, _state = await drive(_seed(), "do the calendar thing")

    assert reply(events).startswith("I couldn't tell what to do in your calendar")
