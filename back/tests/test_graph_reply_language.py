"""Studio's fixed replies in the user's language.

``localize_reply`` translates a finalize reply into ``_reply_language`` with one
fast-model call. Pinned here: English makes NO call, the call keeps the user's
own post bodies out of the model, and any failure returns the English text.
Billing is finalize's and must not move with the translation.
"""

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph import reply_language
from app.agents.graph.finalize import create_finalize_node
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.reply_language import TRANSLATE_MODEL, localize_reply
from app.services.llm import LLMUnavailableError
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


@pytest.fixture
def model(monkeypatch):
    """A scripted LLM client: records each call (``LLMCall``), answers ``reply``."""
    script = SimpleNamespace(reply="Створено!", raises=None)

    def answer(call):
        if script.raises:
            raise script.raises
        return script.reply(call) if callable(script.reply) else script.reply

    llm = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(answer, repeat_last=True))
    script.calls = llm.calls
    return script


def _text(event) -> str:
    return event.content.parts[0].text


@pytest.mark.parametrize("state", [{}, {"_reply_language": "English"}, {"_reply_language": "en"}])
async def test_english_is_returned_with_no_model_call(model, state):
    assert await localize_reply(state, "Created!") == "Created!"
    assert model.calls == []


async def test_empty_text_makes_no_call(model):
    assert await localize_reply({"_reply_language": "Ukrainian"}, "") == ""
    assert model.calls == []


async def test_non_english_is_translated_by_one_model_call(model):
    assert await localize_reply({"_reply_language": "Ukrainian"}, "Created!") == "Створено!"
    (call,) = model.calls
    assert call.model == TRANSLATE_MODEL
    assert call.purpose == "reply_language"
    assert "Ukrainian" in call.prompt
    assert "Created!" in call.prompt
    # Bounded: a status line never stalls a turn. 20 s holds the spent-keys route
    # (two 400s, then GPT-6 Luna on OpenRouter); 8 s sent uk chats English.
    assert call.timeout <= 20


@pytest.mark.parametrize("error", [
    RuntimeError("upstream down"), asyncio.TimeoutError(), LLMUnavailableError("timed out"),
], ids=["error", "asyncio-timeout", "llm-unavailable"])
async def test_a_failed_call_keeps_the_english_text(model, error, caplog):
    model.raises = error
    assert await localize_reply({"_reply_language": "Ukrainian"}, "Created!") == "Created!"
    assert "localize_reply" in caplog.text


async def test_an_empty_answer_keeps_the_english_text(model):
    model.reply = "   "
    assert await localize_reply({"_reply_language": "Ukrainian"}, "Created!") == "Created!"


async def test_verbatim_slots_never_reach_the_model(model):
    model.reply = lambda kw: "Архівовані пости:\n[[POSTS]]"
    out = await localize_reply(
        {"_reply_language": "Ukrainian"},
        "Archived posts:\n[[POSTS]]",
        {"[[POSTS]]": "1. My secret draft"},
    )
    assert out == "Архівовані пости:\n1. My secret draft"
    assert "secret draft" not in model.calls[0].prompt


async def test_a_translation_that_drops_a_slot_keeps_the_english_text(model):
    model.reply = "Архівовані пости:"
    out = await localize_reply(
        {"_reply_language": "Ukrainian"}, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. body"}
    )
    assert out == "Archived posts:\n1. body"


async def test_english_fills_the_slots_too(model):
    out = await localize_reply({}, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. body"})
    assert out == "Archived posts:\n1. body"
    assert model.calls == []


# --- through the finalize nodes: the reply moves, billing does not ---------


async def test_create_reply_is_localized_and_billing_unchanged(model):
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    assert _text(await create_finalize_node(ctx, {"created": 2, "failed": 0})) == "Створено!"
    assert "_noop" not in ctx.state  # a made post bills, translated or not


async def test_link_error_is_localized_and_still_not_billed(model):
    model.reply = "Я відкрив https://x.example, але тексту там немає."
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await create_finalize_node(
        ctx, {"link_error": "I could open https://x.example but there was no readable text on it."}
    ))
    assert out == "Я відкрив https://x.example, але тексту там немає."
    assert ctx.state["_noop"] is True


async def test_failed_translation_keeps_billing_and_english(model):
    model.raises = RuntimeError("down")
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await create_finalize_node(ctx, {"created": 0, "failed": 1, "failures": ["timeout"]}))
    assert out == "Failed: timeout"
    assert ctx.state["_noop"] is True


async def test_planner_question_goes_through_the_translator_into_the_reply_language(model):
    # The planner writes its question in a language it chooses: never trusted as the
    # reply's (a Russian question to an English user).
    model.reply = "Який був рахунок матчу?"
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await create_finalize_node(ctx, {"created": 1, "failed": 0, "facts_question": "Какой был счёт матча?"}))
    assert out.endswith("\n\nЯкий був рахунок матчу?")  # after the draft's line
    call = model.calls[-1]
    assert "Ukrainian" in call.prompt and "Какой был счёт матча?" in call.prompt


async def test_archived_bodies_stay_verbatim(model):
    model.reply = lambda kw: kw.prompt.split("Message:\n", 1)[1].replace(
        "Archived posts:", "Publicaciones archivadas:"
    )
    ctx = FakeCtx({"_reply_language": "Spanish"})
    out = _text(await manage_finalize_node(ctx, {"history": [{"post": "Coffee is life"}]}))
    assert out == "Publicaciones archivadas:\n1. Coffee is life"
    assert "Coffee is life" not in model.calls[0].prompt


async def test_ukrainian_listing_is_pinned_and_makes_no_call(model):
    """Translated per turn the heading drifted ("…" /
    "…") and said "…" where the app says "…"."""
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await manage_finalize_node(
        ctx, {"done": 1, "failed": 0, "kind": "save_to_drafts", "history": [{"post": "Кава"}]}
    ))
    assert out == "Збережено в чернетки!\n\nАрхівні пости:\n1. Кава"
    out = _text(await manage_finalize_node(FakeCtx({"_reply_language": "Ukrainian"}), {"history": []}))
    assert out == "Архівних постів поки немає."
    assert model.calls == []


@pytest.mark.parametrize("total,noun", [
    (1, "1 архівний пост"), (3, "3 архівні пости"), (5, "5 архівних постів"),
    (11, "11 архівних постів"), (22, "22 архівні пости"),
])
async def test_ukrainian_not_found_is_pinned(model, total, noun):
    listed = min(total, 10)
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await manage_finalize_node(
        ctx, {"done": 0, "failed": 1, "archived_not_found": {"total": total, "listed": listed}}
    ))
    assert out.startswith(f"Такого поста в архіві немає — у вас {noun}. ")
    assert f"«видали номер {listed}»" in out
    assert model.calls == []


async def test_ukrainian_free_text_is_translated_with_the_app_term(model):
    """What is not pinned (a note, a failure reason) still goes to the model —
    told the app's word for a post — with the pinned parts as placeholders."""
    model.reply = lambda kw: kw.prompt.split("Message:\n", 1)[1]
    ctx = FakeCtx({"_reply_language": "Ukrainian"})
    out = _text(await manage_finalize_node(
        ctx, {"done": 1, "failed": 0, "kind": "save_to_drafts", "note": "I left your other posts alone."}
    ))
    assert out.startswith("Збережено в чернетки!\n\n")
    prompt = model.calls[0].prompt
    assert "«пост»" in prompt and "[[DONE]]" in prompt and "Saved to drafts!" not in prompt


async def test_the_app_term_is_only_given_for_ukrainian(model):
    model.reply = "Hecho"
    await localize_reply({"_reply_language": "Spanish"}, "Done!")
    assert "«пост»" not in model.calls[0].prompt


@pytest.mark.parametrize("language, formal, hedge", [
    ("Ukrainian", "скажіть", "замінив(ла)"),
    ("Russian", "скажите", "заменил(а)"),
])
async def test_uk_and_ru_are_told_to_be_formal_and_gender_free(model, language, formal, hedge):
    """The replace note came out «…» and with in
    Ukrainian, while the UI addresses the user formally."""
    model.reply = "ok"
    await localize_reply({"_reply_language": language}, 'Replaced 3 earlier posts — say "restore" to bring them back.')
    prompt = model.calls[0].prompt
    assert formal in prompt and hedge in prompt and "impersonal" in prompt and "Translate a quoted command" in prompt


def test_english_name_is_the_default():
    assert reply_language.reply_language({}) == "English"


# --- The accepted translation is reused ---------------------------------
# Every turn of a non-English chat translated the same few status lines again, at
# the turn's very end. The suite runs with REPLY_LANGUAGE_CACHE=off (conftest);
# these turn it on over an in-memory Redis.

@pytest.fixture
def cache(monkeypatch, fake_redis):
    monkeypatch.setenv("REPLY_LANGUAGE_CACHE", "on")
    return fake_redis


async def test_the_same_line_again_makes_no_model_call(model, cache):
    state = {"_reply_language": "Ukrainian"}
    assert await localize_reply(state, "Created!") == "Створено!"
    assert await localize_reply(state, "Created!") == "Створено!"
    assert len(model.calls) == 1
    # Another language is another entry.
    model.reply = "Создано!"
    assert await localize_reply({"_reply_language": "Russian"}, "Created!") == "Создано!"
    assert len(model.calls) == 2


async def test_a_v2_action_reuses_known_lines_in_a_new_reply(model, cache):
    """Chat v2 (RUN_SCOPE_KEY set by its executor): a reply whose every line was translated before makes
    no call, in any combination; one new line translates the reply as today. Today's turns: whole replies."""
    state = {"_reply_language": "Ukrainian", "_run_scope": "a1"}
    model.reply = "Створено!\nДля X."
    assert await localize_reply(state, "Created!\nFor X.") == "Створено!\nДля X."
    model.reply = "Для Bluesky."
    assert await localize_reply(state, "For Bluesky.") == "Для Bluesky."
    assert len(model.calls) == 2
    assert await localize_reply(state, "For Bluesky.\n\nCreated!") == "Для Bluesky.\n\nСтворено!"
    assert len(model.calls) == 2
    model.reply = "Для X.\nНове."
    assert await localize_reply(state, "For X.\nNew.") == "Для X.\nНове."
    assert len(model.calls) == 3
    today = {"_reply_language": "Ukrainian"}
    model.reply = "Для X.\nСтворено!"
    await localize_reply(today, "For X.\nCreated!")
    assert len(model.calls) == 4


async def test_a_changed_prompt_or_term_list_misses(model, cache, monkeypatch):
    state = {"_reply_language": "Ukrainian"}
    await localize_reply(state, "Created!")
    monkeypatch.setattr(reply_language, "_TRANSLATE_PROMPT", reply_language._TRANSLATE_PROMPT + "\n")
    await localize_reply(state, "Created!")
    assert len(model.calls) == 2
    monkeypatch.setitem(reply_language._TERMS, "ukrainian", reply_language._TERMS["ukrainian"] + "x\n")
    await localize_reply(state, "Created!")
    assert len(model.calls) == 3


async def test_slots_are_cached_unfilled_and_filled_per_call(model, cache):
    model.reply = "Архівовані пости:\n[[POSTS]]"
    state = {"_reply_language": "Ukrainian"}
    first = await localize_reply(state, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. My secret draft"})
    second = await localize_reply(state, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. Another body"})
    assert first == "Архівовані пости:\n1. My secret draft"
    assert second == "Архівовані пости:\n1. Another body"
    assert len(model.calls) == 1
    stored = [cache.get(key) for key in cache.keys("reply_language:*")]
    assert stored == ["Архівовані пости:\n[[POSTS]]"]


async def test_a_translation_that_failed_the_slot_check_is_not_stored(model, cache):
    model.reply = "Архівовані пости:"
    state = {"_reply_language": "Ukrainian"}
    await localize_reply(state, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. body"})
    assert cache.keys("reply_language:*") == []
    await localize_reply(state, "Archived posts:\n[[POSTS]]", {"[[POSTS]]": "1. body"})
    # Each unusable answer is asked for once more: two calls a turn.
    assert len(model.calls) == 4


# --- A translation keeps every line --------------------------------
# One GPT-6 Luna translation merged two lines; the cache handed it to every identical
# message for 30 days (2 of 2 uk chats).
_TWO_LINES = "Created 2 posts.\nOpen the Calendar to see them."
_TWO_UK = "Створено 2 пости.\nВідкрийте Календар, щоб їх побачити."
_ONE_UK = "Створено 2 пости. Відкрийте Календар, щоб їх побачити."


async def test_a_dropped_line_is_asked_for_once_more_and_the_full_one_cached(model, cache):
    answers = iter([_ONE_UK, _TWO_UK])
    model.reply = lambda call: next(answers)
    state = {"_reply_language": "Ukrainian"}
    assert await localize_reply(state, _TWO_LINES) == _TWO_UK
    assert len(model.calls) == 2
    assert [cache.get(key) for key in cache.keys("reply_language:*")] == [_TWO_UK]


async def test_a_line_dropped_twice_keeps_the_english_and_caches_nothing(model, cache):
    model.reply = _ONE_UK
    state = {"_reply_language": "Ukrainian"}
    assert await localize_reply(state, _TWO_LINES) == _TWO_LINES
    assert len(model.calls) == 2
    assert cache.keys("reply_language:*") == []


async def test_equal_lines_are_cached_at_the_first_call(model, cache):
    model.reply = _TWO_UK + "\n"  # a trailing or blank line is no line
    state = {"_reply_language": "Ukrainian"}
    assert await localize_reply(state, _TWO_LINES) == _TWO_UK
    assert await localize_reply(state, _TWO_LINES) == _TWO_UK
    assert len(model.calls) == 1
    assert all(key.startswith("reply_language:v2:") for key in cache.keys("reply_language:*"))


async def test_a_redis_error_falls_back_to_the_call(model, monkeypatch):
    monkeypatch.setenv("REPLY_LANGUAGE_CACHE", "on")

    def down(*_args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(reply_language, "_cache_get", down)
    monkeypatch.setattr(reply_language, "_cache_set", down)
    assert await localize_reply({"_reply_language": "Ukrainian"}, "Created!") == "Створено!"
    assert len(model.calls) == 1


async def test_a_command_to_type_is_said_in_the_words_the_user_types(model):
    """Round 3: a Ukrainian reply ended «…»…» — the translator kept the command."""
    from app.agents.graph.reply_language import FIX_THEM_SLOT

    line = f"Heads-up: post 1 can't go out yet — say {FIX_THEM_SLOT} and I'll fix what I can."
    model.reply = lambda kw: f"Увага: пост 1 поки не може вийти — скажіть {FIX_THEM_SLOT}, і я виправлю, що можу."
    out = await localize_reply({"_reply_language": "Ukrainian"}, line)
    assert out.endswith("скажіть «виправ їх», і я виправлю, що можу.")
    assert await localize_reply({}, line) == "Heads-up: post 1 can't go out yet — say \"fix them\" and I'll fix what I can."
    model.reply = lambda kw: "Achtung: sag \"behebe sie\"."
    await localize_reply({"_reply_language": "German"}, line)
    assert "\"fix them\"" in model.calls[-1].prompt and FIX_THEM_SLOT not in model.calls[-1].prompt
    model.raises = RuntimeError("down")
    assert "say \"fix them\"" in await localize_reply({"_reply_language": "Ukrainian"}, line.replace("1", "2"))


# --- a post's or the user's words code quoted (“…”) stay verbatim ---------


async def test_a_quoted_post_start_never_reaches_the_translator(model):
    """"Moved “<post start>” to your Archive." came back with the post's words translated."""
    from app.agents.graph.schedule_refusals import archive_line

    line = archive_line({}, {"code": "archived", "params": {"preview": "Shipping weekly beats shipping big"}})
    model.reply = lambda kw: "Пост «[[QUOTE_A]]» переміщено в Архів."
    out = await localize_reply({"_reply_language": "Ukrainian"}, line)
    assert out == "Пост «Shipping weekly beats shipping big» переміщено в Архів."
    (call,) = model.calls
    assert "Shipping weekly" not in call.prompt and "“[[QUOTE_A]]”" in call.prompt
    assert reply_language.QUOTE_MARK not in call.prompt


async def test_a_post_holding_its_own_quotes_is_carried_whole(model):
    """qa round 1: “The sign said “Fresh bread” before dawn.” slotted only the inner “Fresh bread”: the span is
    code's mark, never the marks a post holds."""
    from app.agents.graph.schedule_refusals import archive_line

    post = "The sign said “Fresh bread” and «Хліб» before dawn."
    line = archive_line({}, {"code": "archived", "params": {"preview": post}})
    model.reply = lambda kw: "Пост «[[QUOTE_A]]» переміщено до вашого архіву."
    out = await localize_reply({"_reply_language": "Ukrainian"}, line)
    assert out == f"Пост «{post}» переміщено до вашого архіву."
    prompt = model.calls[0].prompt
    assert "Fresh bread" not in prompt and "sign" not in prompt and "Хліб" not in prompt
    # A post's own marks open no span: unquoted by code, its words reach the translator as before.
    assert reply_language.quote_slots(post) == (post, {})
    # The mark itself in a post's words cannot close code's span early.
    tricky = f"a{reply_language.QUOTE_MARK}” b{reply_language.QUOTE_MARK * 2}"
    text, slots = reply_language.quote_slots(f"Moved {reply_language.quoted(tricky)} away.")
    assert text == "Moved “[[QUOTE_A]]” away." and slots == {"[[QUOTE_A]]": tricky}  # kept, never stripped


async def test_quoted_spans_take_a_slot_each_and_a_repeat_shares_it(model):
    from app.agents.graph.reply_language import quote_slots, quoted

    line = f"I cut {quoted('one')} and {quoted('two')}; {quoted('one')} again. Say \"undo\". {quoted('[[POST_1]]')}"
    text, slots = quote_slots(line, {"[[POST_1]]": "secret"})
    assert text == "I cut “[[QUOTE_A]]” and “[[QUOTE_B]]”; “[[QUOTE_A]]” again. Say \"undo\". “[[POST_1]]”"
    assert slots == {"[[QUOTE_A]]": "one", "[[QUOTE_B]]": "two"}
    model.reply = lambda kw: "Вирізано «[[QUOTE_A]]» і «[[QUOTE_B]]»; «[[QUOTE_A]]» знову. Скажіть «скасуй». “[[POST_1]]”"
    out = await localize_reply({"_reply_language": "Ukrainian"}, line, {"[[POST_1]]": "secret"})
    assert out == "Вирізано «one» і «two»; «one» знову. Скажіть «скасуй». “secret”"
    # A translation that dropped the repeat is refused: the English stays, its quotes as they were, unmarked.
    model.reply = lambda kw: "Вирізано «[[QUOTE_A]]» і «[[QUOTE_B]]». Скажіть «скасуй». “[[POST_1]]”"
    out = await localize_reply({"_reply_language": "Ukrainian"}, line, {"[[POST_1]]": "secret"})
    assert out == "I cut “one” and “two”; “one” again. Say \"undo\". “secret”"


async def test_quotes_stay_as_written_in_english_and_in_a_model_line(model):
    from app.agents.graph.reply_language import quoted

    line = f"Moved {quoted('Hello world')} to your Archive."
    assert await localize_reply({}, line) == "Moved “Hello world” to your Archive."
    assert model.calls == []
    model.reply = "Пост «Привіт світ» в Архіві."
    await localize_reply({"_reply_language": "Ukrainian"}, line, model_written=True)
    prompt = model.calls[-1].prompt  # code's quote in a model's line is code's too: carried, never translated
    assert "Hello world" not in prompt and "“[[QUOTE_A]]”" in prompt and reply_language.QUOTE_MARK not in prompt


async def test_a_pinned_line_comes_out_unmarked(model):
    from app.agents.graph.reply_language import quoted

    out = await localize_reply({"_reply_language": "Ukrainian"}, "[[PINNED]]", {"[[PINNED]]": f"Пост {quoted('Hi')} в архіві."})
    assert out == "Пост “Hi” в архіві." and model.calls == []


async def test_a_quoted_line_is_cached_without_the_post_words(model, cache):
    from app.agents.graph.reply_language import quoted

    state = {"_reply_language": "Ukrainian"}
    model.reply = lambda kw: "Пост «[[QUOTE_A]]» переміщено в Архів."
    assert await localize_reply(state, f"Moved {quoted('First post')} to your Archive.") == "Пост «First post» переміщено в Архів."
    assert await localize_reply(state, f"Moved {quoted('Second post')} to your Archive.") == "Пост «Second post» переміщено в Архів."
    assert len(model.calls) == 1
    assert not any("First post" in cache.get(key) for key in cache.keys("reply_language:*"))


async def test_a_reply_of_only_a_quote_makes_no_call(model):
    from app.agents.graph.reply_language import quoted

    assert await localize_reply({"_reply_language": "Ukrainian"}, quoted("Hello world")) == "“Hello world”"
    assert model.calls == []


# --- qa round 2: a quote is the stored words byte for byte, never read for a slot ---------


@pytest.mark.parametrize("language", ["English", "Ukrainian"])
async def test_a_word_joiner_in_a_post_stays_in_its_quote(model, language):
    from app.agents.graph.schedule_refusals import archive_line

    post = "Bread\u2060shop opens at dawn."
    line = archive_line({}, {"code": "archived", "params": {"preview": post}})
    model.reply = lambda kw: "Пост «[[QUOTE_A]]» переміщено в Архів."
    out = await localize_reply({"_reply_language": language}, line)
    assert f"{post}»" in out if language == "Ukrainian" else out == f"Moved “{post}” to your Archive."
    assert out.count("\u2060") == 1 and all("\u2060" not in call.prompt for call in model.calls)


@pytest.mark.parametrize("language", ["English", "Ukrainian"])
@pytest.mark.parametrize("post", ["Keep [[notes]] before dawn.", "Keep [[OPTIONS]] before dawn.",
                                  "Hi [[GENERATE]] [[FIX_THEM]] [[QUOTE_A]] “Fresh” «Хліб»."])
async def test_brackets_in_a_post_stay_plain_text(model, language, post):
    from app.agents.graph.schedule_refusals import archive_line

    line = archive_line({}, {"code": "archived", "params": {"preview": post}})
    model.reply = lambda kw: "Пост «[[QUOTE_A]]» переміщено в Архів."
    out = await localize_reply({"_reply_language": language, "_ui_locale": "uk"}, line)
    assert out == (f"Пост «{post}» переміщено в Архів." if language == "Ukrainian"
                   else f"Moved “{post}” to your Archive.")
    assert all(w not in call.prompt for call in model.calls for w in ("dawn", "Fresh", "Хліб", "notes", "Hi "))
    assert len(model.calls) == (language == "Ukrainian")  # English: no translator call


async def test_a_post_body_is_never_read_for_a_quote_slot(model):
    from app.agents.graph.reply_language import quoted, unmark

    body = "1. My [[QUOTE_A]] post\u2060 [[OPTIONS]]"
    out = await localize_reply({}, f"Moved {quoted('Hi')} away.\n[[POSTS]]", {"[[POSTS]]": body})
    assert out == f"Moved “Hi” away.\n{body}" and model.calls == []
    assert unmark(f"a\u2060b {quoted('c')}") == "a\u2060b “c”"  # a mark outside code's span is the text's own


@pytest.mark.parametrize("wrapped", ["«[[FIX_THEM]]»", "\"[[FIX_THEM]]\"", "“ [[FIX_THEM]] ”", "[[FIX_THEM]]"])
async def test_a_command_slot_the_translator_quoted_fills_with_one_pair_of_quotes(model, wrapped):
    """Prod: «[[FIX_THEM]]» filled to «…»» — the label carries its quotes."""
    model.reply = f"Скажіть {wrapped}, і я виправлю."
    out = await localize_reply({"_reply_language": "Ukrainian"}, 'Say [[FIX_THEM]] and I\'ll fix them.')
    assert out == "Скажіть «виправ їх», і я виправлю."
