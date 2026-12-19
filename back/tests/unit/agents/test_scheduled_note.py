"""A create turn that scheduled its post says so, and never "when you schedule".

"…" scheduled the post on both
accounts, yet the reply said "Written for Threads @a and Threads @b, as you asked — when you
schedule, it goes to each." (en and uk), and one uk translation dropped the "…"
line beside it — cached, so the twin chat lost it too. The pick's line now comes after the
placement and reads its results (``create_place``); a uk receipt line is pinned as a slot the
translator only carries.
"""

from __future__ import annotations

import asyncio

from app.agents.graph import reply_language
from app.agents.graph.pipeline import create_place as cp
from app.agents.graph.pipeline import destination_account as da
from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_limits import TURN_DESTINATION_KEY
from tests.support.fakes.graph import FakeCtx

X = "11111111-0000-0000-0000-000000000001"
TA = "11111111-0000-0000-0000-000000000002"
TB = "11111111-0000-0000-0000-000000000003"
ACCOUNTS = [{"id": X, "platform": "x", "username": "walk_x"},
            {"id": TA, "platform": "threads", "username": "anna"},
            {"id": TB, "platform": "threads", "username": "bob"}]
AT = "2030-11-22T09:00:00+00:00"
UK = {reply_language.TURN_LANGUAGE_KEY: "Ukrainian", reply_language.REPLY_LANGUAGE_KEY: "Ukrainian"}


def _state(message: str, plan, **extra) -> dict:
    state = {"_user_id": "11111111-0000-0000-0000-0000000000ff", "_turn_message": message, "_timezone": "Europe/Kyiv",
             CONNECTED_ACCOUNTS_KEY: [dict(a) for a in ACCOUNTS], TURN_DESTINATION_KEY: "threads",
             "social_connection_id": X, "social_connection_platform": "x", "social_connection_ids": [X],
             "_pending_post:p1": {"id": "p1", "post": "hi", "content_platform": "threads"},
             PENDING_CREATED_KEY: {"request": "x", "post_ids": ["p1"], "count": 1}, **extra}
    da.resolve_destination_account(state, plan=plan)
    da.apply_destination_account(state, "p1")
    return state


def _both(**extra) -> dict:
    from types import SimpleNamespace

    plan = SimpleNamespace(destination_accounts=[], destination_every_account=True,
                           destination_accounts_quote="on both my Threads accounts")
    return _state("Write a post about walks and schedule it on both my Threads accounts tomorrow at 11", plan, **extra)


def _bob() -> dict:
    from types import SimpleNamespace

    plan = SimpleNamespace(destination_accounts=[TB], destination_every_account=False,
                           destination_accounts_quote="on Threads @bob")
    return _state("Write a post about green tea and schedule it on Threads @bob tomorrow at 9", plan)


def _run(state: dict, results: list[dict], monkeypatch) -> dict:
    monkeypatch.setattr("app.services.studio_placement.resolve", lambda state, fields: {"kind": "schedule_at"})
    monkeypatch.setattr(cp, "_place", lambda user_id, state, posts, placement, verify=None: (results, {}, {}))
    state[cp.PLAN_ACTIONS_KEY] = {"placement": "schedule_at", "placement_schedule": True}
    return asyncio.run(cp.create_place_node(FakeCtx(state=state), {"created": 1, "notes": []})).output


SCHEDULED = [{"op": "place", "code": "scheduled", "ok": True, "session_post_id": "p1", "at": AT,
              "connection_ids": [TA, TB]}]


def test_a_scheduled_post_on_both_accounts_has_no_when_you_schedule(monkeypatch):
    summary = _run(_both(), SCHEDULED, monkeypatch)
    assert summary["notes"][0] == "Written for Threads @anna and Threads @bob, as you asked."
    assert any(n.startswith("Scheduled post") or n.startswith("Scheduled for") for n in summary["notes"])
    assert not any("when you schedule" in n for n in summary["notes"])


def test_a_scheduled_post_on_one_named_account_has_no_when_you_schedule(monkeypatch):
    summary = _run(_bob(), [{**SCHEDULED[0], "connection_ids": [TB]}], monkeypatch)
    assert summary["notes"][0] == "Written for your Threads account @bob."


def test_a_post_left_unscheduled_still_says_when_you_schedule(monkeypatch):
    summary = _run(_both(), [{"op": "place", "code": "draft_saved", "session_post_id": "p1"}], monkeypatch)
    assert summary["notes"][0].endswith("— when you schedule, it goes to each.")
    assert da.destination_notes(_bob(), 1) == ["Written for your Threads account @bob — when you schedule, it goes there."]


def test_the_uk_scheduled_line_is_pinned_and_survives_a_translator_that_drops_it(monkeypatch):
    state = _both(**UK)
    summary = _run(state, SCHEDULED, monkeypatch)
    (slot,) = summary["verbatim"]
    assert slot == "[[PLACED_A]]" and slot in summary["notes"]
    assert summary["verbatim"][slot].startswith("Пост 1 заплановано на") or summary["verbatim"][slot].startswith(
        "Заплановано на")
    message = "Wrote post 1.\n\n" + "\n\n".join(summary["notes"])

    class Translator:  # keeps the slot: the pinned line is filled in after
        async def complete_result(self, prompt, **kwargs):
            body = prompt.rsplit("Message:\n", 1)[1]
            return type("R", (), {"text": body.replace("Wrote post 1.", "Написано пост 1.").replace(
                "Written for", "Створено для").replace(", as you asked.", ", як ви й просили.")})()

    class Dropper:  # merges the receipt away: the English reply, receipt included, stays
        async def complete_result(self, prompt, **kwargs):
            return type("R", (), {"text": "Написано пост 1.\n\nСтворено для Threads @anna і Threads @bob."})()

    monkeypatch.setenv("REPLY_LANGUAGE_CACHE", "off")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Translator())
    out = asyncio.run(reply_language.localize_reply(state, message, verbatim=summary["verbatim"]))
    assert out.startswith("Написано пост 1.") and summary["verbatim"][slot] in out and "[[" not in out
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Dropper())
    out = asyncio.run(reply_language.localize_reply(state, message, verbatim=summary["verbatim"]))
    assert summary["verbatim"][slot] in out and "[[" not in out


def test_english_and_other_languages_pin_nothing():
    lines = cp.placement_lines({"_timezone": "Europe/Kyiv"}, SCHEDULED, pinned := {})
    assert pinned == {} and lines[0].startswith("Scheduled")
    many = [{**SCHEDULED[0], "board_n": n, "session_post_id": f"p{n}", "at": f"2030-11-{n:02d}T09:00:00+00:00"}
            for n in range(1, 29)]
    lines = cp.placement_lines({"_timezone": "Europe/Kyiv", **UK}, many, pinned := {})
    assert len(pinned) == 28 and lines[0] == "[[PLACED_A]]" and lines[26] == "[[PLACED_AA]]"
    assert all(reply_language._SLOT_RE.fullmatch(s) for s in pinned)
