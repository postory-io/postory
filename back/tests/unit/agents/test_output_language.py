"""The account's posting language writes a new post unless the user asks for another.

Local: a Ukrainian-typed request for an English Bluesky account came back
Ukrainian — the planner set output_language "Ukrainian" quoting «…» (a verb), which
beat the account's language and stayed the chat's language. The planner now sees the
account's language; a language it sets that differs from the account's is confirmed by one
model check of the user's words (stubbed here: no model call in tests); the user may set the
language on the Writing profile card, and no read overwrites it.
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import account_language as al
from app.agents.graph.pipeline import language_check as lc
from app.agents.graph.pipeline.plan_language import account_language_line
from app.agents.graph.pipeline.schemas import PostPlan
from app.services.account_voice import apply_settings_update

pytestmark = pytest.mark.unit


def _state(posting_language="English", **extra):
    state = {
        "language": [], "_turn_message": "Напиши фановий пост про Чорну п'ятницю",
        "social_connection_id": "00000000-0000-0000-0000-000000000001",
        "_social_connection_data": {
            "posting_language": posting_language,
            "posting_language_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    state.update(extra)
    return state


def _plan(language=None, quote=""):
    return PostPlan(brief="b", output_language=language, output_language_quote=quote)


def test_planner_line_names_the_account_language():
    assert account_language_line(_state()).startswith("Account posting language: English")
    assert account_language_line(_state(posting_language="")) == ""
    assert account_language_line({"_social_connection_data": {"posting_language": "English"}}) == ""


@pytest.mark.parametrize("state_kw, plan_kw, expected", [
    ({}, {"language": "Ukrainian", "quote": "Напиши"}, "Ukrainian"),  # the case: checked
    ({}, {"language": "english"}, None),  # the account's own language: no call
    ({}, {}, None),  # nothing asked
    ({"posting_language": ""}, {"language": "Ukrainian"}, None),  # no account language known
    ({"language": [{"name": "German"}]}, {"language": "Ukrainian"}, None),  # session languages win anyway
    # Languages set: only one this message's words name, over them, checked each time.
    ({"language": [{"name": "German"}], lc.CHECKED_KEY: "Ukrainian"}, {"language": "Ukrainian", "quote": "Напиши"},
     "Ukrainian"),
    ({"language": [{"name": "German"}]}, {"language": "German", "quote": "Напиши"}, None),
    ({"language": [{"name": "German"}, {"name": "Polish"}]}, {"language": "German", "quote": "Напиши"}, "German"),
    ({"language": [{"name": "German"}]}, {"language": "Ukrainian", "quote": "an earlier message's"}, None),
    ({lc.CHECKED_KEY: "Ukrainian"}, {"language": "Ukrainian"}, None),  # asked before in this chat
    ({"_chat_output_language": "Ukrainian"}, {}, "Ukrainian"),  # a remembered language is checked too
])
def test_language_to_check(state_kw, plan_kw, expected):
    posting = state_kw.pop("posting_language", "English")
    assert lc.language_to_check(_state(posting, **state_kw), _plan(**plan_kw)) == expected


def _confirm(monkeypatch, state, plan, answer):
    calls = []

    async def fake(_state, language, quote, _earlier):
        calls.append((language, quote))
        return answer

    monkeypatch.setattr(lc, "asks_for_language", fake)
    asyncio.run(lc.confirm_output_language(state, plan, []))
    return calls


def test_not_asked_drops_the_plan_and_the_remembered_language(monkeypatch):
    state = _state(_chat_output_language="Ukrainian")
    plan = _plan("Ukrainian", "Напиши")
    assert _confirm(monkeypatch, state, plan, False) == [("Ukrainian", "Напиши")]
    assert plan.output_language is None and plan.output_language_quote == ""
    assert state["_chat_output_language"] is None
    assert lc.CHECKED_KEY not in state


def test_a_misread_quote_never_beats_the_languages_set(monkeypatch):
    """This message alone is read, and only the plan's language goes; asked, it is kept and never marked."""
    seen = []

    async def fake(state, language, quote, earlier):
        seen.append((state, earlier))
        return answer

    monkeypatch.setattr(lc, "asks_for_language", fake)
    for answer, kept in ((False, None), (True, "Ukrainian"), (None, "Ukrainian")):
        state = _state(language=[{"name": "German"}], _chat_output_language="Ukrainian")
        plan = _plan("Ukrainian", "Напиши")
        asyncio.run(lc.confirm_output_language(state, plan, ["in Ukrainian, please"]))
        assert plan.output_language == kept and lc.CHECKED_KEY not in state
        assert state["_chat_output_language"] == "Ukrainian"
        assert seen[-1] == ({"_turn_message": state["_turn_message"]}, [])


def test_asked_keeps_it_and_checks_once(monkeypatch):
    state = _state()
    plan = _plan("Ukrainian", "українською")
    assert len(_confirm(monkeypatch, state, plan, True)) == 1
    assert plan.output_language == "Ukrainian" and state[lc.CHECKED_KEY] == "Ukrainian"
    assert _confirm(monkeypatch, state, _plan("Ukrainian", "українською"), True) == []


def test_failed_check_keeps_the_plan(monkeypatch):
    plan = _plan("Ukrainian", "Напиши")
    _confirm(monkeypatch, _state(), plan, None)
    assert plan.output_language == "Ukrainian"


def test_a_language_the_user_set_is_never_due():
    data = {"posting_language": "Ukrainian", "posting_language_at": None, "posting_language_source": "user"}
    assert al.language_due(data) is False
    assert al.language_due({**data, "posting_language_source": None}) is True


def test_card_setting_and_reset():
    conn = SimpleNamespace(posting_language="English", posting_language_at=None, posting_language_source=None,
                           writer_instructions=None)
    apply_settings_update(conn, {"posting_language": " ukrainian ", "writer_instructions": "x"})
    assert (conn.posting_language, conn.posting_language_source) == ("Ukrainian", "user")
    assert conn.posting_language_at is not None and conn.writer_instructions == "x"
    apply_settings_update(conn, {"posting_language": None})
    assert (conn.posting_language, conn.posting_language_source, conn.posting_language_at) == (None, None, None)


def test_a_reset_never_wipes_a_language_read_from_the_posts():
    """qa: "Detect" on an account under MIN_POSTS wiped its read English with no read to follow."""
    conn = SimpleNamespace(posting_language="English", posting_language_at="read", posting_language_source=None)
    apply_settings_update(conn, {"posting_language": ""})
    assert (conn.posting_language, conn.posting_language_at, conn.posting_language_source) == ("English", "read", None)


def test_card_read_is_due_once_and_deduped():
    conn = SimpleNamespace(id="00000000-0000-0000-0000-0000000000aa", posting_language_at=None,
                           posting_language_source=None)
    assert al.card_read_due(conn, al.MIN_POSTS) and not al.card_read_due(conn, al.MIN_POSTS - 1)
    assert not al.card_read_due(SimpleNamespace(**{**vars(conn), "posting_language_source": "user"}), 50)
    al._CARD_READS.pop(conn.id, None)
    assert al.start_detection(conn.id) is True
    assert al.start_detection(conn.id) is False  # still running: not started again
    assert al.start_detection(conn.id, force=True) is True  # the user's Detect click always reads
    al._CARD_READS.pop(conn.id, None)
