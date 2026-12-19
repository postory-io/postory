"""Two defects outside agent v2.

1. Today's graph (a non-Home chat, a card's first turn) named an account by handle words: its manage planner
   copied a handle into ``ManageOperation.account`` and code matched it (``manage_settings._account``,
   ``op_accounts._picked_account``). The planner now copies the account's id from ACCOUNTS (which
   lists ids), code reads it only as an id, and anything else is an unknown account — the planner is refused
   with the ids listed and re-plans once; a second miss asks the user which account.
2. The turn clock fell back to UTC when a turn carried no timezone (an API caller) while the receipts used the
   profile's saved zone: a chat now takes the profile zone when the request has none.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from google.adk.events import Event

from app.agents.graph.pipeline import destination_account as da, manage
from app.agents.graph.pipeline.manage import manage_apply_node, unknown_account_feedback
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.graph.pipeline.manage_settings import _account
from app.agents.shared.state_helpers import format_local_datetime_for_agent
from app.services.calendar_timezone import saved_tz
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.agents.test_draft_saves import X, writes  # noqa: F401  (fixture import)
from tests.unit.agents.test_followups import BLUESKY, _save_state

THREADS = {"id": "th-1", "platform": "threads", "username": "me.threads"}
THREADS_2 = {"id": "th-2", "platform": "threads", "username": "work.threads"}


def _voice(account="", network=None):
    return ManageOperation(action="set_voice", voice_on=True, account=account, network=network)


# -- 1. an account only by its id -------------------------------------------------------------------------------

class TestSettingsAccount:
    def _state(self, chat="th-1"):
        return {"_connected_accounts": [X, THREADS, THREADS_2], "social_connection_id": chat}

    def test_an_id_stands(self):
        assert _account(self._state(), _voice("th-2")) == ("th-2", "")

    def test_a_handle_is_an_unknown_account_never_matched(self):
        for word in ("@work.threads", "work.threads", "threads", "Threads @work.threads"):
            account, ask = _account(self._state(), _voice(word))
            assert account is None and ask.startswith("Which account? You have"), word
            assert "@me.threads" in ask and "@work.threads" in ask

    def test_an_id_on_another_network_than_named_is_asked(self):
        account, ask = _account(self._state(), _voice("x-1", network="threads"))
        assert account is None and "@work.threads" in ask and "@me_on_x" not in ask

    def test_the_networks_one_account_and_the_chats_one_account_still_stand(self):
        assert _account(self._state(), _voice(network="x")) == ("x-1", "")
        assert _account(self._state(), _voice()) == ("th-1", "")
        account, ask = _account(self._state(), _voice(network="threads"))
        assert account is None and ask.startswith("Which account?")  # two there, none named


class TestPlannerFeedback:
    def test_the_accounts_block_and_the_feedback_list_ids(self):
        state = {"_connected_accounts": [X, THREADS]}
        plan = ManagePlan(operations=[_voice("@me.threads"), _voice("x-1")])
        feedback = unknown_account_feedback(state, plan)
        assert "'@me.threads'" in feedback and "'x-1'" not in feedback
        assert "x-1: X @me_on_x" in feedback and "th-1: Threads @me.threads" in feedback

    def test_no_feedback_when_every_account_is_an_id_or_none_are_known(self):
        assert unknown_account_feedback({"_connected_accounts": [X]}, ManagePlan(operations=[_voice("x-1")])) == ""
        assert unknown_account_feedback({"_connected_accounts": [X]}, ManagePlan(operations=[_voice()])) == ""
        assert unknown_account_feedback({"_connected_accounts": []}, ManagePlan(operations=[_voice("@x")])) == ""


def _save(account="", network=None, quote=""):
    return ManageOperation(action="save_to_drafts", post_id="p1", account=account, network=network,
                           network_quote=quote)


@pytest.fixture
def payload(monkeypatch):
    async def fake_context(ctx, node_input):
        return Event(output="PLANNER INPUT")

    monkeypatch.setattr(manage, "manage_context", fake_context)


@pytest.mark.usefixtures("fake_redis", "payload")
class TestReplanByIdOnce:
    async def test_a_handle_replans_once_and_the_id_it_gives_saves_there(self, writes):
        state = _save_state("save it to drafts for @me_on_x", accounts=[X, BLUESKY])
        state["_user_id"] = str(uuid.uuid4())
        ctx = FakeCtx(state, responses=[ManagePlan(operations=[_save("x-1")])])
        summary = (await manage_apply_node(ctx, ManagePlan(operations=[_save("@me_on_x")]))).output
        (call,) = ctx.run_calls
        sent = str(call)
        assert "PLANNER INPUT" in sent and "NOT AN ID ('@me_on_x')" in sent and "x-1: X @me_on_x" in sent
        (row,) = writes
        assert row["social_connection_id"] == "x-1" and summary["done"] == 1

    async def test_a_second_miss_asks_the_user_and_saves_nothing(self, writes):
        state = _save_state("save it to drafts for @me_on_x", accounts=[X, BLUESKY])
        state["_user_id"] = str(uuid.uuid4())
        ctx = FakeCtx(state, responses=[ManagePlan(operations=[_save("me_on_x")])])
        summary = (await manage_apply_node(ctx, ManagePlan(operations=[_save("@me_on_x")]))).output
        assert len(ctx.run_calls) == 1 and writes == []
        assert summary["done"] == 0 and "couldn't tell which account" in summary["asks"][0]

    async def test_an_id_plan_never_replans(self, writes):
        state = _save_state("save it to drafts for @me_on_x", accounts=[X, BLUESKY])
        state["_user_id"] = str(uuid.uuid4())
        ctx = FakeCtx(state, responses=[AssertionError("no re-plan")])
        await manage_apply_node(ctx, ManagePlan(operations=[_save("x-1")]))
        assert ctx.run_calls == [] and writes[0]["social_connection_id"] == "x-1"

    async def test_a_v2_action_is_never_replanned(self, writes):
        from app.agents.shared.constants import NO_REPLAN_KEY

        state = _save_state("save it to drafts", accounts=[X, BLUESKY])
        state.update({"_user_id": str(uuid.uuid4()), NO_REPLAN_KEY: True})
        ctx = FakeCtx(state, responses=[AssertionError("no re-plan")])
        summary = (await manage_apply_node(ctx, ManagePlan(operations=[_save("@me_on_x")]))).output
        assert ctx.run_calls == [] and writes == [] and summary["asks"]


# -- 2a. the create planner's accounts --------------------------------------------------------------------------

SAME_X = {"id": "11111111-0000-0000-0000-00000000000a", "platform": "x", "username": "same"}
SAME_T = {"id": "11111111-0000-0000-0000-00000000000b", "platform": "threads", "username": "same"}
OTHER_T = {"id": "11111111-0000-0000-0000-00000000000c", "platform": "threads", "username": "other"}
FOREIGN = "99999999-0000-0000-0000-000000000009"
QUOTE = "for Threads @same"


def _create_state(network="threads", message=f"Write a post about tea {QUOTE}", also=()):
    from app.agents.tools.post_limits import TURN_ALSO_KEY, TURN_DESTINATION_KEY

    return {"_turn_message": message, "_connected_accounts": [dict(a) for a in (SAME_X, SAME_T, OTHER_T)],
            TURN_DESTINATION_KEY: network, TURN_ALSO_KEY: list(also), "social_connection_id": SAME_X["id"],
            "social_connection_platform": "x", "social_connection_ids": [SAME_X["id"]],
            "_pending_post:p1": {"id": "p1", "post": "hi"}}


def _create_plan(ids=(), unknown=(), quote=QUOTE, **extra):
    from app.agents.graph.pipeline.schemas import PostPlan

    return PostPlan(brief="tea", destination_accounts=list(ids), destination_unknown_accounts=list(unknown),
                    destination_accounts_quote=quote, **extra)


@pytest.fixture
def no_context(monkeypatch):
    monkeypatch.setattr(da, "_load_context", lambda state, account_id: {})


def _on(state, plan):
    pick = da.resolve_destination_account(state, plan=plan)
    da.apply_destination_account(state, "p1")
    return pick, state["_pending_post:p1"].get("social_connection_id"), da.destination_notes(state, 1)


@pytest.mark.usefixtures("no_context")
class TestCreateAccounts:
    def test_an_id_picks_exactly_its_account_of_two_with_one_handle(self):
        _, on, notes = _on(_create_state(), _create_plan([SAME_T["id"]]))
        assert on == SAME_T["id"] and notes[0].startswith("Written for your Threads account @same")

    def test_with_no_network_named_the_id_sets_it_where_a_handle_took_both(self):
        state = _create_state(None, "Write a post about tea for @same")
        pick, on, _ = _on(state, _create_plan([SAME_X["id"]], quote="for @same"))
        assert on == SAME_X["id"] and pick["platform"] == "x" and not pick.get("also")

    @pytest.mark.parametrize("value", ["same", "@same", "threads", "Threads @same", FOREIGN])
    def test_a_handle_a_network_word_or_a_foreign_id_picks_none_and_is_asked(self, value):
        _, on, notes = _on(_create_state(), _create_plan([value]))
        assert on is None and notes == [
            "I couldn't tell which of your Threads accounts you meant, so the post is on no account yet — pick one in "
            "Edit & Schedule on the post's card, or name it (Threads @same, Threads @other)."]

    def test_a_name_not_theirs_is_said_and_nothing_substituted(self):
        state = _create_state(message="Write a post about tea for Threads @carol")
        _, on, notes = _on(state, _create_plan(unknown=["@carol"], quote="for Threads @carol"))
        assert on is None and notes[0].startswith("I couldn't match @carol to any of your connected Threads accounts")
        assert "Threads @same, Threads @other" in notes[0] and "X @same" not in notes[0]

    def test_the_unknown_line_holds_for_a_name_that_is_theirs_after_all(self):
        """The line compares no names, so it never says a name is not theirs; no word picks an account either."""
        _, on, notes = _on(_create_state(), _create_plan(unknown=["same"]))
        assert on is None and "isn't" not in notes[0]
        assert notes[0].startswith("I couldn't match @same to any of your connected Threads accounts, so the post")
        # The X account's id for "Threads @same": never posted to X, never "@same isn't yours" on Threads.
        _, on, notes = _on(_create_state(), _create_plan([SAME_X["id"]]))
        assert on is None and "isn't" not in notes[0]

    def test_a_wrong_value_beside_a_named_account_keeps_that_one_and_is_asked(self):
        message = "Write a post about tea for Threads @other and @same"
        _, on, notes = _on(_create_state(message=message),
                           _create_plan([OTHER_T["id"], "same"], quote="for Threads @other and @same"))
        assert on == OTHER_T["id"] and "couldn't tell which other of your accounts" in notes[-1]

    # "for Threads @nobody123" planned unknown=["nobody123"] with no quote; the quote gate dropped it and
    # the post went on the user's one Threads account. An account named unquoted never falls back onto another.
    @pytest.mark.parametrize("quote", ["", "not their words"])
    def test_an_unknown_name_unquoted_is_said_and_never_the_networks_one_account(self, quote):
        state = _create_state(message="Write a post about tea for Threads @nobody123")
        state["_connected_accounts"] = [dict(SAME_X), dict(SAME_T)]  # one Threads account
        pick, on, notes = _on(state, _create_plan(unknown=["nobody123"], quote=quote))
        assert pick["status"] == da.UNKNOWN and on is None
        assert notes[0].startswith("I couldn't match @nobody123 to any of your connected Threads accounts")

    @pytest.mark.parametrize("quote", ["", "not their words"])
    def test_an_id_unquoted_is_asked_never_picked_nor_replaced_by_the_chats(self, quote):
        state = _create_state("x", "Write a post about tea for X @same")  # the chat is on X @same
        state["_connected_accounts"] = [dict(SAME_X), {**OTHER_T, "platform": "x"}]
        _, on, notes = _on(state, _create_plan([OTHER_T["id"]], quote=quote))
        assert on is None and notes[0].startswith("I couldn't tell which of your X accounts you meant, so the post")

    def test_every_account_unquoted_is_as_before(self):
        pick, _, _ = _on(_create_state(), _create_plan(quote="", destination_every_account=True))
        assert pick["status"] == da.SEVERAL

    def test_nothing_named_is_the_chats_account_as_usual(self):
        state = _create_state(None, "Write a post about tea")
        assert da.requested_accounts(state, _create_plan(quote=""), []) == ({}, {}, [])
        assert da.resolve_destination_account(state, plan=_create_plan(quote="")) is None

    def test_a_buttons_turn_reads_no_unquoted_account(self):
        """Recreate's message is its label: no words of the user's to quote, the posts keep their accounts."""
        from app.agents.shared.constants import TURN_INTENT_KEY

        state = {**_create_state(message="Recreate"), TURN_INTENT_KEY: "recreate"}
        plan = _create_plan([SAME_T["id"]], quote="")
        assert da.requested_accounts(state, plan, ["threads"]) == ({}, {}, [])
        assert da.account_feedback(state, plan) == ""

    def test_an_unread_list_is_never_a_guess(self, monkeypatch):
        monkeypatch.setattr(da, "connected_accounts", lambda state: [])
        state = {**_create_state(), "_connected_accounts": None}
        assert da.requested_accounts(state, _create_plan(["same"]), ["threads"]) == ({}, {}, [])
        assert da.account_feedback(state, _create_plan(["same"])) == ""


class TestCreateReplan:
    def _plan(self, *ids, **extra):
        return _create_plan(ids, destination_platform="threads", destination_quote="for Threads", **extra)

    async def _run(self, again, plan, **state):
        from app.agents.graph.pipeline import planner

        ctx = FakeCtx({**_create_state(), **state}, responses=[again])
        planner.remember_planner_input("inv-1", "PAYLOAD")
        await planner.replan_accounts_once(ctx, ctx.state, plan)
        assert planner._PLANNER_INPUTS.get("inv-1") == "PAYLOAD"  # kept for the missing ideas' retry
        planner.forget_planner_input("inv-1")
        return ctx.run_calls

    async def test_a_handle_is_planned_once_more_and_only_its_account_fields_are_read(self):
        plan = self._plan("same")
        (call,) = await self._run(self._plan(SAME_T["id"], count=5), plan)
        sent = call["node_input"]
        assert sent.startswith("PAYLOAD") and "'same': no id of theirs" in sent
        assert f"{SAME_T['id']}: Threads @same" in sent and f"{SAME_X['id']}: X @same" in sent
        assert plan.destination_accounts == [SAME_T["id"]] and plan.count != 5

    async def test_an_id_off_the_named_network_is_planned_once_more(self):
        plan = self._plan(SAME_X["id"])
        (call,) = await self._run(self._plan(SAME_T["id"]), plan)
        assert "X @same: not on the networks you named (threads)" in call["node_input"]
        assert plan.destination_accounts == [SAME_T["id"]]

    @pytest.mark.parametrize("again", [RuntimeError("provider down"), "drops it"])
    async def test_a_retry_that_fails_or_drops_the_account_leaves_it_to_be_asked(self, again):
        plan = self._plan("same")
        await self._run(self._plan(quote="") if again == "drops it" else again, plan)
        assert plan.destination_accounts == ["same"]

    def _nobody(self, quote=""):
        return _create_plan(unknown=["nobody123"], quote=quote, destination_platform="threads",
                            destination_quote="for Threads")

    NOBODY = "Write a post about tea for Threads @nobody123"

    async def test_an_unknown_account_unquoted_is_planned_once_more_and_quoted_is_said(self, no_context):
        plan = self._nobody()
        (call,) = await self._run(self._nobody("for Threads @nobody123"), plan, _turn_message=self.NOBODY)
        assert "destination_accounts_quote is empty or not the user's words" in call["node_input"]
        assert plan.destination_accounts_quote == "for Threads @nobody123"
        state = _create_state(message=self.NOBODY)
        _, on, notes = _on(state, plan)
        assert on is None and "couldn't match @nobody123" in notes[0]

    @pytest.mark.parametrize("again", [RuntimeError("provider down"), "same again", "every, unquoted"])
    async def test_a_retry_that_fails_or_stays_unquoted_puts_the_post_on_no_account(self, again, no_context):
        plan = self._nobody()
        answer = {"same again": self._nobody(), "every, unquoted": _create_plan(
            quote="", destination_every_account=True)}.get(again, again) if isinstance(again, str) else again
        assert len(await self._run(answer, plan, _turn_message=self.NOBODY)) == 1
        _, on, notes = _on(_create_state(message=self.NOBODY), plan)
        assert on is None and "couldn't match @nobody123" in notes[0]

    async def test_an_id_unquoted_is_planned_once_more_and_quoted_picks_it(self, no_context):
        plan = self._plan(SAME_T["id"], quote="")
        assert len(await self._run(self._plan(SAME_T["id"]), plan)) == 1
        _, on, _ = _on(_create_state(), plan)
        assert on == SAME_T["id"]

    async def test_a_retry_that_clears_an_unquoted_account_is_taken_and_keeps_the_plans_networks(self, no_context):
        plan = self._plan(SAME_T["id"], quote="")
        await self._run(_create_plan(quote=""), plan, _turn_message="Write a post about tea for Threads")
        assert plan.destination_accounts == [] and plan.destination_platform == "threads"
        state = _create_state(None, "Write a post about tea")  # named none: the chat's account as usual
        assert da.resolve_destination_account(state, plan=plan) is None

    async def test_nothing_named_is_never_replanned(self):
        assert await self._run(AssertionError(), self._plan(quote="")) == []

    async def test_a_right_id_and_a_v2_action_are_never_replanned(self):
        from app.agents.shared.constants import NO_REPLAN_KEY

        assert await self._run(AssertionError(), self._plan(SAME_T["id"])) == []
        assert await self._run(AssertionError(), self._nobody(), **{NO_REPLAN_KEY: True}) == []
        assert await self._run(AssertionError(), self._plan("same"), **{NO_REPLAN_KEY: True}) == []


# -- 2b. get_replies_to_answer's channel --------------------------------------------------------------------------

class TestReplyChannel:
    @pytest.mark.db
    def test_only_an_id_names_a_channel(self, db):
        from app.agents.tools.reply_tools import _channels
        from tests.factories import make_user
        from tests.factories.connections import make_connection

        user, other = make_user(db), make_user(db)
        x = make_connection(db, user, platform="x", platform_username="same")
        threads = make_connection(db, user, platform="threads", platform_username="same")
        foreign = make_connection(db, other, platform="x", platform_username="theirs")
        db.commit()

        def read(channel):
            return [c["id"] for c in _channels(str(user.id), [str(x.id)], channel)]

        assert read(str(threads.id)) == [str(threads.id)] and read("") == [str(x.id)]
        assert set(read("all")) == {str(x.id), str(threads.id)}
        for word in ("same", "@same", "threads", "Threads", str(foreign.id)):
            assert read(word) == [], word

    async def test_a_word_is_refused_with_the_accounts_by_id(self, monkeypatch):
        from app.agents.tools import reply_tools

        monkeypatch.setattr(reply_tools.account_data, "studio_caller",
                            lambda state, refresh: SimpleNamespace(user_id="u-1"))
        monkeypatch.setattr(reply_tools, "_channels", lambda *_a: [])
        ctx = SimpleNamespace(state=_create_state())
        out = await reply_tools.get_replies_to_answer(ctx, channel="@same")
        assert out["error"] == "unknown_account" and f"Threads @same (id {SAME_T['id']})" in out["accounts"]
        assert (await reply_tools.get_replies_to_answer(ctx, channel=SAME_T["id"]))["error"] == "no_channel"


# -- 2. the profile's zone when the turn carries none ---------------------------------------------------------

def test_saved_tz_is_the_profiles_known_zone_or_none():
    assert saved_tz(SimpleNamespace(calendar_preferences={"tz": "Europe/Warsaw"})) == "Europe/Warsaw"
    assert saved_tz(SimpleNamespace(calendar_preferences={"tz": "Mars/Base"})) is None
    assert saved_tz(SimpleNamespace(calendar_preferences={})) is None
    assert saved_tz(SimpleNamespace(calendar_preferences=None)) is None


@pytest.mark.db
class TestTurnZone:
    def _user(self, db, tz="Europe/Warsaw"):
        from tests.factories import make_user

        user = make_user(db)
        user.calendar_preferences = {"tz": tz} if tz else {}
        db.flush()
        return user

    def _created(self, db, user, timezone=None):
        from app.schemas.session import CreateSessionRequest
        from app.services.sessions.create import build_initial_state

        return build_initial_state(db, CreateSessionRequest(message="hi", timezone=timezone), user, "sid")

    def _turn(self, db, user, state, timezone=None):
        from app.schemas.session import SendMessageRequest
        from app.services.sessions.chat import build_turn_state_delta

        return build_turn_state_delta(db, user, "sid", SimpleNamespace(state=state),
                                      SendMessageRequest(message="what time is it", timezone=timezone))

    def test_a_chat_created_with_no_zone_takes_the_profiles(self, db):
        state = self._created(db, self._user(db))
        assert state["_timezone"] == "Europe/Warsaw"
        assert format_local_datetime_for_agent(state).endswith("(Europe/Warsaw)")

    def test_the_requests_zone_wins(self, db):
        user = self._user(db)
        assert self._created(db, user, "America/New_York")["_timezone"] == "America/New_York"
        assert self._turn(db, user, {}, "America/New_York")["_timezone"] == "America/New_York"

    def test_a_turn_with_no_zone_takes_the_profiles(self, db):
        user = self._user(db)
        assert self._turn(db, user, {"_timezone": None})["_timezone"] == "Europe/Warsaw"

    def test_no_zone_saved_keeps_the_chats_own(self, db):
        user = self._user(db, tz=None)
        assert self._created(db, user)["_timezone"] is None
        assert "_timezone" not in self._turn(db, user, {"_timezone": "Asia/Tokyo"})
