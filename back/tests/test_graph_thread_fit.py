"""A thread under a per-part cap never dead-ends.

Create: a free X account (280 per part) asking for a thread of a 10-item list
failed 5/5 writer attempts and got "Failed: could not fit post within character
limit." A thread can always carry more parts: an unfixed count is told to split,
a user-fixed count is relaxed after RELAX_AFTER over-cap attempts, and when every
attempt still ran over, the closest one is saved split to fit, the reply saying
what differs.

Edit: a thread edit with nothing capping it (no account) that left a part past
the 500 default replied a bare "Updated!"; it now names the part.
"""

import asyncio

import pytest

from app.agents import model_config
from app.agents.graph.finalize import edit_finalize_node
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import EditOperation, PostPlan
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_fit import RELAX_AFTER, split_to_fit
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.turn_notes import soft_accept_notes
from app.agents.graph.pipeline.writers import CHAR_LIMIT_FAILURE
from app.services.post_length import post_length
from tests.support.fakes.graph import FakeCtx

WRITER_SLUG = "sonnet"
ITEMS = [f"{n}. Plugin number {n} does one useful thing for your daily work" + " well" * 20
         for n in range(1, 11)]


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """The writer slug resolves to a JSON-contract writer (as test_graph_dispatch_writer_loop)."""
    model_config.reset_model_configs()
    monkeypatch.setattr(model_config, "_model_configs",
                        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _free_x_state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": [],
             "post_type": {"name": "Thread", "slug": "thread"},
             "social_connection_platform": "x", "_social_connection_data": {"verified_type": None}}
    state.update(extra)
    return state


def _thread(parts):
    import json
    return json.dumps({"text": parts[0], "parts": parts})


def _pending(state):
    return [v for k, v in state.items() if k.startswith("_pending_post:")]


def _norm(state, parts=None):
    return normalize_plan(state, PostPlan(brief="a top-10 list of plugins", is_thread=True,
                                          thread_parts=parts))


class TestCreate:
    def test_free_x_caps_a_thread_hard_at_280(self):
        norm = _norm(_free_x_state())
        assert norm.char_limit == 280 and norm.char_limit_is_default is False

    async def test_an_unfixed_count_is_told_to_split_into_more_parts(self):
        state = _free_x_state()
        too_long = ["Top 10 plugins", "\n".join(ITEMS[:5]), "\n".join(ITEMS[5:])]
        fits = ["Top 10 plugins", *ITEMS]
        ctx = FakeCtx(state, responses=[_thread(too_long), _thread(fits)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state), 0)
        assert result["success"] is True and "fit_note" not in result
        retry = ctx.run_calls[1]["node_input"]
        assert "Part 2:" in retry and "across MORE parts" in retry
        # The writer sees every part it wrote, not part 1 alone.
        assert "[Part 3]" in retry
        saved = _pending(state)[0]["parts"]
        assert len(saved) == 11 and all(post_length("x", p) <= 280 for p in saved)

    async def test_a_fixed_count_is_relaxed_after_repeated_over_cap_attempts(self):
        state = _free_x_state()
        too_long = ["Top 10 plugins", "\n".join(ITEMS[:5]), "\n".join(ITEMS[5:])]
        fits = ["Top 10 plugins", *ITEMS]
        ctx = FakeCtx(state, responses=[_thread(too_long)] * RELAX_AFTER + [_thread(fits)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state, 3), 0)
        assert result["success"] is True
        assert len(ctx.run_calls) == RELAX_AFTER + 1
        assert "You MAY use more parts than 3" in ctx.run_calls[RELAX_AFTER]["node_input"]
        assert "MAY use more" not in ctx.run_calls[1]["node_input"]
        assert result["fit_note"].startswith("You asked for 3 parts;")
        assert "this thread has 11" in result["fit_note"]
        assert len(_pending(state)[0]["parts"]) == 11

    @pytest.mark.parametrize("asked", [3, None])
    async def test_every_attempt_over_saves_the_closest_split_to_fit(self, asked):
        state = _free_x_state()
        closest = ["Top 10 plugins", "\n".join(ITEMS[:5]), "\n".join(ITEMS[5:])]
        worse = ["Top 10 plugins" + " filler" * 60, "\n".join(ITEMS[:5]), "\n".join(ITEMS[5:])]
        ctx = FakeCtx(state, responses=[_thread(closest)] + [_thread(worse)] * (MAX_ATTEMPTS - 1))
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state, asked), 0)
        assert result["success"] is True
        saved = _pending(state)[0]["parts"]
        assert all(post_length("x", p) <= 280 for p in saved)
        # Every item kept, in order, from the closest attempt.
        assert [p for p in saved if p != "Top 10 plugins"] == ITEMS
        assert "split where they break" in result["fit_note"]
        assert ("You asked for 3 parts" in result["fit_note"]) is (asked is not None)
        assert result["fit_note"] in soft_accept_notes([result])

    async def test_a_single_post_over_a_hard_cap_still_fails(self):
        state = _free_x_state(post_type={"name": "Post", "slug": "post"})
        norm = normalize_plan(state, PostPlan(brief="pricing"))
        ctx = FakeCtx(state, responses=['{"text": "' + "x" * 300 + '", "parts": null}'] * MAX_ATTEMPTS)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
        assert result == {"success": False, "reason": CHAR_LIMIT_FAILURE}
        assert _pending(state) == []


class TestSplitToFit:
    def test_a_list_breaks_at_its_lines_and_keeps_fitting_parts_whole(self):
        fitted = split_to_fit(["Intro", "\n".join(ITEMS[:3])], 280, "x")
        assert fitted == ["Intro", *ITEMS[:3]]

    def test_x_counts_a_link_as_23(self):
        url = "https://example.com/" + "a" * 200
        assert split_to_fit([f"See {url} now"], 280, "x") == [f"See {url} now"]

    def test_a_word_longer_than_the_cap_is_cut(self):
        assert [len(p) for p in split_to_fit(["y" * 600], 280, None)] == [280, 280, 40]

    def test_past_the_thread_maximum_is_none(self):
        assert split_to_fit(["z" * 280 * 26], 280, None) is None


def _thread_state(parts, **extra):
    state = {"posts": [{"id": "t1", "post": parts[0], "parts": list(parts), "is_thread": True,
                        "model": WRITER_SLUG}], "archived_posts": [],
             "mode": {"name": "Auto", "slug": "auto"}}
    state.update(extra)
    return state


def _apply(state, ops):
    event = asyncio.run(thread_apply_node(FakeCtx(state), ThreadEditPlan(operations=ops, rewrites_wording=True)))
    return event.output


class TestEdit:
    def test_a_thread_edit_with_no_cap_names_a_part_past_the_default(self):
        state = _thread_state(["Intro", "Short", "End"])
        summary = _apply(state, [ThreadOperation(action="edit", post_id="t1", index=2, content="w" * 556)])
        assert summary["updated"] == 1
        assert summary["over_default"] == [{"post": None, "part": 2, "length": 556}]

    def test_an_untouched_long_part_is_not_named(self):
        state = _thread_state(["Intro", "v" * 600, "End"])
        summary = _apply(state, [ThreadOperation(action="edit", post_id="t1", index=1, content="Hi")])
        assert "over_default" not in summary

    def test_a_configured_limit_is_not_the_default(self):
        state = _thread_state(["Intro", "Short", "End"], char_limit=1000)
        summary = _apply(state, [ThreadOperation(action="edit", post_id="t1", index=2, content="w" * 556)])
        assert "over_default" not in summary

    def test_a_platform_cap_is_held_by_the_replan_not_named(self):
        """Hard caps on edits are enforced before apply: over 500 on Threads re-plans."""
        state = _thread_state(["Intro", "Short", "End"], social_connection_platform="threads")
        summary = _apply(state, [ThreadOperation(action="edit", post_id="t1", index=2, content="w" * 556)])
        assert "over_default" not in summary and summary.get("error")

    async def test_a_thread_content_edit_with_no_cap_names_its_long_part(self):
        state = _thread_state(["Intro", "Short", "End"])
        ctx = FakeCtx(state, responses=[_thread(["Intro!", "u" * 525, "End!"])])
        op = EditOperation(post_id="t1", op="rewrite", instruction="expand part 2")
        result = await _run_edit_op(ctx, op, 0)
        assert result["kind"] == "updated"
        assert result["over_default"] == [{"post": None, "part": 2, "length": 525}]

    def test_the_reply_names_the_part_and_bills(self):
        ctx = FakeCtx({})
        event = asyncio.run(edit_finalize_node(ctx, {
            "updated": 1, "failed": 0,
            "over_default": [{"post": None, "part": 2, "length": 556},
                             {"post": None, "part": 3, "length": 525}],
        }))
        message = event.content.parts[0].text
        assert message.startswith(
            "Updated — part 2 (556 characters), part 3 (525 characters) are longer than the "
            "default maximum of 500.")
        assert "_noop" not in ctx.state


SOURCE = " ".join(
    f"Tool {n} is fast and reliable, so you spend less time on chores." for n in range(1, 11)
)
ASK = "Turn my text into a 2-part thread and keep every word exactly as I wrote it: " + SOURCE


def _words_norm(state, parts=2, keep=True, is_thread=True):
    state.setdefault("_turn_message", ASK)
    return normalize_plan(state, PostPlan(
        brief="split the user's text", sub_mode="FROM_TEXT", source_text=SOURCE,
        is_thread=is_thread, thread_parts=parts, keep_wording=keep,
        keep_wording_quote="keep every word" if keep else ""))


def _every_word_kept(saved):
    from app.agents.graph.pipeline.kept_words import missing_words
    return missing_words(SOURCE, saved) == []


class TestKeepWording:
    """'keep every word' in a 2-part thread on free X got two
    280-character parts holding half the text and a bare 'Created!'."""

    def test_the_flag_needs_the_users_words_and_their_text(self):
        assert _words_norm(_free_x_state()).keep_wording is True
        state = _free_x_state(_turn_message="Turn my text into a thread: " + SOURCE)
        assert _words_norm(state).keep_wording is False
        state = _free_x_state(_turn_message=ASK)
        norm = normalize_plan(state, PostPlan(brief="b", is_thread=True, keep_wording=True,
                                              keep_wording_quote="keep every word"))
        assert norm.keep_wording is False

    async def test_a_named_count_too_small_gets_more_parts_with_every_word(self):
        state = _free_x_state()
        ctx = FakeCtx(state, responses=[])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 2), 0)
        assert result["success"] is True and ctx.run_calls == []
        saved = _pending(state)[0]["parts"]
        assert len(saved) > 2 and all(post_length("x", p) <= 280 for p in saved)
        assert " ".join(saved) == SOURCE
        assert result["fit_note"] == (
            f"You asked for 2 parts; to keep every word within 280 characters per part, "
            f"this thread has {len(saved)}.")
        assert "words_note" not in result

    async def test_no_count_named_is_simply_more_parts_and_a_plain_created(self):
        state = _free_x_state()
        result = await run_one_post(FakeCtx(state, responses=[]), WRITER_SLUG, "BASE",
                                    _words_norm(state, None), 0)
        assert result["success"] is True and " ".join(_pending(state)[0]["parts"]) == SOURCE
        assert soft_accept_notes([result]) == []

    async def test_a_count_that_holds_the_text_is_the_writers_and_dropped_words_are_rejected(self):
        state = _free_x_state()
        sentences = SOURCE.split(". ")
        shortened = ["Tool 1 is fast.", "Tool 2 is reliable."] + ["Tool 3."] * 3
        whole = [". ".join(sentences[i:i + 2]) + ("." if i + 2 < len(sentences) else "")
                 for i in range(0, len(sentences), 2)]
        assert len(whole) == 5 and _every_word_kept(whole)
        ctx = FakeCtx(state, responses=[_thread(shortened), _thread(whole)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 5), 0)
        assert result["success"] is True and len(ctx.run_calls) == 2
        retry = ctx.run_calls[1]["node_input"]
        assert "keep every word" in retry and "missing" in retry
        assert _pending(state)[0]["parts"] == whole
        assert soft_accept_notes([result]) == []

    async def test_a_writer_that_keeps_shortening_is_replaced_by_the_split_text(self):
        state = _free_x_state()
        shortened = ["Tool 1 is fast.", "Tool 2 is reliable."] + ["Tool 3."] * 3
        ctx = FakeCtx(state, responses=[_thread(shortened)] * MAX_ATTEMPTS)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 5), 0)
        assert len(ctx.run_calls) == RELAX_AFTER
        saved = _pending(state)[0]["parts"]
        assert " ".join(saved) == SOURCE and len(saved) < 5
        assert "words_note" not in result and "You asked for 5 parts" in result["fit_note"]

    async def test_a_single_post_shortened_to_the_chats_length_says_so(self):
        # Only a length the user set still shortens kept text; a network's never does.
        state = _free_x_state(post_type={"name": "Post", "slug": "post"}, char_limit=280)
        norm = _words_norm(state, None, is_thread=False)
        ctx = FakeCtx(state, responses=['{"text": "Ten tools that save time.", "parts": null}'])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
        assert result["success"] is True
        # Cut to fit, with a few words of the writer's: changed, not only shortened.
        assert result["words_note"].startswith(
            "You asked to keep every word, but your text was changed to fit the "
            "280-character limit:")
        assert result["words_note"] in soft_accept_notes([result])

    async def test_without_the_request_a_shortened_thread_says_nothing_new(self):
        state = _free_x_state()
        norm = _words_norm(state, 2, keep=False)
        ctx = FakeCtx(state, responses=[_thread(["Tool 1 is fast.", "Tool 2 is reliable."])])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
        assert result["success"] is True and "words_note" not in result


def test_missing_words_counts_each_occurrence_and_ignores_case_punctuation_and_additions():
    from app.agents.graph.pipeline.kept_words import missing_words
    assert missing_words("Ship it. Ship it now!", ["🧵 1/2 ship IT, ship", "it — now"]) == []
    assert missing_words("Ship it. Ship it now!", ["Ship it now"]) == ["ship", "it"]


def _hooked(parts):
    """``parts`` with the writer's hook: the user's 3rd sentence copied on top of part 1."""
    hook = SOURCE.split(". ")[2] + "."
    return [f"{hook}\n\n{parts[0]}", *parts[1:]]


def _whole_in(count):
    sentences = [s if s.endswith(".") else s + "." for s in SOURCE.split(". ")]
    size = -(-len(sentences) // count)
    return [" ".join(sentences[i:i + size]) for i in range(0, len(sentences), size)]


class TestKeepWordingAdded:
    """keep-every-word into a thread that fits the named count —
    the writer copied one of the user's sentences to the top of part 1 as a hook, and
    the saved thread held it twice. Added or repeated words are rejected like dropped ones."""

    def test_added_words_counts_a_repeat_and_skips_part_numbers(self):
        from app.agents.graph.pipeline.kept_words import added_words
        source = "Ship it. Ship it now!"
        assert added_words(source, ["1/2 Ship it.", "(2/2) Ship it now!"]) == []
        assert added_words(source, ["Ship it now! Ship it.", "Ship it now!"]) == ["ship", "it", "now"]
        assert added_words(source, ["Ship it. 🧵 #launch", "Ship it now!"]) == ["launch"]

    async def test_a_repeated_sentence_is_rejected_and_the_exact_text_saved(self):
        state = _free_x_state()
        whole = _whole_in(5)
        assert len(whole) == 5 and _every_word_kept(whole)
        ctx = FakeCtx(state, responses=[_thread(_hooked(whole)), _thread(whole)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 5), 0)
        assert result["success"] is True and len(ctx.run_calls) == 2
        retry = ctx.run_calls[1]["node_input"]
        assert "added or repeated" in retry and "missing" not in retry.split("Your previous")[0]
        assert _pending(state)[0]["parts"] == whole
        assert "words_note" not in result and soft_accept_notes([result]) == []

    async def test_a_writer_that_keeps_adding_is_replaced_by_the_split_text(self):
        state = _free_x_state()
        ctx = FakeCtx(state, responses=[_thread(_hooked(_whole_in(5)))] * MAX_ATTEMPTS)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 5), 0)
        assert len(ctx.run_calls) == RELAX_AFTER
        assert " ".join(_pending(state)[0]["parts"]) == SOURCE
        assert "words_note" not in result

    async def test_out_of_attempts_on_the_count_saves_the_users_text_not_an_added_one(self):
        # The count check runs first: a 4-part reply with a hook is never saved as it is.
        state = _free_x_state()
        ctx = FakeCtx(state, responses=[_thread(_hooked(_whole_in(4)))] * MAX_ATTEMPTS)
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _words_norm(state, 5), 0)
        assert result["success"] is True and len(ctx.run_calls) == MAX_ATTEMPTS
        assert " ".join(_pending(state)[0]["parts"]) == SOURCE
        assert "words_note" not in result

    async def test_a_saved_post_with_added_words_says_so(self):
        # A single post over the chat's own length is the writer's: whatever it adds is said, never silent.
        state = _free_x_state(post_type={"name": "Post", "slug": "post"}, char_limit=280)
        norm = _words_norm(state, None, is_thread=False)
        added = '{"text": "Big news. Tool 1 is fast and reliable, so you spend less time on chores.", "parts": null}'
        result = await run_one_post(FakeCtx(state, responses=[added]), WRITER_SLUG, "BASE", norm, 0)
        assert result["success"] is True
        assert result["words_note"].startswith("You asked to keep every word, but your text was changed")
        assert result["words_note"].endswith("and it has 2 words that are not in your text.")

    def test_the_writer_brief_asks_for_the_text_as_written_with_no_hook(self):
        from app.agents.graph.pipeline.briefs import build_brief
        state = _free_x_state()
        brief = build_brief(state, _words_norm(state, 5), 0, 1, None, "", "", "", "")
        assert "word for word" in brief and "No hook" in brief
        assert "Part 1 is the hook" not in brief
        # Without keep, option 0 of a FROM_TEXT plan is the faithful one — the
        # source's own opening as part 1, no new hook; a later option is a thread of its own.
        state = _free_x_state()
        faithful = build_brief(state, _words_norm(state, 5, keep=False), 0, 1, None, "", "", "", "")
        assert "faithful source layout" in faithful and "Part 1 is the hook" not in faithful
        state = _free_x_state()
        later = build_brief(state, _words_norm(state, 5, keep=False), 1, 2, None, "", "", "", "")
        assert "## Thread\n" in later and "faithful source layout" not in later


class TestOwnTextLanguage:
    """A Ukrainian keep-every-word turn on an account posting in English
    saved the user's own Ukrainian text, and the reply still said "Written in
    English, the language of your @… posts". The user's text is in its own language:
    no language is stamped on it and the account's line is not added."""

    UK_SOURCE = " ".join(
        f"Інструмент {n} швидкий і надійний, тож ви витрачаєте менше часу на рутину."
        for n in range(1, 11)
    )

    def _state(self):
        from datetime import datetime, timezone

        from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
        return _free_x_state(**{
            "language": [], "models": {"slug": WRITER_SLUG},
            "_turn_message": "Зроби з мого тексту тред і збережи кожне слово: " + self.UK_SOURCE,
            TURN_LANGUAGE_KEY: "Ukrainian", REPLY_LANGUAGE_KEY: "Ukrainian",
            "social_connection_id": "00000000-0000-0000-0000-000000000001",
            "social_connection_username": "someone",
            "_social_connection_data": {
                "verified_type": None, "posting_language": "English",
                "posting_language_at": datetime.now(timezone.utc).isoformat(),
            },
        })

    def _plan(self):
        return {"brief": "split the user's text", "sub_mode": "FROM_TEXT",
                "source_text": self.UK_SOURCE, "is_thread": True, "keep_wording": True,
                "keep_wording_quote": "збережи кожне слово"}

    def test_the_plan_still_names_the_accounts_language(self):
        state = self._state()
        norm = normalize_plan(state, PostPlan(**self._plan()))
        assert norm.languages == ["English"] and norm.sticky_language == "English"

    async def test_the_users_own_text_is_saved_with_no_language_and_no_account_line(self):
        from app.agents.graph.pipeline.dispatch import create_dispatch_node

        state = self._state()
        ctx = FakeCtx(state, responses=[])
        events = [ev async for ev in create_dispatch_node(ctx, self._plan())]
        summary = next(ev.output for ev in reversed(events) if getattr(ev, "output", None))
        assert summary["created"] == 1 and ctx.run_calls == []
        saved = _pending(state)[0]
        assert " ".join(saved["parts"]) == self.UK_SOURCE
        assert "language" not in saved
        assert summary["sticky_language"] is None and summary["sticky_account"] is None

    async def test_a_written_post_keeps_the_accounts_line(self):
        from app.agents.graph.pipeline.dispatch import create_dispatch_node

        state = self._state()
        plan = {**self._plan(), "keep_wording": False, "keep_wording_quote": ""}
        ctx = FakeCtx(state, responses=[_thread(["Tool 1 is fast.", "Tool 2 is reliable."])])
        summary = next(ev.output for ev in reversed(
            [ev async for ev in create_dispatch_node(ctx, plan)]) if getattr(ev, "output", None))
        assert summary["created"] == 1
        assert (summary["sticky_language"], summary["sticky_account"]) == ("English", "someone")
