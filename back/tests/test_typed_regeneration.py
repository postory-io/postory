"""Corrective typed regeneration replaces only router-targeted variants."""

import pytest

from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import NEW_VERSION_REQUEST, normalize_plan
from app.agents.graph.pipeline.regeneration import (
    LATEST_BATCH_KEY, REGENERATE_IDS_KEY, batch_before_redo, batch_block, latest_batch,
    remember_batch, remember_redo_batch, router_regeneration_ids,
)
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.routing import domain_entry_node, route_mapper
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.shared.post_guidelines import WRITER_RULES
from app.agents.shared.post_guidelines import WRITER_MODE_RULES
from app.agents.tools.post_language import language_stamp
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401, F811
from tests.test_graph_dispatch_node import (  # noqa: F401
    _offline_batch_guard, _pinned_model_config, _run, _state, _summary,
)

SOURCE = "I built a garden monitor. It watches two beds. I worked on it for three months."


def state_with_batch(**extra):
    state = _state(posts=[{"id": f"p{i}", "post": f"garden variant {i}", "language": "English"}
                          for i in range(3)] + [{"id": "unrelated", "post": "tea"}],
                   language=[{"name": "English"}], **extra)
    for post in state["posts"]:
        post.update(language_stamp(post["post"], post.get("language")))
    remember_batch(state, [f"p{i}" for i in range(3)], 3, SOURCE)
    return state


@pytest.mark.parametrize("decision", [
    {"regenerate_post_ids": ["foreign"]}, {"regenerate_post_ids": ["p0", "foreign"]},
    {"regenerate_post_ids": "p0"}, {"regenerate_post_ids": [None]},
    {"archive_first": "all"}, "not json",
])
def test_invalid_scope_never_archives(decision):
    assert router_regeneration_ids(state_with_batch(), decision) == []


def test_selection_cannot_be_broadened():
    state = state_with_batch(selected_post_id="p1")
    assert router_regeneration_ids(state, {"regenerate_post_ids": ["p1"]}) == ["p1"]
    assert router_regeneration_ids(state, {"regenerate_post_ids": ["p0", "p1"]}) == []


def test_batch_survives_consult_without_exposing_source_to_router():
    state = state_with_batch()
    for message in ["Why that phrase?", "Make it closer to my original"]:
        domain_entry_node(FakeCtx(state, [text_event("user", message)]), message)
    assert latest_batch(state)["post_ids"] == ["p0", "p1", "p2"]
    assert SOURCE not in batch_block(state)
    assert SOURCE in batch_block(state, source=True)
    assert not state[REGENERATE_IDS_KEY]


@pytest.mark.parametrize("intent", ["EDIT", "THREAD_EDIT"])
def test_an_edit_with_ids_stays_an_edit_of_the_current_text(intent):
    # "Add the hashtag #Lviv to post 1" came as EDIT + ids and was rewritten
    # from the original prompt as a new card (hashtags and a manual edit lost, its saved
    # draft left beside it). The router's EDIT keeps the post; its ids are dropped.
    state = state_with_batch(_turn_message="Add the hashtag #Lviv to post 1")
    route_mapper(FakeCtx(state), {"intent": intent, "regenerate_post_ids": ["p0"]})
    assert state["_turn_intent"] == "EDIT" and not state.get(REGENERATE_IDS_KEY)


def test_router_routes_correction_and_normalizer_keeps_original_source_and_count():
    state = state_with_batch(_turn_message="Lead with what I built")
    route_mapper(FakeCtx(state), {"intent": "CREATE", "regenerate_post_ids": ["p0", "p1", "p2"]})
    assert state[REGENERATE_IDS_KEY] == ["p0", "p1", "p2"]
    consult = state_with_batch(_turn_message="Closer to my original")
    route_mapper(FakeCtx(consult), {"intent": "CONSULT", "regenerate_post_ids": ["p0", "p1", "p2"]})
    assert consult[REGENERATE_IDS_KEY] == ["p0", "p1", "p2"]
    norm = normalize_plan(state, PostPlan(brief="garden", sub_mode="FROM_TEXT", archive_first="all",
                                          redo_kind="correction"))
    assert norm.total_posts == 3 and norm.plan.archive_first == "none" and not norm.board_recreate
    assert norm.regeneration_ids == ["p0", "p1", "p2"]
    assert norm.plan.source_text == SOURCE and norm.plan.sub_mode == "FROM_TEXT"
    brief = build_brief(state, norm, 0, 3, "English", "a stronger hook", "", "", "voice sample")
    assert SOURCE in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
    assert brief.rules == WRITER_RULES["faithful"] and "## Voice matching" not in brief
    assert "## This post's idea" not in brief
    alternative = build_brief(state, norm, 1, 3, "English", "a stronger hook", "", "", "voice sample")
    assert alternative.rules == WRITER_RULES["full"] and "## Voice matching" in alternative


async def test_full_batch_replaces_three_only_after_writers_finish(monkeypatch, fake_redis):  # noqa: F811
    state = state_with_batch(_session_id="t078-full", _turn_message="redo these")
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "p2"]
    calls = []

    async def writer(ctx, slug, brief, norm, index, guard):
        assert [p["id"] for p in ctx.state["posts"]] == ["p0", "p1", "p2", "unrelated"]
        calls.append(index)
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "garden"}))
    assert calls == [0, 1, 2] and summary["created"] == 3
    assert [p["id"] for p in state["posts"]] == ["unrelated"]
    assert {p["id"] for p in state["archived_posts"]} == {"p0", "p1", "p2"}
    assert state["_turn_archived_count"] == 3 and not state["_turn_archive_offered"]
    assert any("Replaced 3" in note for note in summary["notes"])
    # The replaced ids stay in the batch (inactive), so a restore brings one back.
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["p0", "p1", "p2", "new0", "new1", "new2"]


@pytest.mark.parametrize("successes", [0, 2])
async def test_partial_or_failed_batch_keeps_all_originals(monkeypatch, fake_redis, successes):  # noqa: F811
    state = state_with_batch(_session_id=f"t078-fail-{successes}")
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "p2"]

    async def writer(ctx, slug, brief, norm, index, guard):
        return {"success": index < successes, "post_id": f"new{index}", "reason": "timeout"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "garden", "archive_first": "all"}))
    assert summary["created"] == successes
    assert [p["id"] for p in state["posts"]] == ["p0", "p1", "p2", "unrelated"]
    assert not state.get("archived_posts") and not state["_turn_archived_count"]
    assert any("full replacement batch" in note for note in summary["notes"])
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["p0", "p1", "p2"]


def test_redo_post_3_writes_one_replacement_not_the_default_three():
    """The planner quoted "Redo post 3" for count 1; a words-only check named
    the count, then the current-message rule read 3 in the quote, dropped it and three
    posts were written for one. A count is named only when its quote's number is it."""
    state = state_with_batch(_turn_message="Redo post 3, try a different angle")
    state[REGENERATE_IDS_KEY] = ["p2"]
    norm = normalize_plan(state, PostPlan(brief="a different angle", count=1, count_explicit=True,
                                          count_quote="Redo post 3"))
    assert norm.total_posts == 1 and norm.regeneration_ids == ["p2"]
    # A count the user did name still stands on a regeneration turn.
    state = state_with_batch(_turn_message="Redo post 3 as 2 posts")
    state[REGENERATE_IDS_KEY] = ["p2"]
    norm = normalize_plan(state, PostPlan(brief="a different angle", count=2, count_explicit=True,
                                          count_quote="2 posts"))
    assert norm.total_posts == 2


def test_fresh_request_and_add_more_do_not_replace_without_router_fact():
    state = state_with_batch(_turn_message="add more")
    norm = normalize_plan(state, PostPlan(brief="more garden posts"))
    assert norm.regeneration_ids == [] and norm.plan.archive_first == "none"


def test_selected_regenerate_keeps_thread_shape_and_language():
    """"Closer to my original" on a selected post is the faithful copy of the user's text."""
    state = state_with_batch(selected_post_id="p1")
    state["posts"][1].update(parts=["one", "two", "three"], is_thread=True)
    state[REGENERATE_IDS_KEY] = ["p1"]
    norm = normalize_plan(state, PostPlan(brief="closer to my original", sub_mode="FROM_TEXT",
                                          closer_to_original=True))
    assert norm.total_posts == 1 and norm.is_thread and norm.thread_parts == 3
    assert norm.recreate_source_text is None
    assert norm.plan.source_text == SOURCE
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "write it anew" not in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
    assert norm.plan.archive_first == "none"


def test_closer_to_original_writes_from_the_stored_text_not_the_planners_copy():
    """The planner's retyping of the original is no copy of it; the batch's is."""
    state = state_with_batch(selected_post_id="p1")
    state[REGENERATE_IDS_KEY] = ["p1"]
    norm = normalize_plan(state, PostPlan(brief="closer to my original", sub_mode="FROM_TEXT",
                                          source_text="I built a garden monitor.", closer_to_original=True))
    assert norm.plan.source_text == SOURCE and norm.recreate_source_text is None
    # A new text pasted with a regeneration that asks for no original is kept as given.
    state = state_with_batch(selected_post_id="p1", _turn_message="Use this instead: I brew tea.")
    state[REGENERATE_IDS_KEY] = ["p1"]
    pasted = normalize_plan(state, PostPlan(brief="use this", sub_mode="FROM_TEXT", source_text="I brew tea."))
    assert pasted.plan.source_text == "I brew tea."


@pytest.mark.parametrize("thread", [False, True])
def test_typed_recreate_of_selected_post_is_a_new_version_not_the_original(thread):
    """"Recreate post 1 with Grok 4.7" on a selected post whose batch keeps the
    user's text came back as that text (charged), the faithful first option's rule saying the
    original beats any instruction. A new version is the card's Recreate: from the post."""
    state = state_with_batch(selected_post_id="p1", _turn_message="Recreate post 1 with Grok 4.7")
    if thread:
        state["posts"][1].update(parts=["one", "two", "three"], is_thread=True)
    state[REGENERATE_IDS_KEY] = ["p1"]
    norm = normalize_plan(state, PostPlan(brief="A fresh version of the selected post", sub_mode="FROM_TEXT",
                                          source_text=SOURCE, count=1, count_explicit=True,
                                          count_quote="Recreate post 1"))
    assert norm.total_posts == 1 and norm.regeneration_ids == ["p1"]
    assert all(part in norm.recreate_source_text for part in (["one", "three"] if thread else ["garden variant 1"]))
    assert norm.is_thread is thread and norm.thread_parts == (3 if thread else None)
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "write it anew" in brief and "## Post being recreated" in brief
    assert WRITER_MODE_RULES["FROM_TEXT_FIRST"] not in brief


def test_typed_recreate_of_a_named_post_with_none_selected_is_a_new_version():
    """"Recreate post 1" with no post selected names p1 by the router's id
    alone, so the recreate source (a selected post's) was missing and the faithful copy came
    back. One named post is recreated as a selected one is; "closer to my original" is not."""
    state = state_with_batch(_turn_message="Recreate post 1 with Grok 4.7")
    state[REGENERATE_IDS_KEY] = ["p1"]
    norm = normalize_plan(state, PostPlan(brief="A fresh version of post 1", sub_mode="FROM_TEXT"))
    assert norm.total_posts == 1 and norm.regeneration_ids == ["p1"]
    assert norm.recreate_source_text == "garden variant 1"
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "write it anew" in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] not in brief
    closer = state_with_batch(_turn_message="Make post 1 closer to my original")
    closer[REGENERATE_IDS_KEY] = ["p1"]
    kept = normalize_plan(closer, PostPlan(brief="closer to my original", sub_mode="FROM_TEXT",
                                           closer_to_original=True))
    assert kept.recreate_source_text is None and kept.plan.source_text == SOURCE
    # Several named posts: one plan per post, each from its own.
    several = state_with_batch(_turn_message="Recreate posts 1 and 2")
    several[REGENERATE_IDS_KEY] = ["p0", "p1"]
    per_post = normalize_plan(several, PostPlan(brief="new versions", sub_mode="FROM_TEXT"))
    assert [item.recreate_source_text for item in per_post.board_recreate] == ["garden variant 0", "garden variant 1"]


async def test_a_recreate_planned_as_create_keeps_the_batch_original_for_closer(monkeypatch, fake_redis):  # noqa: F811
    """"Recreate post 1" planned as CREATE wrote an empty original over the
    batch and kept only the new id, so "Make post 1 closer to my original" (planned CREATE
    too) rewrote the new version, charged. The redo joins its batch: siblings and original
    kept, the replaced post too, so a restore brings it back into the batch."""
    state = state_with_batch(_session_id="t205-r3", _turn_message="Recreate post 1 with Grok 4.7")
    state[REGENERATE_IDS_KEY] = ["p1"]

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.recreate_source_text == "garden variant 1"
        return {"success": True, "post_id": "new1"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "A fresh version of post 1", "sub_mode": "CREATE"}))
    assert summary["created"] == 1
    assert state[LATEST_BATCH_KEY]["source_text"] == SOURCE
    state["posts"].append({"id": "new1", "post": "a grok take", "language": "English",
                           **language_stamp("a grok take", "English")})  # the board merges the new post
    assert latest_batch(state)["post_ids"] == ["p0", "p2", "new1"]
    state["posts"].append(next(p for p in state["archived_posts"] if p["id"] == "p1"))  # a restore
    assert "p1" in latest_batch(state)["post_ids"]

    state.update(_turn_message="Make post 1 closer to my original", selected_post_id=None)
    state[REGENERATE_IDS_KEY] = ["new1"]
    closer = normalize_plan(state, PostPlan(brief="closer to my original", sub_mode="CREATE",
                                            closer_to_original=True))
    assert closer.plan.sub_mode == "FROM_TEXT" and closer.plan.source_text == SOURCE
    assert closer.recreate_source_text is None
    brief = build_brief(state, closer, 0, 1, "English", "", "", "", "")
    assert WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief


async def test_a_text_pasted_with_a_redo_is_the_new_subject_and_original(monkeypatch, fake_redis):  # noqa: F811
    """"Redo post 1 from this text instead: <text>" went as a recreate of the
    post, its brief "that post is the whole subject" beside the new text."""
    pasted = "I brew tea at dawn. It beats coffee."
    state = state_with_batch(_session_id="t205-r3-paste",
                             _turn_message=f"Redo post 1 from this text instead: {pasted}")
    state[REGENERATE_IDS_KEY] = ["p1"]

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.recreate_source_text is None and norm.plan.source_text == pasted
        assert "write it anew" not in brief
        return {"success": True, "post_id": "new1"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "post 1 from the new text", "sub_mode": "FROM_TEXT",
                                                   "source_text": pasted}))
    # Only the redone post moves to the pasted text; its siblings keep the old original (
    # a batch of the new post alone left "closer" on post 2 no original, and it wrote a topic post).
    assert summary["created"] == 1 and state[LATEST_BATCH_KEY] == {
        "post_ids": ["p0", "p1", "p2", "new1"], "count": 1, "source_text": SOURCE, "sources": {"new1": pasted}}
    state["posts"].append({"id": "new1", "post": "a tea post", "language": "English",
                           **language_stamp("a tea post", "English")})
    for target, original in (("p2", SOURCE), ("new1", pasted)):
        state.update(_turn_message="Make it closer to my original")
        state[REGENERATE_IDS_KEY] = [target]
        closer = normalize_plan(state, PostPlan(brief="closer", sub_mode="CREATE", closer_to_original=True))
        assert not closer.original_missing and closer.plan.sub_mode == "FROM_TEXT"
        assert closer.plan.source_text == original
    # A later redo of the pasted post keeps its own original.
    state[REGENERATE_IDS_KEY] = ["new1"]
    prior = batch_before_redo(state, ["new1"])
    remember_redo_batch(state, prior, ["new1"], ["new1b"], 1, "", False)
    assert state[LATEST_BATCH_KEY]["sources"] == {"new1": pasted, "new1b": pasted}


async def test_closer_with_no_stored_original_keeps_the_post_free(monkeypatch, fake_redis):  # noqa: F811
    """"closer to my original" on a post with no original stored wrote a new
    post from the topic, charged. The post stays, no writer runs, the reply says why."""
    state = state_with_batch(_session_id="t205-r4-none", _turn_message="Make post 1 closer to my original")
    remember_batch(state, ["p0", "p1", "p2"], 3, "")  # written from a topic
    state[REGENERATE_IDS_KEY] = ["p0"]

    async def writer(*_args, **_kw):
        raise AssertionError("no writer runs without an original")

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "closer to the original", "sub_mode": "CREATE",
                                                   "closer_to_original": True}))
    assert summary == {"created": 0, "failed": 0, "error": (
        "I don't have your original text for post 1, so I kept it as it is. "
        "Paste the text and I'll write the post from it.")}
    assert [p["id"] for p in state["posts"]][:3] == ["p0", "p1", "p2"] and not state.get("archived_posts")
    # A text pasted with it is an original: written from it, as before.
    state.update(_turn_message="Make post 1 closer to my original: I brew tea at dawn.")
    pasted = normalize_plan(state, PostPlan(brief="closer", sub_mode="FROM_TEXT", closer_to_original=True,
                                            source_text="I brew tea at dawn."))
    assert not pasted.original_missing and pasted.plan.source_text == "I brew tea at dawn."


async def test_menu_recreate_keeps_the_siblings_and_original_in_the_batch(monkeypatch, fake_redis):  # noqa: F811
    """The card menu's Recreate (intent "recreate", no router ids) wrote a batch
    of the new post alone, the siblings out of it; "closer" on one then had no original."""
    state = state_with_batch(_session_id="t205-r4-menu", _turn_message="Recreate", selected_post_id="p1",
                             **{TURN_INTENT_KEY: RECREATE_INTENT})

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.recreate_source_text == "garden variant 1"
        return {"success": True, "post_id": "new1"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "Recreate", "sub_mode": "CREATE"}))
    assert summary["created"] == 1
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["p0", "p1", "p2", "new1"]
    assert state[LATEST_BATCH_KEY]["source_text"] == SOURCE
    state.update(_turn_message="Make post 1 closer to my original", selected_post_id=None, **{TURN_INTENT_KEY: None})
    state[REGENERATE_IDS_KEY] = ["p0"]
    closer = normalize_plan(state, PostPlan(brief="closer", sub_mode="CREATE", closer_to_original=True))
    assert closer.plan.source_text == SOURCE and not closer.original_missing


@pytest.mark.parametrize("results, expected", [([], 3), ([{"success": True, "post_id": "new"}], 3),
    ([{"success": True, "post_id": "same"}] * 3, 3), ([], 0)])
def test_incomplete_result_set_never_archives(results, expected):
    from app.agents.graph.pipeline.regeneration import settle_regeneration
    state = state_with_batch()
    assert settle_regeneration(state, ["p0", "p1", "p2"], results, expected)
    assert len(state["posts"]) == 4 and not state.get("archived_posts")


def test_keep_wording_thread_remains_stricter_than_faithful_cleanup():
    state = _state(_turn_message="keep every word: " + SOURCE)
    norm = normalize_plan(state, PostPlan(brief="keep every word", sub_mode="FROM_TEXT",
        source_text=SOURCE, keep_wording=True, keep_wording_quote="keep every word", is_thread=True))
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "## Thread: the user's own text, word for word" in brief
    assert "## Thread: faithful source layout" not in brief


async def test_mixed_language_subset_preserves_exact_cardinality(monkeypatch, fake_redis):  # noqa: F811
    state = state_with_batch(_session_id="t078-mixed")
    state["language"] = [{"name": "English"}, {"name": "Spanish"}]
    state["posts"][2].update(language_stamp(state["posts"][2]["post"], "Spanish"))
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "p2"]
    calls = []
    async def writer(ctx, slug, brief, norm, index, guard):
        calls.append(norm.languages[0])
        return {"success": True, "post_id": f"new{index}"}
    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "garden"}))
    assert summary["created"] == 3 and calls == ["English", "English", "Spanish"]


def test_explicit_replacement_new_topic_or_new_source_does_not_inherit_old_source():
    state = state_with_batch()
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "p2"]
    fresh = normalize_plan(state, PostPlan(brief="replace them with posts about tea", redo_kind="new_subject"))
    assert fresh.plan.sub_mode == "CREATE" and not fresh.plan.source_text and not fresh.board_recreate
    state.update(_turn_message="Write them from this: I brew tea.")  # a paste comes in its message
    pasted = normalize_plan(state, PostPlan(brief="new source", sub_mode="FROM_TEXT", source_text="I brew tea."))
    assert pasted.plan.source_text == "I brew tea."


B_SOURCE = "Our cafe opens at dawn. Oat lattes are half price this week."


def with_newer_batch(state):
    """A second create in the chat, from another pasted original: b0, b1."""
    for pid in ("b0", "b1"):
        state["posts"].append({"id": pid, "post": f"cafe variant {pid}", "language": "English",
                               **language_stamp(f"cafe variant {pid}", "English")})
    remember_redo_batch(state, {}, [], ["b0", "b1"], 2, B_SOURCE, False)
    return state


async def test_several_named_posts_are_each_recreated_from_their_own_post(monkeypatch, fake_redis):  # noqa: F811
    """"recreate posts 1 and 3", none selected, shared one plan from the stored
    original, so one came back as that original (the faithful copy). One plan per post now, each
    from its own post; post 2 stays; a correction of the whole batch keeps the variants."""
    state = state_with_batch(_session_id="t206-named", _turn_message="Recreate posts 1 and 3")
    state[REGENERATE_IDS_KEY] = ["p0", "p2"]
    seen = []

    async def writer(ctx, slug, brief, norm, index, guard):
        seen.append((norm.recreate_source_text, norm.plan.source_text, guard.is_replaced("garden variant 2")))
        assert "write it anew" in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] not in brief
        # The planner's brief tells of both posts (live); the message goes as data.
        assert "new versions of posts 1 and 3" not in brief
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "new versions of posts 1 and 3", "sub_mode": "FROM_TEXT",
                                                   "source_text": SOURCE}))
    assert summary["created"] == 2
    assert [s[0] for s in seen] == ["garden variant 0", "garden variant 2"] and all(s[2] for s in seen)
    assert [p["id"] for p in state["posts"]] == ["p1", "unrelated"]
    assert {p["id"] for p in state["archived_posts"]} == {"p0", "p2"}
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["p0", "p1", "p2", "new0", "new1"]
    assert state[LATEST_BATCH_KEY]["source_text"] == SOURCE and "sources" not in state[LATEST_BATCH_KEY]
    # The whole latest batch corrected ("lead with what I built") stays one plan: the
    # planner's redo_kind says so, never the ids.
    whole = state_with_batch(_turn_message="Lead with what I built")
    whole[REGENERATE_IDS_KEY] = ["p0", "p1", "p2"]
    corrected = normalize_plan(whole, PostPlan(brief="lead with it", sub_mode="FROM_TEXT", redo_kind="correction"))
    assert not corrected.board_recreate and corrected.plan.source_text == SOURCE
    # "Recreate posts 2 and 3" quoted for count 2 is still one plan per post (live).
    two = state_with_batch(_turn_message="Recreate posts 2 and 3")
    two[REGENERATE_IDS_KEY] = ["p1", "p2"]
    assert len(normalize_plan(two, PostPlan(brief="new", sub_mode="FROM_TEXT", count=2, count_explicit=True,
                                            count_quote="posts 2 and 3")).board_recreate) == 2
    # Another count named ("as 4 posts") is one plan.
    more = state_with_batch(_turn_message="Recreate posts 1 and 3 as 4 posts")
    more[REGENERATE_IDS_KEY] = ["p0", "p2"]
    assert not normalize_plan(more, PostPlan(brief="new", sub_mode="FROM_TEXT", count=4, count_explicit=True,
                                             count_quote="4 posts")).board_recreate
    # A text pasted with them, or a new count, is their new subject: one plan, as before.
    pasted = state_with_batch(_turn_message="Redo posts 1 and 3 from this: I brew tea.")
    pasted[REGENERATE_IDS_KEY] = ["p0", "p2"]
    assert not normalize_plan(pasted, PostPlan(brief="tea", sub_mode="FROM_TEXT",
                                               source_text="I brew tea.")).board_recreate


async def test_closer_on_an_older_batch_post_finds_its_own_original(monkeypatch, fake_redis):  # noqa: F811
    """Each create replaced the batch, so "closer to my original" on a post of an
    older batch answered "original not available". A new batch carries the older posts' originals."""
    state = with_newer_batch(state_with_batch(_session_id="t206-cross",
                                              _turn_message="Make post 2 closer to my original"))
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["b0", "b1"]
    assert state[LATEST_BATCH_KEY]["sources"] == {"p0": SOURCE, "p1": SOURCE, "p2": SOURCE}
    assert "p1" not in batch_block(state) and "b0" in batch_block(state)
    state[REGENERATE_IDS_KEY] = ["p1"]
    closer = normalize_plan(state, PostPlan(brief="closer", sub_mode="CREATE", closer_to_original=True))
    assert not closer.original_missing and closer.plan.sub_mode == "FROM_TEXT"
    assert closer.plan.source_text == SOURCE and closer.recreate_source_text is None

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.plan.source_text == SOURCE and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
        return {"success": True, "post_id": "p1x"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "closer", "sub_mode": "CREATE",
                                                   "closer_to_original": True}))
    assert summary["created"] == 1
    # The new post keeps its own original, carried; the latest batch is still the newer one.
    assert state[LATEST_BATCH_KEY]["post_ids"] == ["b0", "b1"]
    assert state[LATEST_BATCH_KEY]["sources"]["p1x"] == SOURCE
    # Another create carries what is still active, never an archived post's.
    state["posts"].append({"id": "p1x", "post": "garden again", "language": "English",
                           **language_stamp("garden again", "English")})
    remember_redo_batch(state, {}, [], ["c0"], 1, "", False)
    assert state[LATEST_BATCH_KEY]["sources"] == {
        "p0": SOURCE, "p2": SOURCE, "p1x": SOURCE, "b0": B_SOURCE, "b1": B_SOURCE}


async def test_closer_on_posts_of_different_originals_writes_each_from_its_own(monkeypatch, fake_redis):  # noqa: F811
    """"closer to my original" on an A post and a B post found no one original
    ("" when they differ) and did nothing useful. One plan per post, each the faithful copy of
    its own original; a second post from the same original is its variant."""
    state = with_newer_batch(state_with_batch(_session_id="t206-two",
                                              _turn_message="Make posts 1, 2 and 4 closer to my original"))
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "b0"]
    # "posts 1, 2 and 4" quoted for count 3: a post number is no other count (live).
    norm = normalize_plan(state, PostPlan(brief="closer", sub_mode="CREATE", closer_to_original=True, count=3,
                                          count_explicit=True, count_quote="posts 1, 2 and 4"))
    assert not norm.original_missing and norm.total_posts == 3
    assert [i.plan.source_text for i in norm.board_recreate] == [SOURCE, SOURCE, B_SOURCE]
    assert all(i.recreate_source_text is None and i.plan.sub_mode == "FROM_TEXT" for i in norm.board_recreate)
    # Each writes from its own original alone: the planner's brief named the cafe in the garden post.
    assert all("cafe" not in i.plan.brief and i.plan.brief != "closer" for i in norm.board_recreate)
    faithful = {}

    async def writer(ctx, slug, brief, norm, index, guard):
        faithful[index] = WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
        assert ("cafe" in brief.casefold()) is (index == 2)  # one original each, no other post's facts
        assert not guard.is_replaced("garden variant 0")  # the faithful copy may be the post itself
        return {"success": True, "post_id": f"c{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    state[REGENERATE_IDS_KEY] = ["p0", "p1", "b0"]
    summary = _summary(await _run(FakeCtx(state), {"brief": "Post 1: the garden monitor. Post 4: the cafe.",
                                                   "sub_mode": "CREATE", "closer_to_original": True}))
    assert summary["created"] == 3 and faithful == {0: True, 1: False, 2: True}
    batch = state[LATEST_BATCH_KEY]
    assert batch["post_ids"] == ["b0", "b1", "c2"] and batch["source_text"] == B_SOURCE
    assert batch["sources"]["c0"] == SOURCE and batch["sources"]["c1"] == SOURCE and "c2" not in batch["sources"]
    # One of them with no original stored: the other is written, the reply names it.
    mixed = with_newer_batch(state_with_batch(_turn_message="closer"))
    mixed[REGENERATE_IDS_KEY] = ["p0", "unrelated"]
    kept = normalize_plan(mixed, PostPlan(brief="closer", closer_to_original=True))
    assert not kept.original_missing and kept.original_missing_ids == ["unrelated"]


@pytest.mark.parametrize("size", [2, 3])
async def test_recreating_every_post_of_the_latest_batch_writes_new_versions(monkeypatch, fake_redis, size):  # noqa: F811
    """"Recreate posts 2 and 5", the whole latest batch, kept one shared plan
    (an id-set exception for) and post 2 came back as the user's original, charged. Only
    the planner's redo_kind=correction keeps that plan; new versions are one plan per post."""
    state = state_with_batch(_session_id=f"t206-whole-{size}", _turn_message="Recreate all of them")
    ids = [f"p{i}" for i in range(size)]
    remember_batch(state, ids, size, SOURCE)
    state[REGENERATE_IDS_KEY] = ids
    norm = normalize_plan(state, PostPlan(brief="new versions", sub_mode="FROM_TEXT", source_text=SOURCE))
    assert [i.recreate_source_text for i in norm.board_recreate] == [f"garden variant {i}" for i in range(size)]
    for n, item in enumerate(norm.board_recreate):
        brief = build_brief(state, item, n, 1, "English", "", "", "", "")
        assert "write it anew" in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] not in brief
    # Planned as CREATE (finding 4): still one plan per post, each from its own post alone
    # (no stored original beside it).
    create = normalize_plan(state, PostPlan(brief="posts about gardens", sub_mode="CREATE"))
    assert len(create.board_recreate) == size
    assert all(i.recreate_source_text and not i.plan.source_text for i in create.board_recreate)
    # A new subject named for them is one topic plan.
    topic = normalize_plan(state, PostPlan(brief="posts about tea", sub_mode="CREATE", redo_kind="new_subject"))
    assert not topic.board_recreate and topic.recreate_source_text is None
    # One post corrected ("lead with what I built" on post 1) keeps the faithful copy.
    state[REGENERATE_IDS_KEY] = ["p0"]
    one = normalize_plan(state, PostPlan(brief="lead with it", sub_mode="FROM_TEXT", redo_kind="correction"))
    assert one.recreate_source_text is None and one.plan.source_text == SOURCE
    assert WRITER_MODE_RULES["FROM_TEXT_FIRST"] in build_brief(state, one, 0, 1, "English", "", "", "", "")


def test_named_recreate_across_batches_writes_each_post_from_itself():
    """(finding 3): an A post and a B post recreated took the planner's source (B,
    the latest batch's) as both writers' "Source text". Each from its own post alone,
    no stored original beside it (it brought corrected facts back)."""
    state = with_newer_batch(state_with_batch(_turn_message="Recreate posts 1, 4 and 6"))
    state[REGENERATE_IDS_KEY] = ["p0", "b0", "unrelated"]
    norm = normalize_plan(state, PostPlan(brief="new versions", sub_mode="FROM_TEXT", source_text=B_SOURCE))
    assert [i.plan.source_text for i in norm.board_recreate] == ["", "", ""]
    assert [i.recreate_source_text for i in norm.board_recreate] == ["garden variant 0", "cafe variant b0", "tea"]
    garden = build_brief(state, norm.board_recreate[0], 0, 1, "English", "", "", "", "")
    assert "garden variant 0" in garden and SOURCE not in garden and B_SOURCE not in garden


async def test_closer_on_an_older_post_takes_codes_task_not_the_planners_brief(monkeypatch, fake_redis):  # noqa: F811
    """(finding 2): "closer" on an older batch's post wrote from its own original,
    but under the planner's brief about the latest batch's, so the reply said the source told
    another story. The task is code's own."""
    from app.agents.graph.pipeline.planner import CLOSER_TASK

    state = with_newer_batch(state_with_batch(_session_id="t206-r2-closer",
                                              _turn_message="Make post 2 closer to my original"))
    state[REGENERATE_IDS_KEY] = ["p1"]

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.plan.brief == CLOSER_TASK and norm.plan.source_text == SOURCE
        assert "cafe" not in brief.casefold() and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
        return {"success": True, "post_id": "p1x"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {
        "brief": "Revise post 2 about the cafe opening at dawn", "sub_mode": "FROM_TEXT",
        "source_text": B_SOURCE, "closer_to_original": True}))
    assert summary["created"] == 1


async def test_closer_writes_the_posts_with_an_original_and_names_the_rest(monkeypatch, fake_redis):  # noqa: F811
    """(finding 5): "closer" on a post with an original and one without wrote
    nothing and said "that post" had none. The one with an original is written; the reply
    names the other; with none at all the turn stays free."""
    state = with_newer_batch(state_with_batch(_session_id="t206-r2-mixed",
                                              _turn_message="Make posts 4 and 6 closer to my original"))
    state[REGENERATE_IDS_KEY] = ["b0", "unrelated"]
    norm = normalize_plan(state, PostPlan(brief="closer", closer_to_original=True))
    assert not norm.original_missing and norm.regeneration_ids == ["b0"]
    assert norm.original_missing_ids == ["unrelated"]
    assert [i.plan.source_text for i in norm.board_recreate] == [B_SOURCE]

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.plan.source_text == B_SOURCE and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
        return {"success": True, "post_id": "b0x"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "closer", "closer_to_original": True}))
    assert summary["created"] == 1 and "unrelated" in [p["id"] for p in state["posts"]]
    board = [p["id"] for p in state["posts"]]
    number = board.index("unrelated") + 1
    assert f"Your original text isn't stored for post {number}, so it stays as it is." in summary["notes"]
    # None of them with an original: nothing is written, free.
    none = with_newer_batch(state_with_batch(_turn_message="closer"))
    none["posts"].append({"id": "t0", "post": "topic post"})
    none[REGENERATE_IDS_KEY] = ["t0", "unrelated"]
    assert normalize_plan(none, PostPlan(brief="closer", closer_to_original=True)).original_missing


def test_a_redo_no_batch_knows_keeps_each_targets_original():
    """(finding 6): a topic post no batch knows redone with an A post (no prior
    batch) gave both new posts the planner's source: the topic post an original not its own."""
    state = with_newer_batch(state_with_batch())
    state["posts"].append({"id": "t9", "post": "a topic post"})
    assert batch_before_redo(state, ["t9", "p0"]) == {}
    remember_redo_batch(state, {}, ["t9", "p0"], ["n0", "n1"], 1, B_SOURCE, False)
    batch = state[LATEST_BATCH_KEY]
    assert batch["post_ids"] == ["n0", "n1"] and batch["source_text"] == ""
    assert batch["sources"]["n1"] == SOURCE and "n0" not in batch["sources"]


async def test_a_correction_on_an_older_batch_post_keeps_its_own_original(monkeypatch, fake_redis):  # noqa: F811
    """"Recreate post 2, you got my story wrong: …" on an older
    batch's post, planned CREATE (no source) or FROM_TEXT (the latest batch's text), lost the
    post's facts. Its own stored original is the source, under code's task with the correction."""
    from app.agents.graph.pipeline.planner import CORRECTION_TASK

    for planned in ({"sub_mode": "CREATE"}, {"sub_mode": "FROM_TEXT", "source_text": B_SOURCE}):
        state = with_newer_batch(state_with_batch(_turn_message="Recreate post 2: it was two beds, not three"))
        state[REGENERATE_IDS_KEY] = ["p1"]
        norm = normalize_plan(state, PostPlan(brief="a post about the cafe", redo_kind="correction", **planned))
        assert not norm.board_recreate and norm.recreate_source_text is None
        assert norm.plan.sub_mode == "FROM_TEXT" and norm.plan.source_text == SOURCE
        assert norm.plan.brief == CORRECTION_TASK and not norm.plan.topic_from_profile
        brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
        assert SOURCE in brief and B_SOURCE not in brief and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in brief
    # Two posts of that same older batch: one shared plan from its original, code's task.
    both = with_newer_batch(state_with_batch(_turn_message="Redo posts 1 and 2: it was two beds"))
    both[REGENERATE_IDS_KEY] = ["p0", "p1"]
    shared = normalize_plan(both, PostPlan(brief="cafe", sub_mode="CREATE", redo_kind="correction"))
    assert not shared.board_recreate and shared.total_posts == 2
    assert shared.plan.source_text == SOURCE and shared.plan.brief == CORRECTION_TASK

    async def writer(ctx, slug, brief, norm, index, guard):
        assert norm.plan.source_text == SOURCE and "cafe" not in brief.casefold()
        return {"success": True, "post_id": "p1x"}

    state = with_newer_batch(state_with_batch(_session_id="t206-r3-older",
                                              _turn_message="Recreate post 2: it was two beds, not three"))
    state[REGENERATE_IDS_KEY] = ["p1"]
    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "a post about the cafe", "sub_mode": "CREATE",
                                                   "redo_kind": "correction"}))
    assert summary["created"] == 1 and state[LATEST_BATCH_KEY]["sources"]["p1x"] == SOURCE


def test_a_latest_batch_correction_keeps_the_planners_brief_from_the_stored_original():
    """A correction of the latest batch's post writes from the original code stored,
    even when the planner said CREATE, with the planner's brief (it read that original)."""
    from app.agents.graph.pipeline.planner import CORRECTION_FACT_RULE

    state = with_newer_batch(state_with_batch(_turn_message="Recreate post 5: it opened at six"))
    state[REGENERATE_IDS_KEY] = ["b0"]
    norm = normalize_plan(state, PostPlan(brief="the cafe opened at six", sub_mode="CREATE",
                                          redo_kind="correction"))
    assert norm.plan.sub_mode == "FROM_TEXT" and norm.plan.source_text == B_SOURCE
    assert norm.plan.brief.startswith("the cafe opened at six") and norm.recreate_source_text is None
    assert CORRECTION_FACT_RULE in norm.plan.brief  # The fact alone, never "not X"


def test_a_correction_across_batches_writes_each_post_from_its_own_original():
    """"Redo posts 4 and 6, … both happened this autumn" on posts of
    two batches took one shared plan: one post became filler, the other got invented facts. One
    plan per post, each the faithful copy of its own original with the correction; a post with
    none is written from the post."""
    from app.agents.graph.pipeline.planner import NAMED_CORRECTION_TASK

    state = with_newer_batch(state_with_batch(_turn_message="Redo posts 1, 4 and 6: both happened this autumn"))
    state[REGENERATE_IDS_KEY] = ["p0", "b0", "unrelated"]
    for planned in ({"sub_mode": "CREATE"}, {"sub_mode": "FROM_TEXT", "source_text": B_SOURCE}):
        norm = normalize_plan(state, PostPlan(brief="autumn", redo_kind="correction", **planned))
        items = norm.board_recreate
        assert [i.plan.source_text for i in items] == [SOURCE, B_SOURCE, ""]
        assert [i.plan.brief == NAMED_CORRECTION_TASK for i in items] == [True, True, False]
        assert [i.recreate_source_text for i in items] == [None, None, "tea"]
        assert not norm.original_missing_ids
        garden = build_brief(state, items[0], 0, 1, "English", "", "", "", "")
        assert SOURCE in garden and B_SOURCE not in garden and WRITER_MODE_RULES["FROM_TEXT_FIRST"] in garden
        tea = build_brief(state, items[2], 0, 1, "English", "", "", "", "")
        assert "write it anew" in tea and SOURCE not in tea and B_SOURCE not in tea
    # One post with no original: written from the post, never the planner's source.
    state[REGENERATE_IDS_KEY] = ["unrelated"]
    one = normalize_plan(state, PostPlan(brief="it was green tea", sub_mode="FROM_TEXT", source_text=B_SOURCE,
                                         redo_kind="correction"))
    assert one.recreate_source_text == "tea" and not one.plan.source_text and one.total_posts == 1


async def test_closer_with_no_original_for_several_posts_names_them(monkeypatch, fake_redis):  # noqa: F811
    """"Make posts 1 and 4 closer to my original" with none stored
    replied "for that post". It names the posts, as the reply on some of them does."""
    state = state_with_batch(_session_id="t206-r3-none", _turn_message="Make posts 1 and 4 closer to my original")
    remember_batch(state, ["p0", "p1", "p2"], 3, "")
    state[REGENERATE_IDS_KEY] = ["p0", "unrelated"]

    async def writer(*_args, **_kw):
        raise AssertionError("no writer runs without an original")

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "closer", "closer_to_original": True}))
    assert summary == {"created": 0, "failed": 0, "error": (
        "I don't have your original text for posts 1 and 4, so I kept them as they are. "
        "Paste the text and I'll write them from it.")}


FIRST_FIX = "Redo posts 1 and 2: it was Saturday, not Sunday"
SECOND_FIX = "Recreate post 1: 4 hours 28 minutes, not 38"


async def _correct(monkeypatch, state, ids, message, new_ids, planned=None):
    """One correction turn through dispatch: the writers' briefs and plans, the new posts merged."""
    seen = []
    written = iter(new_ids)

    async def writer(ctx, slug, brief, norm, index, guard):
        seen.append((brief, norm))
        return {"success": True, "post_id": next(written)}

    state.update(_turn_message=message, selected_post_id=None)
    state[REGENERATE_IDS_KEY] = list(ids)
    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), planned or {"brief": "fix it", "sub_mode": "CREATE",
                                                             "redo_kind": "correction"}))
    assert summary["created"] == len(new_ids)
    for pid in new_ids:  # the board merges the new posts
        state["posts"].append({"id": pid, "post": f"corrected {pid}", "language": "English",
                               **language_stamp(f"corrected {pid}", "English")})
    return seen


async def test_a_second_correction_of_an_older_post_keeps_the_first(monkeypatch, fake_redis):  # noqa: F811
    """A second correction of an older batch's post handed the
    writer only its original and the new message, so the first was undone (Saturday back to
    Sunday, 4h28 back to 4h38: 3 of 3). Each new post keeps the user's corrections beside its
    original; the next correction's writer gets them all; a newer create and a restore keep them."""
    from app.agents.graph.pipeline.planner import CORRECTION_TASK, CLOSER_TASK
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    state = with_newer_batch(state_with_batch(_session_id="t206-r4-older"))
    first = await _correct(monkeypatch, state, ["p0", "p1"], FIRST_FIX, ["p0x", "p1x"])
    assert all(norm.plan.brief == CORRECTION_TASK for _brief, norm in first)  # nothing earlier yet
    fixes = state[LATEST_BATCH_KEY][CORRECTIONS_KEY]
    assert fixes["p0x"] == [FIRST_FIX] and fixes["p1x"] == [FIRST_FIX]
    assert state[LATEST_BATCH_KEY]["sources"]["p0x"] == SOURCE

    second = await _correct(monkeypatch, state, ["p0x"], SECOND_FIX, ["p0y"])
    (brief, norm), = second
    assert norm.plan.source_text == SOURCE and norm.plan.brief.startswith(CORRECTION_TASK)
    assert FIRST_FIX in brief and SOURCE in brief and B_SOURCE not in brief
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p0y"] == [FIRST_FIX, SECOND_FIX]
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p1x"] == [FIRST_FIX]  # its sibling untouched

    # A newer create carries them; "closer to my original" keeps them as part of the original.
    state["posts"].append({"id": "c0", "post": "a new topic", "language": "English",
                           **language_stamp("a new topic", "English")})
    remember_redo_batch(state, {}, [], ["c0"], 1, "", False)
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY] == {"p0y": [FIRST_FIX, SECOND_FIX], "p1x": [FIRST_FIX]}
    state.update(_turn_message="Make post 1 closer to my original")
    state[REGENERATE_IDS_KEY] = ["p0y"]
    closer = normalize_plan(state, PostPlan(brief="closer", closer_to_original=True))
    assert closer.plan.source_text == SOURCE and closer.plan.brief.startswith(CLOSER_TASK)
    assert FIRST_FIX in closer.plan.brief and SECOND_FIX in closer.plan.brief

    # A third correction after it: all three reach the writer, in order.
    third_fix = "Redo post 1: km 31, not 30"
    (brief, _norm), = await _correct(monkeypatch, state, ["p0y"], third_fix, ["p0z"])
    assert brief.index(FIRST_FIX) < brief.index(SECOND_FIX)
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p0z"] == [FIRST_FIX, SECOND_FIX, third_fix]

    # A restore of the replaced post brings back its own corrections, never the later one's.
    state["posts"].append(next(p for p in state["archived_posts"] if p["id"] == "p0y"))
    state[REGENERATE_IDS_KEY] = ["p0y"]
    state.update(_turn_message="Redo post 2: it was 9 am")
    again = normalize_plan(state, PostPlan(brief="fix", redo_kind="correction"))
    assert FIRST_FIX in again.plan.brief and SECOND_FIX in again.plan.brief and third_fix not in again.plan.brief


async def test_a_second_correction_of_a_latest_batch_post_keeps_the_first(monkeypatch, fake_redis):  # noqa: F811
    """The latest batch's chain ("7 weekends", then "my sister") kept both only by the
    planner's reading of the chat; code now hands the writer the first beside the planner's brief."""
    state = with_newer_batch(state_with_batch(_session_id="t206-r4-latest"))
    weekends, sister = "Recreate post 4: it was 7 weekends, not 6", "Recreate post 4: my sister helped"
    await _correct(monkeypatch, state, ["b0"], weekends, ["b0x"],
                   {"brief": "7 weekends", "sub_mode": "FROM_TEXT", "redo_kind": "correction"})
    (brief, norm), = await _correct(monkeypatch, state, ["b0x"], sister, ["b0y"],
                                    {"brief": "add the sister", "sub_mode": "FROM_TEXT", "redo_kind": "correction"})
    assert norm.plan.source_text == B_SOURCE and norm.plan.brief.startswith("add the sister")
    assert weekends in brief and B_SOURCE in brief and SOURCE not in brief
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["b0y"] == [weekends, sister]


def test_posts_of_one_original_corrected_differently_are_written_each_with_its_own():
    """Two posts of one original, one corrected before, redone together: one shared plan
    would hand the other post that correction. One plan per post, each with its own; new versions
    and a pasted text carry none of another's, and a paste starts the post's list afresh."""
    from app.agents.graph.pipeline.planner import NAMED_CORRECTION_TASK
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    state = state_with_batch(_turn_message="Redo posts 1 and 2: three beds")
    state[LATEST_BATCH_KEY][CORRECTIONS_KEY] = {"p0": [FIRST_FIX]}
    state[REGENERATE_IDS_KEY] = ["p0", "p1"]
    norm = normalize_plan(state, PostPlan(brief="three beds", sub_mode="FROM_TEXT", redo_kind="correction"))
    items = norm.board_recreate
    assert [i.plan.source_text for i in items] == [SOURCE, SOURCE]
    assert items[0].plan.brief.startswith(NAMED_CORRECTION_TASK) and FIRST_FIX in items[0].plan.brief
    assert items[1].plan.brief == NAMED_CORRECTION_TASK
    assert norm.correction_message == "Redo posts 1 and 2: three beds"
    # The record: each new post its own list and this turn's message on top.
    prior = batch_before_redo(state, ["p0", "p1"])
    remember_redo_batch(state, prior, ["p0", "p1"], ["n0", "n1"], 3, SOURCE, False, norm.correction_message)
    fixes = state[LATEST_BATCH_KEY][CORRECTIONS_KEY]
    assert fixes["n0"] == [FIRST_FIX, norm.correction_message] and fixes["n1"] == [norm.correction_message]
    # New versions are no correction: the list is carried as it is.
    state.update(_turn_message="Recreate post 1")
    state[REGENERATE_IDS_KEY] = ["p0"]
    assert normalize_plan(state, PostPlan(brief="new", redo_kind="new_versions")).correction_message == ""
    remember_redo_batch(state, batch_before_redo(state, ["n0"]), ["n0"], ["v0"], 3, SOURCE, False)
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["v0"] == [FIRST_FIX, "Redo posts 1 and 2: three beds"]
    # A text pasted with a redo is a new original: none of the old corrections.
    remember_redo_batch(state, batch_before_redo(state, ["v0"]), ["v0"], ["w0"], 3, "Tea at dawn.", True)
    assert "w0" not in state[LATEST_BATCH_KEY][CORRECTIONS_KEY]


async def test_new_versions_of_corrected_posts_write_from_the_post(monkeypatch, fake_redis):  # noqa: F811
    """"Recreate posts 8 and 9" (new versions) of posts corrected
    twice handed each writer its uncorrected original, and one came back with "six weekends" and
    "my friend Max". r5 added the corrections beside it, path by path: new versions are
    written from the post alone, which holds every correction however made: no stored original,
    no list. The list is carried with the new posts for a later correction or "closer"."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    weekends, brother = "Redo posts 1 and 2: it was 9 weekends, not 7", "Redo posts 1 and 2: Max is my brother"
    state = state_with_batch(_session_id="t206-r5-versions")
    fix = {"brief": "fix it", "sub_mode": "FROM_TEXT", "redo_kind": "correction"}
    await _correct(monkeypatch, state, ["p0", "p1"], weekends, ["p0x", "p1x"], fix)
    await _correct(monkeypatch, state, ["p0x", "p1x"], brother, ["p0y", "p1y"], fix)
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p1y"] == [weekends, brother]

    versions = {"brief": "new versions of posts 1 and 2", "sub_mode": "FROM_TEXT", "source_text": SOURCE,
                "redo_kind": "new_versions"}
    both = await _correct(monkeypatch, state, ["p0y", "p1y"], "Recreate posts 1 and 2", ["p0z", "p1z"], versions)
    assert len(both) == 2
    for brief, norm in both:  # one plan per post, from the post alone
        assert norm.recreate_source_text and not norm.plan.source_text
        assert norm.recreate_source_text in brief and SOURCE not in brief and weekends not in brief
    # New versions are no correction: the list is carried as it is.
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p1z"] == [weekends, brother]

    # One post named, planned FROM_TEXT with no source, or as CREATE, or with the planner's copy.
    for planned in ({"brief": "a new take", "sub_mode": "FROM_TEXT", "redo_kind": "new_versions"},
                    {"brief": "a new take", "sub_mode": "CREATE", "redo_kind": "new_versions"},
                    {"brief": "a new take", "sub_mode": "FROM_TEXT", "source_text": SOURCE,
                     "redo_kind": "new_versions"}):
        state.update(_turn_message="Recreate post 2")
        state[REGENERATE_IDS_KEY] = ["p1z"]
        norm = normalize_plan(state, PostPlan(**planned))
        assert norm.recreate_source_text == "corrected p1z" and not norm.plan.source_text
        # Code's own task and the message, never the planner's brief.
        assert norm.recreate_request.startswith(NEW_VERSION_REQUEST) and "Recreate post 2" in norm.recreate_request
        assert "a new take" not in norm.recreate_request
    (brief, _norm), = await _correct(monkeypatch, state, ["p1z"], "Recreate post 2", ["p1v"],
                                     {"brief": "a new take", "sub_mode": "FROM_TEXT", "source_text": SOURCE,
                                      "redo_kind": "new_versions"})
    assert "corrected p1z" in brief and SOURCE not in brief and weekends not in brief
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p1v"] == [weekends, brother]

    # Several named at another count: one plan, from the posts' own texts.
    state.update(_turn_message="Recreate posts 1 and 2 as 4 posts")
    state[REGENERATE_IDS_KEY] = ["p0z", "p1v"]
    shared = normalize_plan(state, PostPlan(brief="new", sub_mode="FROM_TEXT", source_text=SOURCE, count=4,
                                            count_explicit=True, count_quote="4 posts", redo_kind="new_versions"))
    assert not shared.board_recreate and shared.plan.source_text == "corrected p0z\n\ncorrected p1v"


def test_each_task_from_the_original_allows_the_earlier_corrections():
    """"only that original's content goes in it" contradicted the list
    of earlier corrections, and an added fact ("this autumn") was dropped in 2 turns of 4."""
    from app.agents.graph.pipeline.planner import (
        CLOSER_TASK, CORRECTION_TASK, NAMED_CLOSER_TASK, NAMED_CORRECTION_TASK,
    )

    for task in (CLOSER_TASK, CORRECTION_TASK, NAMED_CLOSER_TASK, NAMED_CORRECTION_TASK):
        assert "every earlier correction of it listed below" in task


async def test_the_recreate_buttons_write_from_the_post_alone(monkeypatch, fake_redis):  # noqa: F811
    """The card's Recreate (and "Recreate with <model>", the same
    turn on another model) sets no regeneration ids, so the planner's copy of an original went to
    the writer as "Source text", and "9 weekends" and "my brother" came back as 7 and "my friend".
    Every button path writes from the post alone, whatever the planner copied: the
    selected post, the board (none selected), a post with no original stored."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    weekends, brother = "Redo posts 1 and 2: it was 9 weekends, not 7", "Redo posts 1 and 2: Max is my brother"
    state = state_with_batch(_session_id="t206-r6-buttons")
    fix = {"brief": "fix it", "sub_mode": "FROM_TEXT", "redo_kind": "correction"}
    await _correct(monkeypatch, state, ["p0", "p1"], weekends, ["p0x", "p1x"], fix)
    await _correct(monkeypatch, state, ["p0x", "p1x"], brother, ["p0y", "p1y"], fix)
    with_newer_batch(state)  # the planner's copy is the cafe original now
    # The planner copies the latest batch's original, or the right one, into the plan: neither decides.
    button = {"brief": "Recreate", "sub_mode": "FROM_TEXT"}
    seen = []

    async def writer(ctx, slug, brief, norm, index, guard):
        seen.append((brief, norm))
        return {"success": True, "post_id": f"new{len(seen)}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    for copied in (B_SOURCE, SOURCE):
        seen.clear()
        state.update(_turn_message="Recreate post 2", selected_post_id="p1y", **{TURN_INTENT_KEY: RECREATE_INTENT})
        state[REGENERATE_IDS_KEY] = []
        assert _summary(await _run(FakeCtx(state), {**button, "source_text": copied}))["created"] == 1
        (brief, norm), = seen
        assert norm.recreate_source_text == "corrected p1y" and not norm.plan.source_text
        assert norm.recreate_request is None
        assert "corrected p1y" in brief and SOURCE not in brief and B_SOURCE not in brief and weekends not in brief
        # The new version keeps its original and the list, for a later correction or "closer".
        assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["new1"] == [weekends, brother]
        state["posts"].append({"id": "p1y", "post": "corrected p1y", "language": "English",
                               **language_stamp("corrected p1y", "English")})

    # A post with no original stored: written from itself, the planner's copy dropped.
    state.update(selected_post_id="unrelated")
    alone = normalize_plan(state, PostPlan(**button, source_text=B_SOURCE))
    assert alone.recreate_source_text == "tea" and not alone.plan.source_text and alone.recreate_request is None

    # The board's Recreate, none selected: each post from itself alone.
    state.update(_turn_message="Recreate", selected_post_id=None)
    board = normalize_plan(state, PostPlan(**button, source_text=B_SOURCE))
    assert {"corrected p0y", "cafe variant b0", "tea"} <= {i.recreate_source_text for i in board.board_recreate}
    for item in board.board_recreate:
        assert not item.plan.source_text and item.recreate_request is None
        brief = build_brief(state, item, 0, 1, "English", "", "", "", "")
        assert SOURCE not in brief and B_SOURCE not in brief and weekends not in brief


async def test_a_new_subject_keeps_its_own_source_and_no_corrections(monkeypatch, fake_redis):  # noqa: F811
    """"rewrite post 2 from the cat text I sent above"
    (redo_kind=new_subject) had its source, an earlier message, replaced by the post's bike
    original and its corrections. It keeps its source, and the new post starts with none."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    cat = "I adopted Pixel, a grey cat, from the shelter last spring."
    weekends = "Redo post 2: it was 9 weekends, not 7"
    state = state_with_batch(_session_id="t206-r6-subject")
    await _correct(monkeypatch, state, ["p1"], weekends, ["p1x"],
                   {"brief": "fix it", "sub_mode": "FROM_TEXT", "redo_kind": "correction"})
    planned = {"brief": "a post about Pixel the cat", "sub_mode": "FROM_TEXT", "source_text": cat,
               "redo_kind": "new_subject"}
    state.update(_turn_message="Rewrite post 2 from the cat text I sent above")
    state[REGENERATE_IDS_KEY] = ["p1x"]
    norm = normalize_plan(state, PostPlan(**planned))
    assert norm.plan.source_text == cat and weekends not in norm.plan.brief
    (brief, _norm), = await _correct(monkeypatch, state, ["p1x"], "Rewrite post 2 from the cat text I sent above",
                                     ["p1c"], planned)
    assert cat in brief and SOURCE not in brief and weekends not in brief
    assert "p1c" not in (state[LATEST_BATCH_KEY].get(CORRECTIONS_KEY) or {})
    assert state[LATEST_BATCH_KEY]["sources"]["p1c"] == cat


EDITED = "My brother Max and I spent nine weekends on the garden monitor."


async def _edit_turn(monkeypatch, state, pid, message, text):
    """One EDIT turn through the edit dispatch: the router's change of post ``pid``'s text, merged."""
    from app.agents.graph.pipeline import edits
    from app.agents.graph.pipeline.schemas import EditOperation, EditPlan

    async def edit_op(ctx, op, index, **_kw):
        post = next(p for p in ctx.state["posts"] if p["id"] == op.post_id)
        post.update(post=text, **language_stamp(text, "English"))
        return {"success": True, "kind": "updated", "post_id": op.post_id}

    monkeypatch.setattr(edits, "_run_edit_op", edit_op)
    state.update(_turn_message=message, selected_post_id=None, **{TURN_INTENT_KEY: None})
    event = await edits.edit_dispatch_node(
        FakeCtx(state), EditPlan(operations=[EditOperation(post_id=pid, op="polish", instruction=message)]))
    assert event.output["updated"] == 1


@pytest.mark.parametrize("path", ["card", "recreate_with", "board", "typed"])
async def test_an_edit_turns_correction_holds_on_every_new_version(monkeypatch, fake_redis, path):  # noqa: F811
    """"In post 2 it was 9 weekends, not 7" and "Max is my brother"
    went as EDIT turns, recorded nothing, and "Recreate with Grok" wrote from the stored original as
    "Source text": "7 weekends" and "my friend" came back. Every new version writes from the post,
    which holds the edit, never the stored original; the edit's message is kept for "closer"."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    weekends, brother = "In post 2 it was 9 weekends, not 7.", "Max is my brother, not my friend. Fix post 2."
    state = state_with_batch(_session_id=f"t206-r7-{path}")
    await _edit_turn(monkeypatch, state, "p1", weekends, "My friend Max and I spent nine weekends on it.")
    await _edit_turn(monkeypatch, state, "p1", brother, EDITED)
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY] == {"p1": [weekends, brother]}
    assert state[LATEST_BATCH_KEY]["source_text"] == SOURCE  # the original stays as it was

    seen = []

    async def writer(ctx, slug, brief, norm, index, guard):
        seen.append((brief, norm))
        return {"success": True, "post_id": f"new{len(seen)}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    # The planner copies the user's original into the plan, as it did: it decides nothing.
    planned = {"brief": "Recreate", "sub_mode": "FROM_TEXT", "source_text": SOURCE}
    if path in ("card", "recreate_with"):
        state.update(_turn_message="Recreate post 2", selected_post_id="p1", **{TURN_INTENT_KEY: RECREATE_INTENT})
        if path == "recreate_with":
            state["models"] = {"slug": state["models"]["slug"], "picked": True}
    elif path == "board":
        state.update(_turn_message="Recreate", **{TURN_INTENT_KEY: RECREATE_INTENT})
    else:
        state.update(_turn_message="Give me a new version of post 2")
        state[REGENERATE_IDS_KEY] = ["p1"]
        planned = {**planned, "brief": "a new version of post 2", "redo_kind": "new_versions"}
    assert _summary(await _run(FakeCtx(state), planned))["created"] >= 1
    brief, norm = next((b, n) for b, n in seen if n.recreate_source_text == EDITED)
    assert not norm.plan.source_text and "## Source text" not in brief
    assert EDITED in brief and SOURCE not in brief and weekends not in brief and brother not in brief
    if path != "board":  # the board's new batch keeps no originals per post (not this change)
        # The new post keeps the original and both corrections, for a later "closer".
        assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["new1"] == [weekends, brother]


async def test_closer_after_edit_turns_keeps_their_corrections(monkeypatch, fake_redis):  # noqa: F811
    """"closer to my original" after corrections made by EDIT turns writes from the
    stored original with them listed; a style-only edit is listed as no fact to carry. A correction
    redo the planner also read as "closer" is kept too."""
    from app.agents.graph.pipeline.regeneration import CORRECTIONS_KEY

    weekends, brother = "In post 2 it was 9 weekends, not 7.", "Max is my brother, not my friend. Fix post 2."
    state = state_with_batch(_session_id="t206-r7-closer")
    await _edit_turn(monkeypatch, state, "p1", weekends, "My friend Max and I spent nine weekends on it.")
    await _edit_turn(monkeypatch, state, "p1", brother, EDITED)
    state.update(_turn_message="Make post 2 closer to my original")
    state[REGENERATE_IDS_KEY] = ["p1"]
    closer = normalize_plan(state, PostPlan(brief="closer", sub_mode="CREATE", closer_to_original=True))
    assert closer.plan.source_text == SOURCE and closer.recreate_source_text is None
    brief = build_brief(state, closer, 0, 1, "English", "", "", "", "")
    assert SOURCE in brief and weekends in brief and brother in brief and "only facts carry over" in brief

    # A correction redo read as closer too: its message joins the list.
    sister = "Rewrite post 2: my sister was waiting at the finish."
    await _correct(monkeypatch, state, ["p1"], sister, ["p1x"],
                   {"brief": "add the sister", "sub_mode": "FROM_TEXT", "redo_kind": "correction",
                    "closer_to_original": True})
    assert state[LATEST_BATCH_KEY][CORRECTIONS_KEY]["p1x"] == [weekends, brother, sister]

    # An edit of a post with no stored original, a translation, or a button's label records nothing.
    await _edit_turn(monkeypatch, state, "unrelated", "it was green tea", "green tea")
    assert "unrelated" not in state[LATEST_BATCH_KEY][CORRECTIONS_KEY]
