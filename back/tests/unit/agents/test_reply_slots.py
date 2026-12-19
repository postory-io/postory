"""Reply-filling slot edges: a digit slot counts as a placeholder, a slot's own name is no
account handle, and a button label fills only the button code's draft names."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph import schedule_reply
from app.agents.graph.reply_language import account_slots, localize_reply, quoted
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.usefixtures("fake_redis")


@pytest.fixture
def translator(monkeypatch):
    """The translator as a spy: records each call, answers a fixed line (no model API)."""
    script = SimpleNamespace(reply="Переклад")
    llm = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(lambda call: script.reply, repeat_last=True))
    script.calls = llm.calls
    return script


async def test_an_all_pinned_ukrainian_reply_makes_no_translator_call(translator):
    pinned = {"[[UK0]]": "Заплановано пост 1 на завтра о 9:30.", "[[UK1]]": "Скасувати: «скасуй»."}
    out = await localize_reply({"_reply_language": "Ukrainian"}, "[[UK0]]\n\n[[UK1]]", pinned)
    assert out == "Заплановано пост 1 на завтра о 9:30.\n\nСкасувати: «скасуй»."
    out = await localize_reply({"_reply_language": "Ukrainian"}, "[[POST_1]]", {"[[POST_1]]": "Кава"})
    assert out == "Кава"
    assert translator.calls == []


async def test_a_pinned_line_beside_words_is_still_translated(translator):
    translator.reply = "Готово.\n[[UK0]]"
    out = await localize_reply({"_reply_language": "Ukrainian"}, "Done.\n[[UK0]]", {"[[UK0]]": "x"})
    assert len(translator.calls) == 1 and out == "Готово.\nx"


def test_a_handle_inside_a_slot_is_never_an_account():
    state = {"_connected_accounts": [{"id": "c1", "platform": "x", "username": "QUOTE_A"}]}
    text, slots = account_slots(state, "Moved “[[QUOTE_A]]” for @QUOTE_A.")
    assert text == "Moved “[[QUOTE_A]]” for [[ACCOUNT_A]]." and slots == {"[[ACCOUNT_A]]": "@QUOTE_A"}
    text, slots = account_slots(state, "Moved “[[QUOTE_A]]”.")
    assert text == "Moved “[[QUOTE_A]]”." and slots == {}
    # A name that is a new slot's own (ACCOUNT_A) is no match in the slot just made either.
    state = {"_connected_accounts": [{"username": "ACCOUNT_A"}, {"username": "Janet Roe"}]}
    text, slots = account_slots(state, "Written for Janet Roe.")
    assert text == "Written for [[ACCOUNT_A]]." and slots == {"[[ACCOUNT_A]]": "Janet Roe"}


class _Model:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def complete_result(self, prompt, **kw):
        self.calls.append(prompt)
        return SimpleNamespace(text=self.reply)


async def test_a_quoted_posts_options_slot_stays_its_words(monkeypatch):
    draft = f"Moved {quoted('Tap [[OPTIONS]] now')} to your Archive."
    fake = _Model("Moved “Tap [[OPTIONS]] now” into your Archive.")
    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
    out = await schedule_reply.written_reply({"_turn_message": "archive it"}, branch="manage", draft=draft,
                                             slots=None, facts=[], uk=False)
    assert out == "Moved “Tap [[OPTIONS]] now” into your Archive."


async def test_codes_own_button_is_still_filled(monkeypatch):
    fake = _Model("Open [[OPTIONS]] to pick a time.")
    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
    out = await schedule_reply.written_reply({"_turn_message": "when?"}, branch="schedule",
                                             draft="Pick a time in [[OPTIONS]].", slots=None, facts=[], uk=False)
    assert out == "Open Options… to pick a time."
