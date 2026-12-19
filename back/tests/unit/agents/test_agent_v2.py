"""The Home chat reads and sets an account's posting times, its bio, writing profile
and posting language, and a post's repeat and Auto-plug. No DB, no model: the batch's typed fields, their
checks, the slot list code builds, the refusals said in the chat's words and the receipt lines."""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.agent_v2.account_settings_adapters import publish_changes, refusal_line
from app.agents.graph.agent_v2.actions import (
    AutoPlugAction, Batch, ManageAction, PostingTimesAction, RepeatAction, batch_schema,
)
from app.agents.graph.agent_v2.automation_adapters import (
    _Refused, plug_line, plug_refusal_line, repeat_refusal_line,
)
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.manage_finalize import _settings_text
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.schemas.session import SettingChange
from app.services.settings_changes import posting_times_line, posting_times_setting, slots_text

pytestmark = pytest.mark.unit

X = str(uuid.uuid4())
ACCOUNTS = [{"id": X, "platform": "x", "username": "me"}]
TOOL_NAMES = ("schedule_draft", "set_repeat", "duplicate_draft", "get_publish_status", "restore_draft",
              "set_default_account", "update_publish_settings", "finisher_text")


def _state(message: str, **extra) -> dict:
    return {"_user_id": str(uuid.uuid4()), CONNECTED_ACCOUNTS_KEY: ACCOUNTS, "_turn_message": message,
            "posts": [{"id": "p1", "post": "Coffee", "saved_draft_id": str(uuid.uuid4())}], **extra}


def _codes(message: str, *actions) -> list[tuple[str, str]]:
    return [(e["field"], e["code"]) for e in check_batch(_state(message), list(actions), [])]


def _body(weekly, source="user", enabled=True, finisher=None) -> dict:
    return {"label": "X @me", "slots": {"enabled": enabled, "source": source, "tz": "UTC",
                                        "weekly": [{"weekday": d, "time": t} for d, t in weekly]},
            "finisher": finisher or {"supported": True, "enabled": False, "text": "", "delay_seconds": None,
                                     "min_parts": 2}}


# --- the batch takes the new kinds --------------------------------------------------------------- #
def test_the_batch_takes_posting_times_repeat_and_auto_plug():
    batch = Batch.model_validate({"actions": [
        {"kind": "posting_times", "account": "@me", "add": [{"days": "weekdays", "time": "18:00"}], "on": True,
         "quote": "add 18:00 on weekdays"},
        {"kind": "repeat", "target": "1", "every": "week", "quote": "repeat post 1 every week"},
        {"kind": "auto_plug", "target": "1", "min_likes": 50, "reply": "Join the list", "within_hours": "24",
         "quote": "add an Auto-plug"},
        {"kind": "manage", "op": "set_instructions", "section": "bio", "text": "", "account": "@me",
         "settings_quote": "reset my bio"},
    ]})
    assert [type(a) for a in batch.actions] == [PostingTimesAction, RepeatAction, AutoPlugAction, ManageAction]
    assert batch.actions[2].within_hours == 24
    kinds = {opt["properties"]["kind"]["enum"][0] for opt in batch_schema()["items"]["anyOf"]}
    assert {"posting_times", "repeat", "auto_plug"} <= kinds


def test_each_change_has_something_to_change():
    said = "add 18:00 on weekdays and turn them on"
    ok = PostingTimesAction(kind="posting_times", add=[{"days": "weekdays", "time": "18:00"}], on=True)
    assert _codes(said, ok) == []
    assert _codes(said, PostingTimesAction(kind="posting_times")) == [("add", "needs_change")]
    bad = PostingTimesAction.model_validate({**ok.model_dump(), "add": [{"days": "mon", "time": "6pm"}]})
    assert _codes(said, bad) == [("add", "bad_time")]
    assert _codes(said, ok.model_copy(update={"account": X})) == []
    for words in ("@nobody", "@me", "me", "x"):  # only an id names an account
        assert _codes(said, ok.model_copy(update={"account": words})) == [("account", "unknown_account")], words

    repeat = RepeatAction(kind="repeat", target="1", every="week")
    assert _codes("repeat post 1 every week", repeat) == []
    assert _codes("repeat post 1 every week", repeat.model_copy(update={"target": "7"})) == [
        ("target", "unknown_ref")]
    plug = AutoPlugAction(kind="auto_plug", target="1")
    assert _codes("add an Auto-plug to post 1", plug) == [("min_likes", "needs_plug_change")]
    assert _codes("add an Auto-plug to post 1", plug.model_copy(update={"min_likes": 50})) == []

    # An account's page field may be given back to what Postory reads: an empty text is that ask.
    page = ManageAction(kind="manage", op="set_instructions", section="posting_language", text="", account=X)
    assert _codes("detect my language from my posts", page) == []
    section = page.model_copy(update={"section": "writer"})
    assert _codes("detect my language from my posts", section) == [("text", "needs_settings_text")]


# --- code builds the whole slot list from the saved one ------------------------------------------ #
def test_the_slot_list_is_the_saved_one_with_the_asked_times_added_or_taken_off():
    saved = _body([(0, "09:00"), (2, "09:00")], source="default")
    add = PostingTimesAction(kind="posting_times", add=[{"days": "weekdays", "time": "18:00"}], on=True, quote="q")
    changes = publish_changes(add, saved)
    assert changes["slots_enabled"] is True and changes["finisher_text"] is None
    assert changes["slots"] == sorted([{"weekday": 0, "time": "09:00"}, {"weekday": 2, "time": "09:00"}]
                                      + [{"weekday": d, "time": "18:00"} for d in range(5)],
                                      key=lambda s: (s["weekday"], s["time"]))
    off = publish_changes(PostingTimesAction(kind="posting_times", remove=[{"days": "mon", "time": "9:00"}],
                                             quote="q"), saved)
    assert off["slots"] == [{"weekday": 2, "time": "09:00"}]
    clear = publish_changes(PostingTimesAction(kind="posting_times", clear=True,
                                               add=[{"days": "weekend", "time": "10:30"}], quote="q"), saved)
    assert clear["slots"] == [{"weekday": 5, "time": "10:30"}, {"weekday": 6, "time": "10:30"}]
    assert publish_changes(PostingTimesAction(kind="posting_times", defaults=True, quote="q"), saved)["slots"] == []
    only_switch = publish_changes(PostingTimesAction(kind="posting_times", on=False, quote="q"), saved)
    assert "slots" not in only_switch and only_switch["slots_enabled"] is False
    finisher = publish_changes(PostingTimesAction(kind="posting_times", finisher_text="Follow me", finisher_on=True,
                                                  finisher_delay_minutes=5, quote="q"), saved)
    assert (finisher["finisher_text"], finisher["finisher_enabled"], finisher["finisher_delay_seconds"]) == (
        "Follow me", True, 300)


def test_the_times_are_said_plainly_and_the_line_says_what_changed():
    assert slots_text([{"weekday": d, "time": "09:00"} for d in range(5)] + [{"weekday": 5, "time": "10:00"}]) == \
        "Mon–Fri 09:00 · Sat 10:00"
    assert slots_text([{"weekday": d, "time": t} for d in range(7) for t in ("08:00", "18:00")]) == \
        "every day 08:00, 18:00"
    before = _body([(d, "09:00") for d in range(5)], source="default", enabled=False)
    after = _body([(d, t) for d in range(5) for t in ("09:00", "18:00")])
    setting = posting_times_setting(X, "X @me", before, after)
    assert SettingChange.model_validate(setting).what == "posting_times"
    assert setting["before_text"] == "Mon–Fri 09:00 (Postory's defaults) — off"
    assert setting["after_text"] == "Mon–Fri 09:00, 18:00 — on"
    line = posting_times_line(setting, "X @me")
    assert line == "Posting times for X @me: added Mon–Fri 18:00 and turned them on. Now: Mon–Fri 09:00, 18:00, on."
    verbatim: dict = {}
    text = _settings_text({"cards": [{"setting": setting}]}, verbatim)
    assert "added Mon–Fri 18:00" in text and "X @me" in verbatim.values()


def test_an_account_page_field_card_validates_and_its_line_is_plain():
    for section, after, said in (("bio", "Coffee nerd.", "Saved the bio for"),
                                 ("posting_language", "Ukrainian", "are written in Ukrainian now"),
                                 ("writing_profile", "", "is back to the one Postory builds")):
        setting = {"what": "instructions", "section": section, "connection_id": X, "account": "X @me",
                   "before_text": "", "after_text": after,
                   "after_fields": {"posting_language_source": "user"} if section == "posting_language" else {}}
        assert SettingChange.model_validate(setting).section == section
        assert said in _settings_text({"cards": [{"setting": setting}]}, {})


# --- refusals in the chat's words, naming only a step the server takes --------------------------- #
@pytest.mark.parametrize("hint,said", [
    ("schedule_then_repeat", "Schedule it first"),
    ("duplicate_then_repeat", "make a copy of it and schedule that"),
    ("poll_task_then_repeat", "once it's out"),
    ("account_choice_then_repeat", "tell me which account"),
])
def test_a_repeat_refusal_is_said_by_its_hint_never_a_tool_name(hint, said):
    line = repeat_refusal_line(_Refused("conflict", "schedule_draft queues it; then set the repeat.",
                                        {"hint_id": hint}), "post 1")
    assert line.startswith("Post 1") and said in line
    assert not any(name in line for name in TOOL_NAMES)


def test_an_account_gate_refusal_names_its_issues_and_the_reconnect_link():
    exc = _Refused("preflight_failed", "…call set_repeat again.", {
        "message_id": "account_gate_then_repeat", "account": "X @me", "reconnect_url": "https://postory.io/accounts",
        "issues": [{"code": "needs_reconnect", "message": "Reconnect this X account."}]})
    line = repeat_refusal_line(exc, "post 1")
    assert "can't be scheduled on X @me" in line and "Reconnect this X account." in line
    assert "https://postory.io/accounts" in line and "set_repeat" not in line


def test_plug_and_settings_refusals_are_plain():
    assert "would never run" in plug_refusal_line(_Refused("auto_plug_unavailable", "", {"reason": "already_sent"}),
                                                  "post 1")
    assert "takes 280" in plug_refusal_line(_Refused("auto_plug_reply_too_long", "", {
        "limit": 280, "count": 300, "handle": "me"}), "post 1")
    exc = _Refused("invalid_argument", "`finisher_text` is 600 characters", {"field": "finisher_text", "limit": 500,
                                                                             "count": 600})
    assert refusal_line(exc, "X @me") == "The finisher is 600 characters, and X @me takes 500."
    assert "has no finisher" in refusal_line(_Refused("capability_unsupported", "…"), "LinkedIn Me")


def test_the_plug_line_says_what_it_does_and_where_it_will_not_run():
    plug = {"min_likes": 50, "window_minutes": 1440, "reply": "Join the list", "repost": True,
            "accounts": [{"label": "X @me", "runs": True}, {"label": "LinkedIn Me", "runs": False}]}
    line = plug_line("post 1", plug)
    assert line == ("Auto-plug on post 1: once it gets 50 likes within 24 hours of going out, Postory replies "
                    "“Join the list” and reposts it. It won't run on LinkedIn Me.")
    assert plug_line("post 1", None) == "Post 1 has no Auto-plug now."


def test_the_plug_line_ends_once_after_a_reply_that_ends_its_own_sentence():
    line = plug_line("that post", {"min_likes": 50, "window_minutes": 1440, "reply": "Thanks for reading.",
                                   "repost": False, "accounts": []})
    assert line.endswith("replies “Thanks for reading.”")
