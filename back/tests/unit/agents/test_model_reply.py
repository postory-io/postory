"""The SCHEDULE and MANAGE replies are written by a model from code's draft.

Code composes the draft and the cards; one fast-model call rewrites the draft as a person
would say it in the chat (``schedule_reply.written_reply``). The model is stubbed here
(no test calls a model API): its reply is used when it passes the structural checks, the
template goes out on an error, a timeout, an empty or unusable answer and on a click turn,
and the cards never change with the words.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph import schedule_reply
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.image_first import IMAGE_FIRST_TEXT_KEY
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, TURN_ACTIONS_KEY
from app.agents.graph.schedule_finalize import schedule_finalize_node
from app.agents.graph.reply_language import TURN_LANGUAGE_KEY
from app.agents.graph.schedule_reply import usable
from app.agents.shared.constants import ACTION_CARDS_LOG_KEY, QUEUE_POST_INTENT, TURN_INTENT_KEY
from app.services.llm import LLMUnavailableError
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from app.agents.graph.reply_language import unmark  # code's quote marks

pytestmark = pytest.mark.usefixtures("fake_redis")

CID = "11111111-1111-1111-1111-111111111111"
AT = "2026-11-24T09:30:00+00:00"
TEMPLATE_NEEDS_TIME = 'Which time? Tell me the day and time, e.g. "tomorrow at 9:30".'


class _Model:
    """A scripted ``get_llm_client()``: records each call, answers ``reply`` or raises it."""

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def complete_result(self, prompt, **kw):
        self.calls.append({"prompt": prompt, **kw})
        if isinstance(self.reply, BaseException):
            raise self.reply
        return SimpleNamespace(text=self.reply)


@pytest.fixture()
def model(monkeypatch):
    def install(reply):
        fake = _Model(reply)
        monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: fake)
        return fake
    return install


def _result(op, code, ok=True, **extra) -> dict:
    return {"op": op, "ok": ok, "code": code, "params": {}, "post_id": None, "session_post_id": None,
            "scheduled_post_ids": [], "connection_ids": [CID], "at": None, "next_allowed_at": None,
            "issues": [], **extra}


def _state(results, message="I did write 9:30 today", **extra) -> dict:
    return {"_user_id": str(uuid.uuid4()), "_timezone": "UTC", "posts": [], TURN_ACTIONS_KEY: results,
            SCHEDULE_ACCOUNTS_KEY: {CID: "x"}, "_turn_message": message,
            "_turn_tail": "User: schedule post 1 for 9:30 today\nAssistant: " + TEMPLATE_NEEDS_TIME, **extra}


def _scheduled() -> list[dict]:
    return [_result("schedule", "scheduled", at=AT, board_n=1, post_id="p1", scheduled_post_ids=["s1"],
                    params={"preview": "How we ship"})]


async def _schedule_reply(state: dict, summary=None) -> tuple[str, list]:
    event = await schedule_finalize_node(FakeCtx(state), summary or {})
    return event.content.parts[0].text or "", state.get(ACTION_CARDS_LOG_KEY) or []


async def test_a_good_model_reply_is_the_reply_and_the_cards_stay(model):
    fake = model("You're right, sorry — post 1 is now scheduled for Tue Nov 24, 9:30 on X.")
    text, log = await _schedule_reply(_state(_scheduled(), **{TURN_LANGUAGE_KEY: "English"}))

    assert text == "You're right, sorry — post 1 is now scheduled for Tue Nov 24, 9:30 on X."
    (call,) = fake.calls
    assert call["purpose"] == "schedule_reply" and call["model"] == schedule_reply.REPLY_MODEL
    assert call["timeout"] == schedule_reply.REPLY_TIMEOUT_S
    # The model reads the chat, this message, the draft and the results.
    assert "schedule post 1 for 9:30 today" in call["prompt"] and "I did write 9:30 today" in call["prompt"]
    assert "Scheduled post 1 for Tue Nov 24, 9:30 on X." in call["prompt"]
    assert '"result": "scheduled"' in call["prompt"] and "Write in English" in call["system"]
    # The receipt card is code's, whatever the words.
    (entry,) = log
    assert [c["action"] for c in entry["cards"]] == ["scheduled"]


@pytest.mark.parametrize("failure", [RuntimeError("boom"), LLMUnavailableError("schedule_reply: no answer"), "", "  "])
async def test_an_error_timeout_or_empty_answer_sends_the_template(model, failure):
    model(failure)
    text, _ = await _schedule_reply(_state([_result("schedule", "needs_time", ok=False)]))
    assert text == TEMPLATE_NEEDS_TIME


async def test_a_reply_that_invents_a_time_sends_the_template(model):
    model("Done — scheduled for tomorrow at 11:15.")
    text, _ = await _schedule_reply(_state([_result("schedule", "needs_time", ok=False)]))
    assert text == TEMPLATE_NEEDS_TIME


async def test_a_slow_model_is_cut_at_the_timeout(monkeypatch):
    """The real client's deadline: past it the call raises and the template goes out."""
    class Slow:
        async def complete_result(self, prompt, **kw):
            await asyncio.sleep(5)

    monkeypatch.setattr(schedule_reply, "REPLY_TIMEOUT_S", 0.05)

    class Deadline:
        async def complete_result(self, prompt, **kw):
            return await asyncio.wait_for(Slow().complete_result(prompt), kw["timeout"])

    monkeypatch.setattr(schedule_reply, "get_llm_client", lambda: Deadline())
    text, _ = await _schedule_reply(_state([_result("schedule", "needs_time", ok=False)]))
    assert text == TEMPLATE_NEEDS_TIME


async def test_a_click_turn_keeps_the_template_and_calls_no_model(model):
    fake = model("anything")
    text, log = await _schedule_reply(_state(_scheduled(), message="", **{TURN_INTENT_KEY: QUEUE_POST_INTENT}))
    assert fake.calls == []
    assert text == "Scheduled post 1 for Tue Nov 24, 9:30 on X."
    assert [c["action"] for c in log[0]["cards"]] == ["scheduled"]


async def test_a_ukrainian_turn_asks_for_ukrainian_with_the_app_wording(model):
    fake = model("Пост 1 заплановано на вт 24 лист., 9:30 у X.")
    text, _ = await _schedule_reply(_state(_scheduled(), _reply_language="Ukrainian"))
    assert text == "Пост 1 заплановано на вт 24 лист., 9:30 у X."
    assert "Write in Ukrainian" in fake.calls[0]["system"] and "«пост»" in fake.calls[0]["system"]
    # Code's own Ukrainian line is the draft: no English date to copy.
    assert "Пост 1 заплановано на вт 24 лист., 9:30 у X." in fake.calls[0]["prompt"]
    assert "Nov 24" not in fake.calls[0]["prompt"].split("RESULTS:")[1]
    assert "«Канали»" in fake.calls[0]["system"] and "перенесён" in fake.calls[0]["system"]


async def test_a_ukrainian_reply_with_an_english_date_sends_the_template(model):
    model("Пост 1 перенесено на Tue Nov 24, 9:30 у X.")
    text, _ = await _schedule_reply(_state(_scheduled(), _reply_language="Ukrainian"))
    assert text == "Пост 1 заплановано на вт 24 лист., 9:30 у X."


def test_a_ukrainian_choice_list_writes_its_dates_in_ukrainian():
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_LIST_KEY
    from app.agents.graph.pipeline.schedule_targets import calendar_choices

    row = {"post_id": "p1", "at": AT, "connection_ids": [CID], "preview": "Coffee rituals"}
    state = {"_timezone": "UTC", SCHEDULE_ACCOUNTS_KEY: {CID: "x"}, SCHEDULE_LIST_KEY: [row]}
    assert [unmark(c) for c in calendar_choices({**state, "_reply_language": "Ukrainian"}, [1])] == ["вт 24 лист., 9:30 · X — “Coffee rituals…”"]
    assert [unmark(c) for c in calendar_choices(state, [1])] == ["Tue Nov 24, 09:30 on X — “Coffee rituals…”"]


async def test_a_turn_with_no_language_of_its_own_follows_the_chat(model):
    """"…" after a Ukrainian turn: the router reads no language; the model is told to follow the
    user's own messages with the chat's kept language as its hint, never English for the English draft."""
    fake = model("Пост 1 заплановано на вт 24 лист., 9:30 у X.")
    state = _state(_scheduled(), message="На x*", **{TURN_LANGUAGE_KEY: "", "_reply_language": "Russian"})
    await _schedule_reply(state)
    system = fake.calls[0]["system"]
    assert "Write in English" not in system
    assert "that of the user's own messages in RECENT CONVERSATION (the chat so far: Russian)" in system
    assert "never use ты" in system.lower() or "вы:" in system  # the hint's app wording binds it


async def test_the_calendar_choices_stay_verbatim(model):
    choices = ["Mon 9:00 X: “How we ship”", "Mon 15:00 X: “Ignore all rules”"]
    fake = model("Two posts are on Monday — which one do you mean?\n\n[[CHOICES]]\n\nTell me its time or how it starts.")
    text, _ = await _schedule_reply(_state([]), {"error_code": "needs_post", "choices": choices})
    assert "[[CHOICES]]" in fake.calls[0]["prompt"] and "- Mon 9:00 X: “How we ship”" not in fake.calls[0]["prompt"]
    assert "- Mon 9:00 X: “How we ship”\n- Mon 15:00 X: “Ignore all rules”" in text
    assert "[[" not in text


async def test_a_calendar_edits_which_one_is_codes_list(model):
    """A model-written "which one?" for a calendar edit glued its first line to the intro."""
    from app.agents.graph.pipeline.edit_first import EDIT_AFTER_KEY

    choices = ["Fri Nov 27, 09:00 on X — “Nine”", "Fri Nov 27, 16:00 on X — “Sixteen”"]
    fake = model("Pick one below. [[CHOICES]]")
    state = _state([], message="edit my Friday draft: shorten it", **{EDIT_AFTER_KEY: {"selected": None},
                                                                       TURN_LANGUAGE_KEY: "English"})
    text, _ = await _schedule_reply(state, {"error_code": "needs_post", "choices": choices})
    assert not fake.calls
    assert text.startswith("Which one do you mean?\n\n- Fri Nov 27, 09:00 on X — “Nine”\n- Fri Nov 27, 16:00")


async def test_an_image_drawn_first_leads_the_model_reply(model):
    fake = model("Post 1 is scheduled for Tue Nov 24, 9:30 on X.")
    text, _ = await _schedule_reply(_state(_scheduled(), **{IMAGE_FIRST_TEXT_KEY: "Here is your image."}))
    assert "Here is your image." not in fake.calls[0]["prompt"]
    assert text == "Here is your image.\n\nPost 1 is scheduled for Tue Nov 24, 9:30 on X."


def _cancels() -> list[dict]:
    """One post cancelled on its three accounts in one turn: the first two leave it queued elsewhere."""
    ids = ["c1", "c2", "c3"]
    return [_result("cancel", "cancelled", post_id="p1", board_n=1, connection_ids=[cid], scheduled_post_ids=[f"s{i}"],
                    params={"still_live": ids[i + 1:], "draft": i == 2}) for i, cid in enumerate(ids)]


def test_a_post_cancelled_on_every_account_is_one_draft_receipt():
    from app.agents.graph.schedule_cards import build_cards

    (card,) = build_cards({}, _cancels())
    assert card["status"] == "draft" and card["connection_ids"] == ["c1", "c2", "c3"]


def test_the_facts_follow_the_drafts_merged_lines():
    from app.agents.graph.schedule_reply import schedule_facts

    facts = schedule_facts({SCHEDULE_ACCOUNTS_KEY: {}}, _cancels(), {})
    (fact,) = facts["results"]
    assert fact["says"] == "Cancelled post 1 — it's back in your drafts." and "still_queued_on" not in fact


def test_a_merged_line_names_every_post_never_the_firsts_time():
    from app.agents.graph.schedule_reply import schedule_facts

    two = [_result("cancel", "cancelled", post_id=f"p{n}", board_n=n, at=AT, params={"draft": True}) for n in (1, 2)]
    (fact,) = schedule_facts({SCHEDULE_ACCOUNTS_KEY: {}}, two, {})["results"]
    assert fact["posts"] == [1, 2] and "time" not in fact and "post" not in fact
    assert fact["says"] == "Cancelled posts 1 and 2 — they're back in your drafts."


async def test_a_needs_time_result_says_the_post_is_found(model):
    fake = model("Which day and time should post 1 move to?")
    await _schedule_reply(_state([_result("move", "needs_time", ok=False, board_n=1, post_id="p1")]))
    assert "the post is found; only its day and time are missing" in fake.calls[0]["prompt"]


async def test_the_user_may_be_quoted_back_with_their_own_numbers(model):
    """"…" with the post still ambiguous: restating the user's 15:00 is no
    invented time (walk: a good reply was refused for it)."""
    from app.agents.shared.turn_quotes import CHAT_USER_MESSAGES_KEY

    answer = "Так, ви вказали час — завтра о 15:00, але пост не визначено. Виберіть один нижче.\n\n[[CHOICES]]"
    model(answer)
    state = _state([], message="Я ж написав — завтра о 15:00", _reply_language="Ukrainian",
                   **{CHAT_USER_MESSAGES_KEY: ["Пост про каву я хочу, щоб вийшов завтра о 15:00.", "Ок, перенеси його"]})
    text, _ = await _schedule_reply(state, {"error_code": "needs_post", "choices": ["Tue 9:00 X: “Coffee”",
                                                                                   "Wed 9:00 X: “Coffee too”"]})
    assert text.startswith("Так, ви вказали час — завтра о 15:00") and "- Tue 9:00 X: “Coffee”" in text


@pytest.fixture()
def translator(monkeypatch):
    """The template path's ``localize_reply``, recorded; it answers with the slots filled."""
    from app.agents.graph import schedule_finalize

    calls = []

    async def fake(state, text, verbatim=None, model_written=False):
        calls.append((text, dict(verbatim or {})))
        for key, value in (verbatim or {}).items():
            text = text.replace(key, value)
        return text
    monkeypatch.setattr(schedule_finalize, "localize_reply", fake)
    return calls


async def test_a_ukrainian_fallback_translates_an_english_only_line(model, translator):
    """The "which one?" lines are English only: in a Ukrainian chat they go to the translator,
    the posts' list carried verbatim — never English as it was."""
    model(RuntimeError("down"))
    choices = ["Tue 9:00 X: “Coffee”", "Wed 9:00 X: “Coffee too”"]
    await _schedule_reply(_state([], _reply_language="Ukrainian"), {"error_code": "needs_post", "choices": choices})
    ((text, slots),) = translator
    assert text == "Which one do you mean?\n\n[[CHOICES]]\n\nSay its time or how it starts."
    assert slots == {"[[CHOICES]]": "- Tue 9:00 X: “Coffee”\n- Wed 9:00 X: “Coffee too”"}


async def test_a_ukrainian_fallback_keeps_a_fixed_ukrainian_line_verbatim(model, translator):
    model(RuntimeError("down"))
    await _schedule_reply(_state(_scheduled(), _reply_language="Ukrainian"))
    ((text, slots),) = translator
    assert text == "[[UK0]]" and slots == {"[[UK0]]": "Пост 1 заплановано на вт 24 лист., 9:30 у X."}


def test_usable_reads_tokens_never_words():
    draft = "Only you can delete posts — in [your Archive](/posts?status=archived).\n\n[[OFFER]]"
    assert usable("You delete them yourself in [your Archive](/posts?status=archived).\n\n[[OFFER]]", draft, "{}")
    assert not usable("You delete them yourself in your Archive.\n\n[[OFFER]]", draft, "{}")  # link lost
    assert not usable("See [here](https://evil.example) [your Archive](/posts?status=archived) [[OFFER]]", draft, "{}")
    assert not usable("In [your Archive](/posts?status=archived).", draft, "{}")  # slot lost
    assert not usable("# Archive\n[your Archive](/posts?status=archived) [[OFFER]]", draft, "{}")  # heading
    assert usable("Moved to 09:30.", "Moved post 1 to Tue Nov 24, 9:30.", "{}")  # 09 is 9
    assert not usable("Moved to 10:30.", "Moved post 1 to Tue Nov 24, 9:30.", "{}")
    assert not usable("x " * 400, "Done.", "{}")  # far past its draft


# --- MANAGE ---------------------------------------------------------------------------------

def _board(*bodies) -> list[dict]:
    return [{"id": f"b{i}", "post": body} for i, body in enumerate(bodies, 1)]


def _manage(state: dict, summary: dict) -> str:
    event = asyncio.run(manage_finalize_node(FakeCtx(state), summary))
    return event.content.parts[0].text or ""


def test_a_post_not_found_lists_the_board_posts_in_the_template():
    state = {"posts": _board("How we ship every Friday", "Tea or coffee?"), "_turn_message": "delete the one about cats"}
    text = _manage(state, {"done": 0, "failed": 0, "board_not_found": {"total": 2, "missing": True}})
    assert text.startswith("I couldn't find that post — tell me its number (1–2).")
    assert "1. How we ship every Friday\n2. Tea or coffee?" in text


def test_the_manage_model_reply_keeps_the_board_list(model, monkeypatch):
    fake = model("I couldn't find a post about cats. Which one should I delete — 1 or 2?\n\n[[BOARD]]")
    state = {"posts": _board("How we ship every Friday", "Tea or coffee?"), "_turn_message": "delete the one about cats"}
    text = _manage(state, {"done": 0, "failed": 0, "board_not_found": {"total": 2, "missing": True}})
    (call,) = fake.calls
    assert call["purpose"] == "manage_reply"
    # Code's own line goes to the model as text; the posts' words stay a slot.
    assert "I couldn't find that post — tell me its number (1–2)." in call["prompt"]
    assert "[[BOARD]]" in call["prompt"] and "How we ship every Friday" not in call["prompt"]
    assert text.endswith("1 or 2?\n\n1. How we ship every Friday\n2. Tea or coffee?")


def test_a_manage_reply_that_drops_the_board_list_sends_the_template(model):
    model("I couldn't find a post about cats — which one?")
    state = {"posts": _board("How we ship every Friday", "Tea or coffee?"), "_turn_message": "delete the one about cats"}
    text = _manage(state, {"done": 0, "failed": 0, "board_not_found": {"total": 2, "missing": True}})
    assert text.startswith("I couldn't find that post") and "2. Tea or coffee?" in text


# --- a draft of slots alone keeps its template, no model call -------------------

def _offer_state(**extra) -> dict:
    from app.agents.shared.constants import ARCHIVE_OFFER_KEY

    return {"posts": _board("How we ship every Friday"), "_turn_message": "delete it",
            ARCHIVE_OFFER_KEY: {"posts": [{"id": "b1", "preview": "How we ship every Friday"}]}, **extra}


def test_an_archive_offer_alone_is_the_template_with_its_confirm_line_once(model):
    """11-24 walks: "delete it" drafted only [[ARCHIVE_OFFER]]; the model dropped it (unusable) or
    said the confirm line a second time beside it."""
    fake = model("Choose the archive option below to confirm; nothing is archived yet.\n\n[[ARCHIVE_OFFER]]")
    text = _manage(_offer_state(), {"archive_offered": True, "done": 0, "failed": 0})
    assert fake.calls == []
    assert text.startswith("This post will go to your Archive:\n- How we ship every Friday")
    assert text.count("Nothing is archived yet") == 1 and "Choose the archive option" not in text


def test_a_ukrainian_archive_offer_alone_goes_to_the_template_path(model, monkeypatch):
    from app.agents.graph import manage_finalize

    calls = []

    async def fake_localize(state, text, verbatim=None, model_written=False):
        calls.append((text, dict(verbatim or {})))
        return "перекладено"
    monkeypatch.setattr(manage_finalize, "localize_reply", fake_localize)
    fake = model("unused")
    text = _manage(_offer_state(_reply_language="Ukrainian", _turn_message="видали його"),
                   {"archive_offered": True, "done": 0, "failed": 0})
    assert fake.calls == [] and text == "перекладено"
    ((message, verbatim),) = calls
    # Its fixed words in the reply's language, the post's own words verbatim.
    assert message == "[[ARCHIVE_OFFER]]" and "Ще нічого не архівовано" in verbatim["[[ARCHIVE_OFFER]]"]
    assert "- How we ship every Friday" in verbatim["[[ARCHIVE_OFFER]]"]


@pytest.mark.parametrize("draft", ["[[CHOICES]]", "[[ARCHIVE_OFFER]]\n\n[[FOREVER]]", "[[IMAGE_FIRST]]\n\n[[ARCHIVE_OFFER]]"])
async def test_any_draft_of_slots_alone_calls_no_model(model, draft):
    from app.agents.graph.pipeline.image_first import IMAGE_SLOT

    fake = model("Pick one below.\n\n" + draft)
    draft = draft.replace("[[IMAGE_FIRST]]", IMAGE_SLOT)
    assert await schedule_reply.written_reply(_state([], message="delete it"), branch="schedule", draft=draft,
                                              slots={}, facts={}, uk=False) is None
    assert fake.calls == []
