"""A create turn's schedule is never silently lost.

1. "Write one short post for my Threads account about our cupping session and schedule it
   for tomorrow at 9:00" → a facts question → the answer: the post was written, the schedule
   gone — the placement quote was the asked request's words, checked against the answer only.
   The placement quotes now count the request the question answered (``ASKED_REQUEST_KEY``),
   and a word in an inflected form, in order (``time_words_this_turn``, A1b).
2. Whatever is still dropped is said: written, not scheduled, and how to schedule it.
"""

from __future__ import annotations

import asyncio

from app.agents.graph.pipeline.create_place import dropped_placement_lines
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY
from app.services.studio_placement import resolve

ASKED = "Write one short post for my Threads account about our Saturday cupping session and schedule it for tomorrow at 9:00"
ANSWER = "We taste three Ethiopian coffees, it is free, and everyone is welcome next Saturday at 11."
FIELDS = {"placement": "schedule_at", "placement_quote": "schedule it for tomorrow at 9:00",
          "placement_at": "2030-11-22T09:00", "placement_at_quote": "tomorrow at 9:00"}


def _state(message: str, asked: str = "") -> dict:
    return {"_turn_message": message, "_timezone": "Europe/Kyiv", "posts": [], ASKED_REQUEST_KEY: asked}


def test_the_asked_requests_schedule_carries_over_its_answer():
    got = resolve(_state(ANSWER, ASKED), FIELDS)
    assert got["kind"] == "schedule_at" and got["source"] == "plan" and got["at"] is not None
    assert resolve(_state(ANSWER), FIELDS) is None  # no question asked: the answer alone does not hold it


def test_an_inflected_or_gapped_quote_is_still_the_users():
    msg = "Напиши пост про ранкові прогулянки і заплануй його на обидва мої акаунти Threads на завтра об 11"
    fields = {"placement": "schedule_at", "placement_quote": "заплануй на обидва акаунти Threads на завтра об 11",
              "placement_at": "2030-11-22T11:00", "placement_at_quote": "на завтра об 11"}
    assert resolve(_state(msg), fields)["source"] == "plan"
    assert resolve(_state(msg), {**fields, "placement_quote": "заплануй його на понеділок"}) is None


def test_a_dropped_schedule_is_said_en_and_uk(monkeypatch):
    from app.agents.graph import reply_language
    from app.agents.shared.constants import UI_LOCALE_KEY

    msg = "Write a post about tea and schedule it for tomorrow at 9"
    placement = resolve(_state(msg), {**FIELDS, "placement_quote": "post it on Friday"})
    (line,) = dropped_placement_lines(FIELDS, placement, 1)
    assert line == ('It is on the board, not scheduled yet. Tell me when to post it — '
                    '"schedule it tomorrow at 9" or "publish it now".')
    assert dropped_placement_lines({**FIELDS, "placement": "free_slots"}, None, 3)[0].startswith(
        "They are on the board, not in your calendar yet")
    assert dropped_placement_lines(FIELDS, {"source": "plan"}, 1) == []
    assert dropped_placement_lines({}, None, 1) == []

    class Translator:
        async def complete_result(self, prompt, **kwargs):
            body = prompt.rsplit("Message:\n", 1)[1]
            return type("R", (), {"text": body.replace("It is on the board, not scheduled yet", "Пост на дошці, ще не заплановано")})()

    monkeypatch.setenv("REPLY_LANGUAGE_CACHE", "off")
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: Translator())
    uk = asyncio.run(reply_language.localize_reply(
        {UI_LOCALE_KEY: "uk", reply_language.REPLY_LANGUAGE_KEY: "Ukrainian"}, line))
    assert uk.startswith("Пост на дошці, ще не заплановано")


def test_placement_dates_follow_the_reply_language():
    """Uk create replies said "…" — the English
    line's date survived the translation. The date is written in the reply language."""
    from app.agents.graph.pipeline.create_place import placement_lines
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY

    at = "2030-11-22T09:00:00+00:00"
    results = [{"op": "place", "code": "scheduled", "ok": True, "board_n": 1, "at": at, "connection_ids": []},
               {"op": "place", "code": "draft_saved", "board_n": 2, "at": at, "params": {"slot": True}}]
    en = placement_lines({"_timezone": "Europe/Kyiv"}, results)
    assert en[0].startswith("Placed 1 draft in your free slots: Fri Nov 22") and en[1].startswith(
        "Scheduled post 1 for Fri Nov 22")
    uk_state = {"_timezone": "Europe/Kyiv", TURN_LANGUAGE_KEY: "Ukrainian", REPLY_LANGUAGE_KEY: "Ukrainian"}
    uk = placement_lines(uk_state, results)
    assert "Nov 22" not in " ".join(uk) and "пт 22 лист." in uk[0] and uk[1].startswith("Пост 1 заплановано")
