"""Two thread wrong outputs.

(a) "Turn this into a 5-part X thread, exactly these parts, no changes: Part 1: … Part 5: …":
the planner's source_text (its copy of the user's text) kept the "Part N:" labels and
repeated part 3. The keep-every-word check compared the writer's right first draft with
that copy, called the labels and the repeat "missing" and sent it back until the writer
copied both. Now the planner names the user's part labels (their words may be kept or
left out), and a copy that holds any word more often than the user's message this turn
is not checked against. The copy may be of any ONE of the user's own messages in the
session — an earlier turn's paste too ("now make it a thread, keep every word") — each
compared on its own, never pooled.

(b) After "remove part 4" a no-change ask went to the reply agent, which saw the thread
as its short first part only (no '…') and named the wrong part as removed. The reply
agents' listing now shows every part, within a board-wide budget, and names the parts
it leaves out.
"""

import json

from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.kept_words import changed_words_feedback
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.summaries import (
    BOARD_REPLY_RULES,
    PART_PREVIEWS_CHARS,
    build_posts_consult_payload,
    build_posts_summary,
)
from app.agents.shared.turn_quotes import words_within_a_user_text
from tests.support.fakes.graph import FakeCtx, text_event

# The writer slug pinned to a JSON-contract writer.
from tests.test_graph_thread_fit import (  # noqa: F401
    WRITER_SLUG, _free_x_state, _pending, _pinned_model_config,
)

KEEP = "exactly these parts, no changes"
MESSAGE = (
    "Turn this into a 5-part X thread, exactly these parts, no changes: Part 1: Five tools I "
    "use every day. Part 2: 1. Notion for notes. Part 3: 2. Linear for tasks. Part 4: 3. Slack "
    "for team chat. Part 5: 4. Loom for quick videos."
)
PARTS = ["Five tools I use every day.", "1. Notion for notes.", "2. Linear for tasks.",
         "3. Slack for team chat.", "4. Loom for quick videos."]
LABELS = [f"Part {n}:" for n in range(1, 6)]
# The planner's verbatim copy, its labels kept.
COPIED = " ".join(f"{label} {part}" for label, part in zip(LABELS, PARTS))
# The planner's copy: part 3 twice.
COPIED_WRONG = COPIED.replace("Part 3: 2. Linear for tasks.", "Part 3: 2. Linear for tasks.\n"
                              "Part 3: 2. Linear for tasks.")


def _norm(state, source, labels=LABELS):
    return normalize_plan(state, PostPlan(
        brief="the user's thread as written", sub_mode="FROM_TEXT", source_text=source,
        is_thread=True, thread_parts=5, keep_wording=True, keep_wording_quote=KEEP,
        part_labels=labels))


def _thread(parts):
    return json.dumps({"text": parts[0], "parts": parts})


def test_a_copy_with_a_repeated_part_is_not_checked_against():
    state = _free_x_state(_turn_message=MESSAGE)
    norm = _norm(state, COPIED_WRONG)
    assert norm.keep_wording is True and norm.keep_wording_checked is False
    assert changed_words_feedback(norm, PARTS) is None


def test_the_users_part_labels_may_be_left_out_or_kept():
    state = _free_x_state(_turn_message=MESSAGE)
    norm = _norm(state, COPIED)
    assert norm.keep_wording_checked is True and norm.keep_wording_labels == LABELS
    assert changed_words_feedback(norm, PARTS) is None
    assert changed_words_feedback(norm, [f"{l} {p}" for l, p in zip(LABELS, PARTS)]) is None
    # A dropped or an added word is still sent back.
    dropped = [*PARTS[:4], "4. Loom for videos."]
    assert "1 of its words are missing (quick)" in changed_words_feedback(norm, dropped)
    added = [*PARTS, "Follow for more."]
    assert "were added or repeated" in changed_words_feedback(norm, added)
    repeated = [*PARTS[:2], "2. Linear for tasks.\n2. Linear for tasks.", *PARTS[3:]]
    assert "were added or repeated" in changed_words_feedback(norm, repeated)
    # The list's own numbers are not labels: dropping them is sent back.
    unnumbered = [PARTS[0], *(p.split(". ", 1)[1] for p in PARTS[1:])]
    assert "words are missing (1, 2, 3, 4)" in changed_words_feedback(norm, unnumbered)


def test_a_label_not_in_the_users_message_is_not_forgiven():
    state = _free_x_state(_turn_message=MESSAGE)
    norm = _norm(state, COPIED, labels=["Part 1:", "Five tools I use"])
    assert norm.keep_wording_labels == ["Part 1:", "Five tools I use"]
    norm = _norm(state, COPIED, labels=["Tweet 1:"])
    assert norm.keep_wording_labels == []
    assert "missing (part, 1, 2, 3, 4, 5)" in changed_words_feedback(norm, PARTS)


def test_a_text_without_labels_keeps_its_list_numbers():
    """'s create: one part per line, numbered by the user — no labels."""
    message = ("Make this a 5-part X thread, one part per line below, keep my words exactly:\n\n"
               "Five tools I use every day 🧵\n1. Notion for notes\n2. Linear for tasks\n"
               "3. Slack for team chat\n4. Loom for quick videos")
    source = message.split(":\n\n", 1)[1]
    state = _free_x_state(_turn_message=message)
    norm = normalize_plan(state, PostPlan(
        brief="b", sub_mode="FROM_TEXT", source_text=source, is_thread=True, thread_parts=5,
        keep_wording=True, keep_wording_quote="keep my words exactly"))
    assert norm.keep_wording_checked and norm.keep_wording_labels == []
    lines = source.split("\n")
    assert changed_words_feedback(norm, lines) is None
    assert "missing (1, 2, 3, 4)" in changed_words_feedback(
        norm, [lines[0], *(p.split(". ", 1)[1] for p in lines[1:])])


async def test_the_writers_first_draft_is_saved_as_the_users_parts():
    for source in (COPIED, COPIED_WRONG):
        state = _free_x_state(_turn_message=MESSAGE)
        ctx = FakeCtx(state, responses=[_thread(PARTS)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", _norm(state, source), 0)
        assert result["success"] is True and len(ctx.run_calls) == 1
        assert _pending(state)[0]["parts"] == PARTS
        assert "words_note" not in result


def test_words_within_a_user_text_is_a_multiset_compare():
    state = {"_turn_message": MESSAGE}
    assert words_within_a_user_text(state, COPIED)
    assert words_within_a_user_text(state, "\n\n".join(PARTS))
    assert not words_within_a_user_text(state, COPIED_WRONG)
    assert not words_within_a_user_text(state, COPIED + " Follow for more.")
    assert not words_within_a_user_text(state, "")
    # The hand-off brief counts as the user's text with its flag.
    brief = {"_turn_message": "write it", "_handoff_brief": MESSAGE}
    assert not words_within_a_user_text(brief, COPIED)
    assert words_within_a_user_text(brief, COPIED, brief_ok=True)


# --- the copy may be of an earlier user message ---------------

KEEP_NOW = "Now make it a 5-part X thread and keep every word exactly as I wrote it"


def _earlier_norm(earlier, source, labels=LABELS, message=KEEP_NOW):
    state = _free_x_state(_turn_message=message)
    return normalize_plan(state, PostPlan(
        brief="the user's thread as written", sub_mode="FROM_TEXT", source_text=source,
        is_thread=True, thread_parts=5, keep_wording=True, keep_wording_quote="keep every word",
        part_labels=labels), earlier)


def test_a_copy_of_an_earlier_message_is_checked_with_its_labels():
    assert _earlier_norm([], COPIED).keep_wording_checked is False  # this turn alone: no
    norm = _earlier_norm(["thanks!", MESSAGE], COPIED)
    assert norm.keep_wording_checked is True and norm.keep_wording_labels == LABELS
    assert changed_words_feedback(norm, PARTS) is None
    assert "1 of its words are missing (quick)" in changed_words_feedback(
        norm, [*PARTS[:4], "4. Loom for videos."])


def test_a_repeated_part_still_fails_against_an_earlier_message():
    """'s copy (part 3 twice) is not the user's text in any message."""
    norm = _earlier_norm([MESSAGE], COPIED_WRONG)
    assert norm.keep_wording is True and norm.keep_wording_checked is False
    assert changed_words_feedback(norm, PARTS) is None
    # Nor when the user's this-turn message holds the repeated part's words once more.
    norm = _earlier_norm([MESSAGE], COPIED_WRONG, message=KEEP_NOW + " Part 3: 2. Linear")
    assert norm.keep_wording_checked is False


def test_a_copy_pooled_from_two_messages_fails():
    first = "Part 1: Five tools I use every day. Part 2: 1. Notion for notes."
    second = ("Part 3: 2. Linear for tasks. Part 4: 3. Slack for team chat. "
              "Part 5: 4. Loom for quick videos.")
    norm = _earlier_norm([second, first], COPIED)
    assert norm.keep_wording_checked is False
    # A label only in another message is not forgiven by a pooled read either.
    assert _earlier_norm([first], first, labels=["Part 1:", "Part 3:"]).keep_wording_labels == [
        "Part 1:"]
    # Either message alone, copied, is the user's text.
    assert _earlier_norm([second, first], first).keep_wording_checked is True


async def test_an_earlier_turn_paste_is_split_word_for_word_by_code():
    """Turn 1 pastes the text; turn 2 asks for a thread with every word (the
    free-X 280 case): code splits the user's text, no writer runs."""
    from app.agents.graph.pipeline.dispatch import create_dispatch_node
    from tests.test_graph_thread_fit import SOURCE

    events = [
        text_event("user", SOURCE, invocation_id="inv-0"),
        text_event("posts_wf", "Nice text! Want a post from it?", invocation_id="inv-0"),
        # A crafted node input (no invocation id) is never the user's message.
        text_event("user", "User message: " + SOURCE + " " + SOURCE, invocation_id=""),
        text_event("user", "Now make it a 2-part thread and keep every word", invocation_id="inv-1"),
    ]
    state = _free_x_state(_turn_message="Now make it a 2-part thread and keep every word")
    plan = {"brief": "split the user's text", "sub_mode": "FROM_TEXT", "source_text": SOURCE,
            "is_thread": True, "thread_parts": 2, "keep_wording": True,
            "keep_wording_quote": "keep every word"}
    ctx = FakeCtx(state, events=events, invocation_id="inv-1", responses=[])
    out = [ev async for ev in create_dispatch_node(ctx, plan)]
    summary = next(ev.output for ev in reversed(out) if getattr(ev, "output", None))
    assert summary["created"] == 1 and ctx.run_calls == []
    saved = _pending(state)[0]["parts"]
    assert len(saved) > 2 and " ".join(saved) == SOURCE


# A paste of ~900 characters that made no posts, then "keep every word".
PASTE = " ".join(f"Habit {n} is the one that moved my account the most this year, by far."
                 for n in range(1, 13))
KEEP_THREAD = "now make it a thread and keep every word"


async def test_an_earlier_long_paste_reaches_the_planner_whole_and_is_saved_whole():
    """The shared tail cut the paste at 500 characters; the planner's copy of it passed
    the kept-words check (a part of the user's message) and code split and saved a
    thread without the rest under a bare "Created!". The planner now reads the user's
    earlier messages whole, so its copy is the whole paste and every word is saved."""
    from app.agents.graph.pipeline.context import link_context_node
    from app.agents.graph.pipeline.dispatch import create_dispatch_node
    from app.agents.graph.summaries import (
        PLANNER_USER_TEXT_CHARS, TAIL_TEXT_CHARS, build_conversation_tail,
    )
    from app.agents.tools.link_tools.shared import MAX_ARTICLE_LENGTH

    assert 800 < len(PASTE) < 1_000 and PLANNER_USER_TEXT_CHARS == MAX_ARTICLE_LENGTH
    events = [
        text_event("user", PASTE, invocation_id="inv-0"),
        text_event("posts_wf", "Nice text! What should I make from it?", invocation_id="inv-0"),
        text_event("user", KEEP_THREAD, invocation_id="inv-1"),
    ]
    state = _free_x_state(_turn_message=KEEP_THREAD)
    ctx = FakeCtx(state, events=events, invocation_id="inv-1")
    # domain_entry_node's shared tail, read by the router and the other planners: still cut.
    state["_turn_tail"] = build_conversation_tail(ctx.session, exclude_invocation_id="inv-1")
    assert PASTE[:TAIL_TEXT_CHARS] in state["_turn_tail"] and PASTE not in state["_turn_tail"]

    payload = next(ev.output for ev in [e async for e in link_context_node(ctx, None)]
                   if isinstance(getattr(ev, "output", None), str))
    assert f"User: {PASTE}\n" in payload

    # The planner copies the paste as it now reads it; code splits it to the free-X cap.
    plan = {"brief": "the user's text as a thread", "sub_mode": "FROM_TEXT", "source_text": PASTE,
            "is_thread": True, "keep_wording": True, "keep_wording_quote": "keep every word"}
    dispatch_ctx = FakeCtx(state, events=events, invocation_id="inv-1", responses=[])
    out = [ev async for ev in create_dispatch_node(dispatch_ctx, plan)]
    summary = next(ev.output for ev in reversed(out) if getattr(ev, "output", None))
    assert summary["created"] == 1 and dispatch_ctx.run_calls == []
    saved = _pending(state)[0]["parts"]
    assert " ".join(saved) == PASTE and all(len(part) <= 280 for part in saved)
    assert summary["notes"] == []  # no false "words are missing" note


def test_earlier_user_messages_are_the_real_users_whole():
    from app.agents.graph.summaries import earlier_user_messages

    long = "word " * 400
    session = FakeCtx(events=[
        text_event("user", long, invocation_id="inv-0"),
        text_event("posts_wf", "reply", invocation_id="inv-0"),
        text_event("user", "crafted", invocation_id=""),
        text_event("user", "scoped", isolation_scope="w1", invocation_id="inv-0"),
        text_event("user", "this turn", invocation_id="inv-1"),
    ]).session
    assert earlier_user_messages(session, "inv-1") == [long.strip()]


def test_part_labels_from_the_model_are_cleaned():
    assert PostPlan(brief="b", part_labels=None).part_labels == []
    assert PostPlan(brief="b", part_labels=[" Part 1: ", "", 3]).part_labels == ["Part 1:"]


# --- (b) the reply agents see every part ---------------------------------------

AFTER_REMOVE = ["Five tools I use every day.", "1. Notion for notes.", "2. Linear for tasks.",
                "4. Loom for quick videos."]


def _board(*posts):
    return {"posts": list(posts), "archived_posts": [], "_turn_message": "change nothing",
            "_turn_tail": "User: remove part 4\nAssistant: Updated!"}


def test_the_reply_payload_lists_every_part_of_a_thread():
    thread = {"id": "t1", "model": "sonnet", "post": AFTER_REMOVE[0], "parts": AFTER_REMOVE,
              "is_thread": True}
    payload = build_posts_consult_payload(_board(thread))
    assert "THREAD (4 parts)" in payload
    for n, part in enumerate(AFTER_REMOVE, 1):
        assert f"    part {n}: {part}" in payload
    assert "not shown" in payload  # the legend says what the marker means
    # Routers and planners keep the first-part preview.
    assert "part 2:" not in build_posts_summary(_board(thread))


def test_parts_past_the_board_budget_are_named_not_shown():
    part = "x" * 300  # a 150-char preview each, with its '…'
    count = PART_PREVIEWS_CHARS // 151 + 10
    thread = {"id": "t1", "model": "sonnet", "post": part, "parts": [part] * min(count, 25),
              "is_thread": True}
    other = {"id": "t2", "model": "sonnet", "post": part, "parts": [part] * 25, "is_thread": True}
    other_two = {**other, "id": "t3"}
    summary = build_posts_summary(_board(thread, other, other_two), every_part=True)
    assert len(summary) < PART_PREVIEWS_CHARS + 6_000
    assert "not shown" in summary.split("Active posts")[1].split("[3]")[1]
    # Each thread's first part is always shown.
    assert summary.count("    part 1: ") == 3


def test_the_reply_rules_put_the_listing_over_the_conversation():
    assert "a part it does not show" in BOARD_REPLY_RULES
    assert "never what the conversation says was" in BOARD_REPLY_RULES


# --- r4: the copy must cover the user's message, not only add nothing to it ---------

# qa's case: a short earlier paste (4 sentences and a closing "Done."), then "now make it
# a thread and keep every word" on free X. The planner's copy dropped "Done."; it added no
# word, so it was checked against and the thread was saved without it under "Created!".
SENTENCES = ("I rebuilt my morning routine from scratch this autumn and it changed how I work. "
             "First I stopped checking my phone for the first hour after waking up every day. "
             "Then I moved deep work to the two hours before lunch, with no meetings at all. "
             "Finally I started writing a short plan every evening, so mornings start fast.")
DONE_PASTE = SENTENCES + " Done."


def _paste_norm(earlier, source, message=KEEP_THREAD):
    state = _free_x_state(_turn_message=message)
    return state, normalize_plan(state, PostPlan(
        brief="the user's text as a thread", sub_mode="FROM_TEXT", source_text=source,
        is_thread=True, keep_wording=True, keep_wording_quote="keep every word"), earlier)


async def test_a_copy_that_drops_the_pastes_closing_word_is_noted():
    assert 300 < len(DONE_PASTE) < 400
    state, norm = _paste_norm(["thanks", DONE_PASTE], SENTENCES)
    assert norm.keep_wording_checked is True and norm.keep_wording_left_out == ["done"]
    ctx = FakeCtx(state, responses=[])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
    assert result["success"] is True and ctx.run_calls == []  # still split by code
    assert " ".join(_pending(state)[0]["parts"]) == SENTENCES
    assert result["words_note"] == (
        'You asked to keep every word, but 1 of your words is not in the post: "done".')
    # The whole paste copied: nothing left out, no note.
    state, norm = _paste_norm([DONE_PASTE], DONE_PASTE)
    assert norm.keep_wording_left_out == []
    result = await run_one_post(FakeCtx(state, responses=[]), WRITER_SLUG, "BASE", norm, 0)
    assert "words_note" not in result


def test_the_users_instruction_around_their_text_may_be_left_out():
    # Before the text, in an earlier paste.
    lead = f"Hold on, don't write anything yet. Here is my text: {DONE_PASTE}"
    assert _paste_norm([lead], DONE_PASTE)[1].keep_wording_left_out == []
    # After the text, when it holds the ask ("keep every word") this turn.
    message = f"{DONE_PASTE}\n\nMake it a thread please, and keep every word. Thanks!"
    assert _paste_norm([], DONE_PASTE, message=message)[1].keep_wording_left_out == []
    # After the text without the ask, it may be the text's own closing: named.
    tail = f"{DONE_PASTE} What do you think?"
    assert _paste_norm([tail], DONE_PASTE)[1].keep_wording_left_out == ["what", "do", "you", "think"]
    # A sentence dropped from the middle is named too.
    from collections import Counter

    dropped = "Then I moved deep work to the two hours before lunch, with no meetings at all. "
    middle = SENTENCES.replace(dropped, "") + " Done."
    left = _paste_norm([DONE_PASTE], middle)[1].keep_wording_left_out
    assert Counter(left) == Counter(dropped.casefold().replace(",", "").replace(".", "").split())


def test_part_labels_and_cabfd92e_stay_as_they_were():
    from app.agents.shared.turn_quotes import words_left_out

    # The labels kept or left out of the copy: nothing is named.
    assert _norm(_free_x_state(_turn_message=MESSAGE), COPIED).keep_wording_left_out == []
    unlabelled = "\n".join(PARTS)
    norm = _norm(_free_x_state(_turn_message=MESSAGE), unlabelled)
    assert norm.keep_wording_checked and norm.keep_wording_left_out == []
    # 's copy (part 3 twice) is no user text's words: not checked, nothing named.
    norm = _norm(_free_x_state(_turn_message=MESSAGE), COPIED_WRONG)
    assert norm.keep_wording_checked is False and norm.keep_wording_left_out == []
    assert words_left_out({"_turn_message": MESSAGE}, COPIED_WRONG) is None
    # The earlier-paste split (the free-X case) covers its paste: no note.
    assert _earlier_norm([MESSAGE], COPIED).keep_wording_left_out == []


# --- r5: a copy not checked against still has its saved post read -------------------

# qa's case: a ~570-word paste that repeats sentences and closes with "Done.", then "now
# make it a thread and keep every word". The planner's copy held a sentence once more than
# the paste (not checked against), the writer dropped "Done." and it was saved under a
# bare "Created!" (keep_wording=True/False left_out=0).
LOOP = [f"Week {n} I wrote every morning before work and posted once at noon." for n in range(1, 9)]
REPEATED = [*LOOP, "Consistency beat every clever trick I tried.",
            *LOOP, "Consistency beat every clever trick I tried.", *LOOP,
            "Consistency beat every clever trick I tried.", *LOOP,
            "Consistency beat every clever trick I tried.", *LOOP[:5]]
LONG_PASTE = " ".join([*REPEATED, *LOOP[:4]]) + " Done."


def _long_norm(source):
    state = _free_x_state(_turn_message=KEEP_THREAD)
    return state, normalize_plan(state, PostPlan(
        brief="the user's text as a thread", sub_mode="FROM_TEXT", source_text=source,
        is_thread=True, keep_wording=True, keep_wording_quote="keep every word"),
        ["thanks", LONG_PASTE])


def _sentence_parts(text):
    """The writer's thread: sentences packed into parts of at most 280 characters."""
    parts = [""]
    for sentence in text.replace(". ", ".\n").split("\n"):
        if parts[-1] and len(parts[-1]) + 1 + len(sentence) > 280:
            parts.append("")
        parts[-1] = f"{parts[-1]} {sentence}".strip()
    return parts


async def test_an_unchecked_copys_saved_post_that_drops_done_is_noted():
    assert 550 <= len(LONG_PASTE.split()) <= 600
    sentences = LONG_PASTE.removesuffix(" Done.")
    copy = f"{LOOP[0]} {sentences}"  # the planner repeated a sentence once more
    for saved in (sentences, copy):  # the writer kept the paste, or the planner's repeat too
        state, norm = _long_norm(copy)
        assert norm.keep_wording is True and norm.keep_wording_checked is False
        parts = _sentence_parts(saved)
        ctx = FakeCtx(state, responses=[_thread(parts)])
        result = await run_one_post(ctx, WRITER_SLUG, "BASE", norm, 0)
        assert result["success"] is True and len(ctx.run_calls) == 1  # never sent back or split
        assert _pending(state)[0]["parts"] == parts
        assert result["words_note"] == (
            'You asked to keep every word, but 1 of your words is not in the post: "done".')
    # The writer kept every word: no note.
    state, norm = _long_norm(copy)
    result = await run_one_post(FakeCtx(state, responses=[_thread(_sentence_parts(LONG_PASTE))]),
                                WRITER_SLUG, "BASE", norm, 0)
    assert "words_note" not in result


async def test_cabfd92e_saved_right_gets_no_note_and_a_dropped_word_is_named():
    """Labels and a planner-repeated part, saved right (already asserted with no
    note above, labels left out); with the labels kept, no note either; a word the writer
    dropped from the user's message is named."""
    for saved in ([f"{l} {p}" for l, p in zip(LABELS, PARTS)], [*PARTS[:4], "4. Loom for videos."]):
        state = _free_x_state(_turn_message=MESSAGE)
        norm = _norm(state, COPIED_WRONG)
        assert norm.keep_wording_checked is False
        result = await run_one_post(FakeCtx(state, responses=[_thread(saved)]), WRITER_SLUG,
                                    "BASE", norm, 0)
        assert result["success"] is True
        if "quick" not in saved[-1]:
            assert result["words_note"].endswith('not in the post: "quick".')
        else:
            assert "words_note" not in result
