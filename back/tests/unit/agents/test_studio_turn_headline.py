"""A create or edit turn's reply says what it did.

Real-model QA: the Translate chip appended post 5 and the reply was "Created!";
edits answered "Updated!". The line is built from what the turn staged and the
plan's structured fields; no model is called.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline.last_created import PENDING_ACTED_KEY, PENDING_CREATED_KEY, TURN_DONE_KEY
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.thread_schemas import ThreadOperation
from app.agents.graph.pipeline.turn_headline import (
    create_headline,
    edit_done,
    edit_headline,
    thread_done,
)


def _board(*ids):
    return [{"id": i, "post": i, "parts": [i]} for i in ids]


def test_the_translate_chip_names_the_new_post_and_its_source():
    state = {"posts": _board("a", "b", "c", "d"),
             "_pending_post:new": {"id": "new", "post": "Привіт", "parts": ["Привіт"],
                                   "translated_from": "b", "translation_language": "Ukrainian"}}
    op = EditOperation(post_id="b", op="translate", instruction="Translate", target_language="Ukrainian")

    done = edit_done(state, [op], [{"success": True, "kind": "created", "post_id": "new"}])

    assert edit_headline(state, done) == "Added a Ukrainian version of post 2 as post 5."
    # "it" next turn is the post the user acted on, not the copy.
    assert state[PENDING_ACTED_KEY] == ["b"]


def test_an_edit_names_the_post_and_the_change_it_asked_for():
    state = {"posts": _board("a", "b")}
    ops = [EditOperation(post_id="b", op="polish", instruction="Tighten the hook", change_note="shorter hook."),
           EditOperation(post_id="a", op="rewrite", instruction="Make it friendlier")]
    results = [{"success": True, "kind": "updated", "post_id": "b"},
               {"success": False, "reason": "writer failed"}]

    assert edit_headline(state, edit_done(state, ops, results)) == "Updated post 2: shorter hook."
    ops[1].change_note = ""
    results[1] = {"success": True, "kind": "updated", "post_id": "a"}
    assert edit_headline(state, edit_done(state, ops, results)) == "Updated post 2: shorter hook. Updated post 1."


def test_a_thread_turn_names_the_parts_it_changed():
    state = {"posts": _board("a", "t")}
    ops = [ThreadOperation(action="edit", post_id="t", index=3, content="x"),
           ThreadOperation(action="add", post_id="t", content="y")]

    assert edit_headline(state, thread_done(state, ops, {"t": 2}, 0)) == "Updated post 2: added a part, rewrote part 3."
    # A turn where an op failed claims only that the post changed.
    assert edit_headline(state, thread_done(state, ops, {"t": 1}, 1)) == "Updated post 2."
    waits = [ThreadOperation(action="delay", post_id="t", index=2, delay_seconds=1800)]
    assert edit_headline(state, thread_done(state, waits, {"t": 1}, 0)) == (
        "Updated post 2: part 2 waits 30 minutes after the previous part.")


def test_a_create_turn_names_the_posts_it_wrote():
    state = {"posts": _board("a"),
             PENDING_CREATED_KEY: {"post_ids": ["n1", "n2"], "request": "", "count": 2},
             "_pending_post:n1": {"id": "n1", "parts": ["x"], "planned_ordinal": 0},
             "_pending_post:n2": {"id": "n2", "parts": ["y"], "planned_ordinal": 1}}

    assert create_headline(state, {"created": 2}) == "Wrote posts 2–3."
    one = {"posts": [], PENDING_CREATED_KEY: {"post_ids": ["t"], "request": "", "count": 1},
           "_pending_post:t": {"id": "t", "parts": ["1", "2"]}}
    assert create_headline(one, {"created": 1}) == "Wrote post 1 (a thread)."
    two = {"posts": [], PENDING_CREATED_KEY: {"post_ids": ["t1", "t2"], "request": "", "count": 2},
           "_pending_post:t1": {"id": "t1", "parts": ["1", "2"], "planned_ordinal": 0},
           "_pending_post:t2": {"id": "t2", "parts": ["3", "4"], "planned_ordinal": 1}}
    assert create_headline(two, {"created": 2}) == "Wrote posts 1–2 (threads)."
    assert create_headline({"posts": []}, {"created": 1}) == ""


async def test_finalize_says_the_line_and_keeps_the_old_word_without_facts(monkeypatch):
    from app.agents.graph import finalize

    async def english(state, text, *a, **k):
        return text

    monkeypatch.setattr(finalize, "localize_reply", english)
    state = {"posts": _board("a", "b"), TURN_DONE_KEY: [{"kind": "updated", "post_id": "b", "change": "added emojis"}]}
    ctx = SimpleNamespace(state=state)

    event = await finalize.edit_finalize_node(ctx, {"updated": 1, "created": 0, "failed": 0})
    assert event.message.parts[0].text == "Updated post 2: added emojis."
    state[TURN_DONE_KEY] = None
    event = await finalize.edit_finalize_node(ctx, {"updated": 1, "created": 0, "failed": 0})
    assert event.message.parts[0].text == "Updated!"
