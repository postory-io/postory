"""On the database: the chat's posting times, account page fields, repeat and
Auto-plug run the MCP operations' own bodies as the user's own chat, and the settings' cards undo exactly.
No model call: ``_said`` (the reply's language) is the text itself."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import automation_adapters as aa
from app.agents.graph.agent_v2.account_settings_adapters import _posting_times
from app.agents.graph.agent_v2.actions import AutoPlugAction, PostingTimesAction, RepeatAction
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.account_data import chat_caller
from app.models.post import Post
from app.services import settings_changes as changes
from app.services.post_plan import load_prefs
from tests.factories import make_credit_purchase, make_post, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


@pytest.fixture
def me(db, monkeypatch):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()

    async def said(state, text, *a, **k):
        return text

    monkeypatch.setattr(aa, "_said", said)
    state = {"_user_id": str(user.id), "_timezone": "UTC",
             CONNECTED_ACCOUNTS_KEY: [{"id": str(x.id), "platform": "x", "username": "me"}],
             "social_connection_id": str(x.id), "social_connection_platform": "x"}
    return SimpleNamespace(user=user, x=x, state=state)


def _results(gen) -> list:
    async def run():
        return [item async for item in gen]
    return asyncio.run(run())


def test_posting_times_are_added_switched_on_and_undone_exactly(db, me):
    action = PostingTimesAction(kind="posting_times", add=[{"days": "weekdays", "time": "18:00"}], on=True,
                                quote="add 18:00 on weekdays and turn them on")
    setting, refusal = _posting_times(chat_caller(me.state), str(me.x.id), action)
    assert refusal == "" and setting["what"] == "posting_times"
    db.expire_all()
    prefs = load_prefs(db, me.x.id)
    assert prefs.slots_enabled is True
    assert {(s["weekday"], s["time"]) for s in prefs.slots} >= {(d, "18:00") for d in range(5)}
    assert setting["before_value"]["source"] != "user" and setting["after_value"]["source"] == "user"

    # The same ask again changes nothing and says so.
    again, said = _posting_times(chat_caller(me.state), str(me.x.id), action)
    assert again is None and "like that already" in said

    log = [{"ts": 1.0, "cards": [{"kind": "settings_change", "offer_id": "o1", "setting": setting}]}]
    changes.undo_in_log(db, me.user, log, "o1")
    db.expire_all()
    prefs = load_prefs(db, me.x.id)
    assert prefs.slots == [] and prefs.slots_enabled == setting["before_value"]["enabled"]


def test_a_posting_times_undo_never_overwrites_a_change_made_since(db, me):
    action = PostingTimesAction(kind="posting_times", on=False, quote="turn my posting times off")
    setting, _ = _posting_times(chat_caller(me.state), str(me.x.id), action)
    changes_on = PostingTimesAction(kind="posting_times", on=True, quote="turn them on")
    _posting_times(chat_caller(me.state), str(me.x.id), changes_on)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, me.user, setting)
    assert refused.value.code == "changed"


def test_a_finisher_on_a_network_with_none_is_refused_in_plain_words(db, me):
    from tests.factories import make_linkedin_connection

    linkedin = make_linkedin_connection(db, me.user)
    db.commit()
    action = PostingTimesAction(kind="posting_times", finisher_text="Follow me", finisher_on=True, quote="q")
    setting, refusal = _posting_times(chat_caller(me.state), str(linkedin.id), action)
    assert setting is None and "has no finisher" in refusal
    assert load_prefs(db, linkedin.id) is None


@pytest.mark.parametrize("section,text,column,value", [
    ("bio", "Coffee nerd in Kyiv.", "bio_override", "Coffee nerd in Kyiv."),
    ("writing_profile", "Short, dry, no emoji.", "voice_profile_override", "Short, dry, no emoji."),
    ("posting_language", "ukrainian", "posting_language", "Ukrainian"),
])
def test_an_account_page_field_is_saved_as_the_page_saves_it_and_undone_exactly(db, me, section, text, column,
                                                                                    value):
    before = {name: getattr(me.x, name) for name in changes.PAGE_COLUMNS[section]}
    setting = changes.account_page_change(db, me.user, me.x.id, section, text)
    db.refresh(me.x)
    assert getattr(me.x, column) == value and setting["after_text"] == value
    with pytest.raises(changes.SettingRefused) as same:
        changes.account_page_change(db, me.user, me.x.id, section, text)
    assert same.value.code == "unchanged"
    changes.undo(db, me.user, setting)
    db.refresh(me.x)
    assert {name: getattr(me.x, name) for name in changes.PAGE_COLUMNS[section]} == before


def test_a_page_field_undo_never_overwrites_an_edit_made_since(db, me):
    setting = changes.account_page_change(db, me.user, me.x.id, "bio", "First.")
    me.x.bio_override = "Edited on the page."
    db.commit()
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, me.user, setting)
    assert refused.value.code == "changed"


def _scheduled(db, me) -> Post:
    post = make_post(db, me.user, social_connection_id=me.x.id, content="Weekly tip", status="scheduled")
    make_scheduled_post(db, me.user, post, me.x, scheduled_at=datetime.now(timezone.utc) + timedelta(hours=2))
    db.commit()
    return post


def test_a_board_post_repeats_from_its_saved_draft_and_stops(db, me, fake_redis):
    post = _scheduled(db, me)
    ctx = SimpleNamespace(state={**me.state, "posts": [{"id": "b1", "post": "Weekly tip",
                                                         "saved_draft_id": str(post.id)}]}, invocation_id="i")
    [result] = _results(aa.run_repeat(ctx, RepeatAction(kind="repeat", target="1", every="week", quote="q"), {}))
    assert result.ok and result.text.startswith("Post 1 repeats every week now")
    db.expire_all()
    assert db.get(Post, post.id).repeat_interval == "1w" and "paused" not in result.text
    waiting = make_post(db, me.user, social_connection_id=me.x.id, status="draft", repeat_source_id=post.id,
                        repeat_occurrence_at=datetime.now(timezone.utc) + timedelta(days=1))
    db.commit()
    [paused] = _results(aa.run_repeat(ctx, RepeatAction(kind="repeat", target="1", every="week", quote="q"), {}))
    assert paused.ok and "It's paused now" in paused.text and "the next one" not in paused.text
    db.delete(db.get(Post, waiting.id))
    db.commit()
    [stop] = _results(aa.run_repeat(ctx, RepeatAction(kind="repeat", target="1", every="stop", quote="q"), {}))
    assert stop.ok and "doesn't repeat any more" in stop.text
    db.expire_all()
    assert db.get(Post, post.id).repeat_interval is None


def test_a_post_not_scheduled_is_told_to_schedule_it_first(db, me, fake_redis):
    draft = make_post(db, me.user, social_connection_id=me.x.id)
    db.commit()
    ctx = SimpleNamespace(state={**me.state, "posts": [{"id": "b1", "post": "x", "saved_draft_id": str(draft.id)},
                                                       {"id": "b2", "post": "never saved"}]}, invocation_id="i")
    action = RepeatAction(kind="repeat", target="1", every="day", quote="q")
    [result] = _results(aa.run_repeat(ctx, action, {}))
    assert not result.ok and "Schedule it first" in result.text and "schedule_draft" not in result.text
    [unsaved] = _results(aa.run_repeat(ctx, action.model_copy(update={"target": "2"}), {}))
    assert unsaved.code == "not_saved" and unsaved.text.startswith("Post 2 isn't scheduled yet")


def test_an_auto_plug_is_set_on_the_named_post_alone_changed_and_removed(db, me, fake_redis):
    named = make_post(db, me.user, social_connection_id=me.x.id)
    other = make_post(db, me.user, social_connection_id=me.x.id)
    db.commit()
    ctx = SimpleNamespace(state={**me.state, "posts": [{"id": "b1", "post": "x", "saved_draft_id": str(named.id)},
                                                       {"id": "b2", "post": "y", "saved_draft_id": str(other.id)}]},
                          invocation_id="i")
    set_it = AutoPlugAction(kind="auto_plug", target="1", min_likes=50, reply="Join my list", quote="q")
    [result] = _results(aa.run_auto_plug(ctx, set_it, {}))
    assert result.ok and "once it gets 50 likes" in result.text and "Join my list" in result.text
    db.expire_all()
    assert (db.get(Post, named.id).plug_min_likes, db.get(Post, other.id).plug_min_likes) == (50, None)
    [changed] = _results(aa.run_auto_plug(ctx, AutoPlugAction(kind="auto_plug", target="1", within_hours=6,
                                                              quote="q"), {}))
    assert changed.ok and "within 6 hours" in changed.text
    [removed] = _results(aa.run_auto_plug(ctx, AutoPlugAction(kind="auto_plug", target="1", min_likes=0,
                                                              quote="q"), {}))
    assert removed.ok and removed.text == "Post 1 has no Auto-plug now."
    db.expire_all()
    assert db.get(Post, named.id).plug_min_likes is None
