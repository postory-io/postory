"""A one-piece edit keeps the rest of the post, everywhere it goes.

1. The old planner answered "replace "A" with "B"" with ``op="replace"`` and the message as its text: the 437-character
   post became the 99-character message. A replace scoped to one piece runs as a polish.
2. After a keep edit of the shared text a writer re-adapted the extra accounts that showed it word for word; they follow
   it by code, free. The writers, the keep check and the gates' reads are faked here.
"""

from __future__ import annotations

import json

import pytest

from app.agents import model_config
from app.agents.graph.pipeline import edit_keep, edits
from app.agents.graph.pipeline.edit_piece import piece_replaces_as_polish
from app.agents.graph.pipeline.edit_versions import KEEP_EDIT_KEY, followers, refresh_edited_versions
from app.agents.graph.pipeline.schemas import EditOperation, EditPlan, WriterOutput
from app.agents.graph.pipeline.versions import version_count
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from app.services.sessions.part_split import split_to_fit
from app.services.sessions.post_updates import merge_post_update
from tests.support.fakes.graph import FakeCtx

SLUG = "sonnet"
LI, X1, X2, TH, BS = "li-1", "x-1", "x-2", "th-1", "bs-1"
CONTEXTS = {
    X1: {"platform": "x", "username": "x1", "subscription_type": "none"},
    X2: {"platform": "x", "username": "x2", "subscription_type": "none"},
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
}
TEXT = " ".join(f"Sentence number {n} of the intentionally long note stays as it is." for n in range(1, 8))[:436] + "."
EDITED = TEXT.replace("number 2 of the intentionally", "number 2 of the deliberately")
MESSAGE = 'replace "number 2 of the intentionally" with "number 2 of the deliberately", keep the rest unchanged'
X_PARTS = split_to_fit([TEXT], 280, "x")
SHORT = "Short note with one wrong word in it."
SHORT_EDITED = "Short note with one right word in it."


@pytest.fixture(autouse=True)
def _models(db, monkeypatch):
    monkeypatch.setattr(model_config, "_model_configs", {SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)

    async def kept(*a):
        return []

    monkeypatch.setattr(edit_keep, "check_kept", kept)


# --- 1. a replace of one piece --------------------------------------------------------------------------
def _op(**kw):
    return EditOperation(**{"post_id": "p1", "op": "replace", "instruction": MESSAGE, "edit_reach": "part", **kw})


def _draft(text=TEXT, **state):
    """A chat opened from a draft (the old planner answers its first turn)."""
    return {"studio_source": "draft", "_turn_message": MESSAGE, "mode": {"name": "Auto", "slug": "auto"},
            "social_connection_id": X1, "social_connection_platform": "x",
            "_social_connection_data": CONTEXTS[X1], "posts": [{"id": "p1", "post": text, "model": SLUG}], **state}


@pytest.mark.parametrize("reach", ("part", "move"))
async def test_the_planners_replace_of_a_piece_changes_the_piece_alone(reach):
    ctx = FakeCtx(_draft(), responses=[json.dumps({"text": EDITED, "parts": None})])
    plan = EditPlan(operations=[_op(edit_reach=reach)]).model_dump()

    event = await edits.edit_dispatch_node(ctx, plan)

    assert event.output["updated"] == 1 and len(ctx.run_calls) == 1
    assert "Change the smallest span" in ctx.run_calls[0]["node_input"] and MESSAGE in ctx.run_calls[0]["node_input"]
    assert ctx.state["_pending_update:p1"]["content"] == EDITED  # never the message itself
    assert not ctx.state.get("_noop")  # a writer ran: billed as any edit


async def test_a_replace_of_the_whole_text_is_stored_as_written():
    text = "The whole new text, dictated."
    ctx = FakeCtx(_draft(_turn_message=f"change it to: {text}"), responses=[])

    event = await edits.edit_dispatch_node(ctx, EditPlan(
        operations=[_op(instruction=text, edit_reach="whole")]).model_dump())

    assert event.output["updated"] == 1 and ctx.run_calls == []
    update = ctx.state["_pending_update:p1"]
    assert update["content"] == text and KEEP_EDIT_KEY not in update


def test_the_new_piece_alone_goes_to_the_writer_with_the_users_message():
    state = {"_turn_message": "set the first line to: Hello there"}
    [op] = piece_replaces_as_polish(state, [_op(instruction="Hello there")])
    assert op.op == "polish" and op.keeps_rest and "Hello there" in op.instruction
    assert "set the first line to" in op.instruction
    # A move names its post's change alone; its message names another post.
    [move] = piece_replaces_as_polish(state, [_op(instruction='Replace "A" with "B"', edit_reach="move")])
    assert (move.op, move.instruction) == ("polish", 'Replace "A" with "B"')
    for same in (_op(edit_reach="whole"), _op(op="polish"), _op(op="rewrite")):
        assert piece_replaces_as_polish(state, [same]) == [same]


def test_the_planner_is_told_a_swap_inside_a_post_is_a_polish():
    from app.agents.graph.pipeline.edit_planner_prompt import _EDIT_PLANNER_INSTRUCTION as prompt

    fields = EditOperation.model_json_schema()["properties"]
    assert 'op="polish", edit_reach="part"' in prompt and "never the message around it" in prompt
    assert "polish with edit_reach 'part', never replace" in fields["op"]["description"]
    assert "never the message around it" in fields["instruction"]["description"]


# --- 2. the other accounts after a keep edit --------------------------------------------------------------
def _state(*extra, main=LI, text=TEXT, edited=EDITED, versions=None, keep=True, **post):
    """The board post on ``main`` and ``extra``, and its staged edit."""
    contexts = {i: CONTEXTS[i] for i in extra if i in CONTEXTS}
    settings = {i: {"target": True} for i in extra}
    for aid, parts in (versions or {}).items():
        settings[aid] = {"target": True, "parts_override": list(parts)}
    platform = "linkedin" if main == LI else "x"
    return {
        "social_connection_id": main, "social_connection_platform": platform,
        "_social_connection_data": CONTEXTS.get(main) or {"platform": "linkedin"},
        "social_connection_ids": [main, *extra], CONTEXTS_KEY: contexts, "_turn_message": MESSAGE,
        "posts": [{"id": "p1", "post": text, "parts": None, "is_thread": False, "model": SLUG,
                   "per_connection_settings": settings, **post}],
        "_pending_update:p1": {"post_id": "p1", "content": edited, **({KEEP_EDIT_KEY: True} if keep else {})},
    }


class Writer:
    def __init__(self):
        self.platforms = []

    async def __call__(self, brief, run_id, target):
        self.platforms.append((target.profile.platform, tuple(target.account_ids)))
        return WriterOutput(text=f"New {target.profile.platform} take.")


async def _refresh(state):
    """(the notes, the writer, each account's stored parts)."""
    async def no_style(*a):
        return ""

    writer, ctx = Writer(), FakeCtx(state, responses=[])
    notes = await refresh_edited_versions(ctx, write=writer, style=no_style)
    settings = ctx.state["_pending_update:p1"]["per_connection_settings"]
    return notes, writer, {i: e.get("parts_override") for i, e in settings.items()}


async def test_without_the_keep_fact_no_account_is_rewritten_that_showed_the_shared_text():
    """A whole-post rewrite: Threads showed the shared text and X its split, so both take the new text by code — no
    writer (was: a writer re-adapted every account)."""
    _notes, writer, texts = await _refresh(_state(TH, X1, versions={X1: X_PARTS}, keep=False))
    assert writer.platforms == []
    assert texts[TH] is None and len(texts[X1]) > 1 and " ".join(texts[X1]).split() == EDITED.split()


async def test_accounts_word_for_word_on_the_shared_text_follow_it_by_code_free():
    state = _state(TH, X1, versions={X1: X_PARTS})
    notes, writer, texts = await _refresh(state)
    assert writer.platforms == [] and NETWORK_VERSIONS_KEY not in state
    assert texts[TH] is None  # it shows the shared text: 437 fits Threads
    assert len(texts[X1]) > 1 and " ".join(texts[X1]).split() == EDITED.split()
    assert all(len(part) <= 280 for part in texts[X1]) and notes == []  # it was split before too


async def test_an_account_the_edit_takes_past_its_limit_is_split_by_code_and_said():
    edited = SHORT + " " + TEXT
    notes, writer, texts = await _refresh(_state(X1, text=SHORT, edited=edited))
    assert writer.platforms == [] and " ".join(texts[X1]).split() == edited.split() and len(texts[X1]) > 1
    assert notes == ["Your text was split into a X thread to fit 280 characters a post."]


async def test_an_account_the_edit_brings_within_its_limit_shows_the_shared_text():
    _notes, writer, texts = await _refresh(_state(X1, edited=SHORT, versions={X1: X_PARTS}))
    assert writer.platforms == [] and texts[X1] is None


async def test_a_post_held_whole_over_an_extra_accounts_limit_stays_one_post():
    """The one post the user asked for is not split by a word's edit; the Heads-up does not say it twice."""
    state = _state(X1)
    notes, writer, texts = await _refresh(state)
    assert writer.platforms == [] and texts[X1] is None
    [line] = notes
    assert line.startswith("Your text is over X's 280 characters, so it stays as written there")
    assert list(state["_too_long_said"]["posts"]) == ["p1"]


async def test_an_adapted_version_is_re_adapted_beside_one_that_follows():
    notes, writer, texts = await _refresh(_state(TH, X1, text=SHORT, edited=SHORT_EDITED, versions={TH: ["My Threads take."]}))
    assert writer.platforms == [("threads", (TH,))] and texts == {TH: ["New threads take."], X1: None}


async def test_two_accounts_of_one_network_each_their_own_way():
    state = _state(X1, X2, versions={X1: ["An adapted X take."], X2: X_PARTS})
    _notes, writer, texts = await _refresh(state)
    assert writer.platforms == [("x", (X1,))] and texts[X1] == ["New x take."]
    assert " ".join(texts[X2]).split() == EDITED.split() and state[NETWORK_VERSIONS_KEY] == 1


async def test_an_own_marked_version_stays_also_when_it_is_the_shared_texts_words():
    state = _state(X1, TH, versions={X1: X_PARTS}, own_versions=[X1])
    _notes, writer, texts = await _refresh(state)
    assert writer.platforms == [] and texts == {X1: X_PARTS, TH: None}


async def test_a_version_this_turn_set_stays():
    state = _state(X1, TH, versions={X1: X_PARTS})
    state["_pending_update:p1"].update(
        versions_kept=True, versions_set=[TH],
        per_connection_settings={X1: {"target": True, "parts_override": X_PARTS},
                                 TH: {"target": True, "parts_override": ["Their Threads words."]}})
    _notes, writer, texts = await _refresh(state)
    assert writer.platforms == [] and texts[TH] == ["Their Threads words."]
    assert " ".join(texts[X1]).split() == EDITED.split()


async def test_the_main_accounts_own_instructions_call_no_writer_either(monkeypatch):
    from app.agents.graph.pipeline import edit_versions

    monkeypatch.setattr(edit_versions, "base_account_instructions", lambda *a, **k: "End every post with BANANA.")
    monkeypatch.setattr(edit_versions, "account_instructions", lambda *a, **k: lambda *b: "")
    _notes, writer, texts = await _refresh(_state(TH, X1, versions={X1: X_PARTS}))
    assert writer.platforms == [] and texts[TH] is None


def test_followers_compare_the_words_with_whitespace_aside_and_reserve_nothing():
    accounts = [(LI, "linkedin", {}), (X1, "x", CONTEXTS[X1]), (TH, "threads", CONTEXTS[TH]), (BS, "bluesky", CONTEXTS[BS])]
    word = "a" * 700
    before = {"post": word, "per_connection_settings": {
        X1: {"parts_override": split_to_fit([word], 280, "x")},  # one word cut: no space where it broke
        TH: {"parts_override": ["a" * 499]}}}
    assert followers(before, accounts) == {X1: "split", BS: "whole"}
    follow = {X1: "split", BS: "whole"}
    # Counted as the writer's path counts (a text per network asked); by default none is written.
    assert version_count(before, accounts, per_network=True) == 3
    assert version_count(before, accounts, None, follow, per_network=True) == 1
    assert version_count(before, accounts, rewrite_ids=[TH]) == 1


async def test_the_keep_edit_itself_carries_the_fact_to_its_versions_and_never_onto_the_post(monkeypatch):
    """The whole edit step: the writer edits the shared text once, and no other writer runs."""
    state = _state(TH, X1, versions={X1: X_PARTS}, mode={"slug": "auto"})
    state.pop("_pending_update:p1")
    ctx = FakeCtx(state, responses=[json.dumps({"text": EDITED, "parts": None})])
    plan = EditPlan(operations=[_op(op="polish")]).model_dump()

    event = await edits.edit_dispatch_node(ctx, plan)

    update = ctx.state["_pending_update:p1"]
    assert event.output["updated"] == 1 and len(ctx.run_calls) == 1 and update[KEEP_EDIT_KEY] is True
    parts = update["per_connection_settings"][X1]["parts_override"]
    assert " ".join(parts).split() == EDITED.split() and NETWORK_VERSIONS_KEY not in ctx.state
    merged = merge_post_update(state["posts"][0], update, "now")
    assert merged["post"] == EDITED and KEEP_EDIT_KEY not in merged
