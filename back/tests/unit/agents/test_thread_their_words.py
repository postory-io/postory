"""The user's own text for a thread's part is applied as they gave it — only when the planner flags the
operation (``their_words``) AND code finds its text whole in this turn's message. No model call."""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline import thread_caps
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_kept_words import KEPT_AS_WRITTEN, THEIR_PARTS_KEY, changed_words
from app.agents.graph.pipeline.thread_profile import new_wording_posts
from app.agents.graph.pipeline.thread_rewrites import rewrite_targets
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.thread_spacing import single_spaced_plan
from app.agents.graph.pipeline.thread_their_words import is_theirs, their_text, with_their_text
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

OLD = "Our careful launch took nine months, and the team learned plenty about patience on the way."
FIRST = "We shipped the launch. It took nine months."
SECOND = "Patience was the whole lesson."
SPLIT = f"Split post 1 into exactly two short thread parts. First part: {FIRST} Second part: {SECOND}"


def _op(action="edit", content=FIRST, theirs=True, index=1, **extra):
    return ThreadOperation(action=action, post_id="t1", index=index if action == "edit" else 0, content=content,
                           their_words=theirs, **extra)


def _plan(*ops, **extra):
    return ThreadEditPlan(operations=list(ops), **extra)


def _ctx(message, parts=(OLD,), responses=None, **state):
    state = {"posts": [{"id": "t1", "post": parts[0], "parts": list(parts) if len(parts) > 1 else None,
                        "is_thread": len(parts) > 1}],
             "archived_posts": [], "selected_post_id": "t1", "_turn_message": message, **state}
    return FakeCtx(state, responses=responses) if responses else FakeCtx(state)


def _parts(ctx):
    post = ctx.state["posts"][0]
    return post.get("parts") or [post["post"]]


async def _run(ctx, plan):
    return (await thread_apply_node(ctx, plan)).output


async def test_the_seen_split_applies_both_texts_one_an_edit_one_a_new_part():
    ctx = _ctx(SPLIT)
    out = await _run(ctx, _plan(_op(), _op("add", SECOND)))
    assert out["updated"] == 2 and not out.get("error")
    assert _parts(ctx) == [FIRST, SECOND]
    assert not [c for c in ctx.run_calls if c["run_id"].startswith("thread-plan")]  # no re-plan
    assert ctx.state[THEIR_PARTS_KEY] is None


async def test_both_existing_parts_replaced_and_the_untouched_one_keeps_its_words():
    parts = ("One old opening line.", "Two old middle line.", "Three stays as it is.")
    ctx = _ctx(f'Replace part 1 with "{FIRST}" and part 2 with "{SECOND}"', parts)
    out = await _run(ctx, _plan(_op(), _op(content=SECOND, index=2)))
    assert out["updated"] == 2 and _parts(ctx) == [FIRST, SECOND, parts[2]]


async def test_an_edit_of_another_part_beside_it_is_still_held_to_the_users_words():
    parts = ("One old opening line.", "Two old middle line.")
    plan = _plan(_op(), _op(content="Two brand new line.", theirs=False, index=2))
    ctx = _ctx(f"First part: {FIRST}", parts, responses=[plan])
    assert (await _run(ctx, plan))["error"] == KEPT_AS_WRITTEN
    assert _parts(ctx) == list(parts)


@pytest.mark.parametrize("content", [
    "We shipped our launch. It took nine months.",           # a word changed
    "We shipped the launch, it took nine months.",           # punctuation changed
    "We shipped the launch. It took nine",                   # its tail trimmed
    "shipped the launch. It took nine months.",              # its head trimmed
    "The launch is live and nine months are behind us.",     # made up
])
async def test_the_flag_without_an_exact_copy_is_refused(content):
    plan = _plan(_op(content=content), _op("add", SECOND))
    ctx = _ctx(SPLIT, responses=[plan])
    assert (await _run(ctx, plan))["error"] == KEPT_AS_WRITTEN
    assert _parts(ctx) == [OLD]
    (call,) = ctx.run_calls
    assert call["run_id"] == "thread-plan-words" and "their_words=true" in call["node_input"]


async def test_an_exact_copy_without_the_flag_is_refused():
    plan = _plan(_op(theirs=False), _op("add", SECOND, theirs=False))
    ctx = _ctx(SPLIT, responses=[plan])
    assert (await _run(ctx, plan))["error"] == KEPT_AS_WRITTEN
    assert _parts(ctx) == [OLD]


async def test_a_missed_flag_the_replan_sets_applies():
    ctx = _ctx(SPLIT, responses=[_plan(_op(), _op("add", SECOND))])
    assert (await _run(ctx, _plan(_op(theirs=False), _op("add", SECOND))))["updated"] == 2
    assert _parts(ctx) == [FIRST, SECOND]


async def test_add_x_to_part_1_with_x_alone_is_refused():
    line = "We shipped the launch"
    plan = _plan(_op(content=line, theirs=False))
    ctx = _ctx(f"Add {line} to part 1", (OLD, "Part two."), responses=[plan])
    assert (await _run(ctx, plan))["error"] == KEPT_AS_WRITTEN
    # The flag misread on it too: the words go on past the copy, so it is no whole text.
    assert changed_words(ctx.state, _plan(_op(content=line))) != {}


def _theirs(message, content, **extra):
    return their_text({"_turn_message": message, **extra}, _op(content=content))


def test_the_copy_is_whitespace_and_case_tolerant_and_the_users_characters_are_saved():
    message = "First part: Hello  there\nfriends — all of you!\nSecond part: Bye"
    state = {"_turn_message": message, "posts": [{"id": "t1", "post": OLD}]}
    plan = with_their_text(state, _plan(_op(content="hello there friends — all of you!"), _op("add", "Bye")))
    assert [op.content for op in plan.operations] == ["Hello  there\nfriends — all of you!", "Bye"]
    assert all(is_theirs(state, op) for op in plan.operations)
    assert _theirs(message, "Hello there friends - all of you!") is None   # the dash changed
    assert _theirs(message, "Hello there") == "Hello  there"               # a line of its own
    assert single_spaced_plan(state, plan) == plan                         # their spacing stays


@pytest.mark.parametrize("message, content, whole", [
    ("Change part 1 to Hello world.", "Hello world.", True),
    ("Change part 1 to Hello world.", "Hello world", True),
    ("Make part 1 say «Привіт усім» і заплануй", "Привіт усім", True),
    ('Part 1: "Hi. Bye." and post it', "Hi. Bye.", True),
    ('Part 1: "Hi. Bye." and post it', "Hi.", False),        # trimmed inside the quotes
    ('Part 1: "Hi. Bye." and post it', "Bye.", False),
    ("Part 1: go to postory.io now", "go to postory", False),
    ("Part 1: concatenate", "cat", False),
    ("Part 1: one two three", "one two", False),
    ("Part 1: launch day 🚀 part 2: rest", "launch day 🚀", True),
    ("第一部分：你好，世界。第二部分：再见。", "你好，世界。", True),
    ("Part 1: anything", "", False),
])
def test_the_copy_is_one_whole_text(message, content, whole):
    assert (_theirs(message, content) is not None) is whole


def test_only_this_turns_message_counts():
    assert _theirs("do it", FIRST, _turn_tail=SPLIT) is None
    assert _theirs("do it", FIRST, _turn_sent_message=SPLIT) == FIRST


def test_no_writer_profile_or_cap_step_takes_their_part():
    parts = ["One old opening line.", "Two old middle line."]
    state = {"_turn_message": f"Rewrite part 2 and set part 1 to: {FIRST}", "selected_post_id": "t1",
             "posts": [{"id": "t1", "post": parts[0], "parts": parts}]}
    plan = _plan(_op(), _op(content="", theirs=False, index=2), rewrites_wording=True)
    assert rewrite_targets(state, plan) == {"t1": [2]}
    assert new_wording_posts({**state, "_turn_message": SPLIT}, _plan(_op("add", SECOND))) == []
    assert new_wording_posts(state, _plan(_op("add", SECOND, theirs=False))) == ["t1"]
    capped = _plan(_op(), char_limit=200, char_limit_quote="under 200", length_counts="post_characters")
    asked = {**state, "_turn_message": f"Each part under 200. First part: {FIRST}"}
    assert thread_caps.drop_noop_edits(asked, capped).operations == capped.operations


@pytest.mark.parametrize("action", ["edit", "add"])
async def test_their_text_past_the_networks_limit_is_never_shortened(action):
    long = " ".join(["patience"] * 40) + "."
    ctx = _ctx(f"First part: {long}", content_platform="x")
    ctx.state["posts"][0]["content_platform"] = "x"
    out = await _run(ctx, _plan(_op(action, long)))
    assert "allows 280 characters per part" in out["error"] and "word for word" in out["error"]
    assert _parts(ctx) == [OLD] and ctx.run_calls == []


async def test_the_renumbering_leaves_the_numbers_of_their_text():
    from app.agents.graph.pipeline.thread_numbering import RenumberedPart, ThreadRenumber

    first, second = "Nine months, 1 launch.", "It took 3 tries."
    ctx = _ctx(f"Split it. First part: {first} Second part: {second}",
               responses=[ThreadRenumber(parts=[RenumberedPart(index=2, content="It took 2 tries.")])])
    assert (await _run(ctx, _plan(_op(content=first), _op("add", second))))["updated"] == 2
    assert _parts(ctx) == [first, second]
