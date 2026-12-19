"""/A3: a replaced post keeps ONE calendar entry; an edit of one network's
version leaves every other version byte-identical.

A typed regeneration of a saved card (draft, queued or scheduled) archived the
card and wrote a NEW one: the Calendar kept the old text on the old entry (it would
publish) and the placement saved the new text as a second draft. Now the replacement
takes the entry over (``regeneration.carry_entries``), ``edit_drafts.write_saved_drafts``
writes its text onto the same draft (same time, same status), ``create_place._place``
never places it again, and a "restore" hands the entry back with the old text.

"make the LinkedIn version longer, keep the other networks" rewrote the shared text
and every network was re-adapted. ``EditOperation.network`` scopes the op
(``network_edit``). No test calls a model: the writer answers from ``responses``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from app.agents.graph.pipeline.create_place import _place
from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.edit_planner_recovery import edit_planner_payload
from app.agents.graph.pipeline.network_edit import NO_VERSION, VERSIONS_KEPT_KEY, VERSIONS_SET_KEY
from app.agents.graph.pipeline import dispatch
from app.agents.graph.pipeline.authorization import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.regeneration import (
    COMBINE_KEY, KEPT_ENTRIES_KEY, REGENERATE_IDS_KEY, carry_archived_entries, settle_regeneration,
)
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.routing import route_mapper
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.tools.post_core_manage import restore_last_archived_core
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.sessions.accounts import CONTEXTS_KEY
from app.services.sessions.post_updates import merge_post_update
from tests.factories import make_post, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.test_graph_edit_polish import WRITER_SLUG, _pinned_model_config  # noqa: F401  (autouse fixture)
from tests.test_graph_dispatch_node import _offline_batch_guard, _run, _summary  # noqa: F401  (autouse fixture)
from tests.test_typed_regeneration import state_with_batch

LATER = "2030-01-01T00:00:00+00:00"


# ---------------------------------------------------------------------------
# the replacement takes the entry over; restore hands it back
# ---------------------------------------------------------------------------


def _regen_state(target: dict, *, replacement_text: str = "new text") -> dict:
    new = make_session_post(id="new0", post=replacement_text, social_connection_id=target.get("social_connection_id"))
    return {"posts": [target], "_turn_archived_count": 0, "_pending_post:new0": new}


def test_a_saved_targets_replacement_takes_its_entry_and_the_archive_keeps_the_id():
    target = make_session_post(id="p0", post="old", saved_draft_id="d0", placed_at=LATER)
    target["saved_revision"] = target["updated_at"]
    state = _regen_state(target)

    assert settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1) is False

    new = state["_pending_post:new0"]
    assert new["saved_draft_id"] == "d0" and new["placed_at"] == LATER
    assert new["saved_revision"] is None  # behind its draft: the write puts the new text on it
    assert [p["id"] for p in state["archived_posts"]] == ["p0"]
    assert state["archived_posts"][0]["saved_draft_id"] == "d0"


def test_an_unsaved_targets_replacement_holds_no_entry():
    state = _regen_state(make_session_post(id="p0", post="old"))
    settle_regeneration(state, ["p0"], [{"success": True, "post_id": "new0"}], 1)
    assert "saved_draft_id" not in state["_pending_post:new0"]


def test_restore_hands_the_entry_back_to_the_restored_card():
    holder = make_session_post(id="new0", post="new", saved_draft_id="d0", placed_at=LATER)
    holder["saved_revision"] = holder["updated_at"]
    archived = make_session_post(id="p0", post="old", saved_draft_id="d0", archived_at=LATER)
    archived["saved_revision"] = archived["updated_at"]
    state = {"posts": [holder], "archived_posts": [archived]}

    assert restore_last_archived_core(state)["success"]

    by_id = {p["id"]: p for p in state["posts"]}
    assert by_id["p0"]["saved_draft_id"] == "d0" and by_id["p0"]["saved_revision"] is None
    assert not {"saved_draft_id", "saved_revision", "placed_at"} & set(by_id["new0"])


def _saved_card(draft, x, text):
    post = make_session_post(post=text, social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    post["saved_revision"] = post["updated_at"]
    return post


@pytest.mark.db
@pytest.mark.parametrize("status", ["draft", "scheduled"])
def test_a_replaced_saved_post_keeps_one_entry_with_the_new_text_same_time_and_status(db, user, fake_redis, status):
    x = make_x_connection(db, user)
    at = datetime(2030, 3, 4, 9, 30, tzinfo=timezone.utc)
    draft = make_post(db, user, content="old text #Lviv", status=status, social_connection_id=x.id, event_date=at)
    delivery = (make_scheduled_post(db, user, draft, x, status="pending", scheduled_at=at)
                if status == "scheduled" else None)
    db.commit()
    before = db.query(Post).filter(Post.user_id == user.id).count()
    target = _saved_card(draft, x, "old text #Lviv")
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id), **_regen_state(target)}
    state["_pending_post:new0"]["post"] = "the replacement"

    settle_regeneration(state, [target["id"]], [{"success": True, "post_id": "new0"}], 1)
    # A scheduled one says it stays scheduled, at its own time and account.
    assert asyncio.run(write_saved_drafts(state)) == ([] if delivery is None else [
        "Post 1 stays scheduled for Mon Mar 4, 9:30 on X — the new text replaced the old one there."])
    # The placement (a plan chat's default) never saves it as a second entry.
    assert _place(str(user.id), state, [state["_pending_post:new0"]], {"kind": "drafts"}) == ([], {}, {})

    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    assert draft.content == "the replacement" and draft.status == status and draft.event_date == at
    if delivery is not None:
        row = db.get(ScheduledPost, delivery.id)
        assert row.status == "pending" and row.scheduled_at == at
    new = state["_pending_post:new0"]
    assert new["saved_draft_id"] == str(draft.id) and new["saved_revision"] == new["updated_at"]

    # "restore": the old card is the entry again, with its text — still one entry.
    state["posts"] = [new]
    assert restore_last_archived_core(state)["success"]
    assert asyncio.run(write_saved_drafts(state)) == []
    db.expire_all()
    assert draft.content == "old text #Lviv" and draft.status == status
    assert db.query(Post).filter(Post.user_id == user.id).count() == before


@pytest.mark.db
def test_a_replacement_whose_draft_is_gone_is_placed_as_a_new_post(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="old", status="archived", social_connection_id=x.id)
    db.commit()
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id),
             **_regen_state(_saved_card(draft, x, "old"))}

    settle_regeneration(state, [state["posts"][0]["id"]], [{"success": True, "post_id": "new0"}], 1)
    asyncio.run(write_saved_drafts(state))

    assert "saved_draft_id" not in state["_pending_post:new0"]


@pytest.mark.db
def test_a_replacement_of_a_failed_publish_is_a_fresh_draft_and_the_old_entry_keeps_its_text(db, user, fake_redis):  # noqa: F811
    """"Recreate all posts" gave the new card the failed post's draft, and it
    read "Failed · X" for text never sent. A settled entry stays the old text's."""
    from tests.factories.scheduling import make_publish_task

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="old", status="draft", social_connection_id=x.id)
    make_publish_task(db, user, status="failed", post=draft, connection=x)
    db.commit()
    state = {"_user_id": str(user.id), "social_connection_id": str(x.id),
             **_regen_state(_saved_card(draft, x, "old"))}
    target_id = state["posts"][0]["id"]

    assert settle_regeneration(state, [target_id], [{"success": True, "post_id": "new0"}], 1) is False
    asyncio.run(write_saved_drafts(state))

    assert "saved_draft_id" not in state["_pending_post:new0"]
    assert [p["id"] for p in state["archived_posts"]] == [target_id]  # archived, never kept on the board
    db.expire_all()
    assert draft.content == "old"


# ---------------------------------------------------------------------------
# one network's version
# ---------------------------------------------------------------------------

X1, TH, BS, LI = "x-1", "threads-1", "bluesky-1", "linkedin-1"
CONTEXTS = {
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
    LI: {"platform": "linkedin", "username": "li", "text_limit": 3000},
}
SHARED = "Our bakery bakes sourdough every Friday. #sourdough"
OWN = {TH: {"target": True, "parts_override": ["Threads take on sourdough Fridays."]},
       BS: {"target": True, "parts_override": ["Sky take."]}, LI: {"target": True}}
LONGER = "A much longer LinkedIn version about our Friday sourdough, the starter and the team. " * 3


def _chat(**post_extra) -> dict:
    post = {"id": "p1", "post": SHARED, "parts": None, "model": WRITER_SLUG,
            "per_connection_settings": {k: dict(v) for k, v in OWN.items()}, **post_extra}
    return {
        "mode": {"name": "Auto", "slug": "auto"},
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, TH, BS, LI], CONTEXTS_KEY: CONTEXTS,
        "posts": [post],
    }


async def _never(*_a, **_k):
    raise AssertionError("no network may be re-adapted")


async def _no_style(*_a, **_k):
    return ""


@pytest.mark.asyncio
async def test_a_linkedin_only_edit_changes_that_version_and_nothing_else():
    ctx = FakeCtx(_chat(), responses=[f'{{"text": "{LONGER.strip()}", "parts": null}}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make the LinkedIn version longer",
                       network="LinkedIn")

    result = await _run_edit_op(ctx, op, 0)
    assert result["success"] and result["kind"] == "updated"
    assert "LinkedIn version only" in ctx.run_calls[0]["node_input"]
    assert SHARED in ctx.run_calls[0]["node_input"]  # it had none: made from the shared text
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []

    update = ctx.state["_pending_update:p1"]
    assert update[VERSIONS_KEPT_KEY] and update["content"] == SHARED
    merged = merge_post_update(ctx.state["posts"][0], update, LATER)
    settings = merged["per_connection_settings"]
    assert merged["post"] == SHARED
    assert settings[LI]["parts_override"] == [LONGER.strip()]
    assert settings[TH] == OWN[TH] and settings[BS] == OWN[BS]


@pytest.mark.asyncio
async def test_an_edit_of_the_main_networks_text_is_its_own_version_and_the_shared_text_stays():
    """Plan S4 D3."""
    ctx = FakeCtx(_chat(), responses=['{"text": "X only: sourdough Fridays.", "parts": null}'])
    op = EditOperation(post_id="p1", op="polish", instruction="Shorten the X version", network="twitter")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    assert await refresh_edited_versions(ctx, write=_never, style=_no_style) == []

    update = ctx.state["_pending_update:p1"]
    assert update[VERSIONS_SET_KEY] == [X1]
    merged = merge_post_update(ctx.state["posts"][0], update, LATER)
    settings = merged["per_connection_settings"]
    assert merged["post"] == SHARED
    assert settings[X1] == {"parts_override": ["X only: sourdough Fridays."]} and merged["own_versions"] == [X1]
    assert settings[TH] == OWN[TH] and settings[BS] == OWN[BS] and settings[LI] == OWN[LI]


@pytest.mark.asyncio
async def test_a_network_the_chat_does_not_post_to_is_said_and_nothing_is_staged():
    state = _chat()
    state["social_connection_ids"] = [X1, TH]
    state["posts"][0]["per_connection_settings"].pop(LI)  # nor does the post (a targeted one is its: A4b)
    ctx = FakeCtx(state, responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Longer LinkedIn", network="linkedin")

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and "no LinkedIn account" in result["reason"]
    assert result["failure_kind"] == NO_VERSION  # guidance in the reply, never "Failed:"
    assert "_pending_update:p1" not in ctx.state and not ctx.run_calls


def test_the_planner_sees_the_networks_and_each_own_version():
    payload = edit_planner_payload({**_chat(), "_turn_message": "make the LinkedIn version longer"})
    assert "Networks this chat posts to: X, Threads, Bluesky, LinkedIn" in payload
    assert "[1] Threads version: Threads take on sourdough Fridays." in payload
    assert "LinkedIn version" not in payload.split("Networks this chat posts to")[1].split("\n\n")[0].split("\n", 1)[-1]


def test_an_unscoped_op_has_no_network_and_a_named_one_is_kept_whatever_it_is():
    assert EditOperation(post_id="p1", op="polish", instruction="x").network == ""
    assert EditOperation(post_id="p1", op="polish", instruction="x", network="Twitter").network == "x"
    # A network Postory has no account for is kept, so code can say so.
    assert EditOperation(post_id="p1", op="polish", instruction="x", network="Reddit?").network == "reddit"


# ---------------------------------------------------------------------------
# a network the post has no version on is refused, never edited elsewhere
# ---------------------------------------------------------------------------


def _one_account_chat() -> dict:
    state = _chat()
    state["social_connection_ids"] = [X1]
    state["posts"][0]["per_connection_settings"] = {}
    return state


@pytest.mark.asyncio
@pytest.mark.parametrize("network, said", [
    ("reddit", "Postory does not post to Reddit"),
    ("linkedin", "no LinkedIn account"),
])
async def test_a_one_account_chat_refuses_another_networks_version(network, said):
    ctx = FakeCtx(_one_account_chat(), responses=['{"text": "never", "parts": null}'])
    ctx.state["_connected_accounts"] = [{"id": X1, "platform": "x", "username": "me"}]
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make it longer", network=network)

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and said in result["reason"]
    assert "_pending_update:p1" not in ctx.state and not ctx.run_calls
    assert ctx.state["posts"][0]["post"] == SHARED


@pytest.mark.asyncio
async def test_the_one_connected_account_not_on_the_post_is_added_for_its_version():
    """Tester round: "and for bluesky too" was refused with "Add your Bluesky account to
    the post (Write for)" though it was connected — the edit adds it and writes its version."""
    ctx = FakeCtx(_one_account_chat(), responses=['{"text": "The LinkedIn take.", "parts": null}'])
    ctx.state["_connected_accounts"] = [{"id": X1, "platform": "x"}, {"id": LI, "platform": "linkedin"}]
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make it longer", network="linkedin")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"]
    settings = ctx.state["_pending_update:p1"]["per_connection_settings"]
    assert settings[LI]["target"] is True and settings[LI]["parts_override"] == ["The LinkedIn take."]
    assert ctx.state["_pending_update:p1"]["content"] == SHARED


@pytest.mark.asyncio
async def test_a_one_account_chat_edits_its_own_network_as_the_post():
    ctx = FakeCtx(_one_account_chat(), responses=['{"text": "X: sourdough on Fridays.", "parts": null}'])
    op = EditOperation(post_id="p1", op="polish", instruction="Shorten the X version", network="x")

    assert (await _run_edit_op(ctx, op, 0))["success"]
    assert ctx.state["_pending_update:p1"]["content"] == "X: sourdough on Fridays."


@pytest.mark.asyncio
async def test_a_network_postory_does_not_post_to_is_refused_in_a_four_account_chat():
    ctx = FakeCtx(_chat(), responses=['{"text": "never", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Longer", network="Reddit")

    result = await _run_edit_op(ctx, op, 0)

    assert not result["success"] and "Postory does not post to Reddit" in result["reason"]
    assert "_pending_update:p1" not in ctx.state and not ctx.run_calls


def test_the_planner_sees_a_one_account_chats_only_network():
    payload = edit_planner_payload({**_one_account_chat(), "_turn_message": "make the LinkedIn version longer"})
    assert "Networks this chat posts to: X only" in payload


# ---------------------------------------------------------------------------
# several posts made one regenerate as one post written from their texts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("intent", ["EDIT", "THREAD_EDIT", "CREATE"])
def test_combining_posts_regenerates_them_as_one_whatever_the_intent(intent):
    # "Combine posts 1 and 2 into one" came as EDIT: post 1 was edited alone and the
    # reply said post 2 "was not provided".
    state = state_with_batch(_turn_message="Combine posts 1 and 2 into one")
    route_mapper(FakeCtx(state), {"intent": intent, "combine_post_ids": ["p0", "p1"]})
    assert state["_turn_intent"] == "CREATE"
    assert state[REGENERATE_IDS_KEY] == ["p0", "p1"] and state[COMBINE_KEY] is True


@pytest.mark.parametrize("decision", [
    {"intent": "EDIT", "combine_post_ids": ["p0"]},             # one post is no combination
    {"intent": "EDIT", "combine_post_ids": ["p0", "foreign"]},  # an id not on the board
    {"intent": "IMAGE", "combine_post_ids": ["p0", "p1"]},
])
def test_a_combination_that_is_not_one_leaves_the_route_alone(decision):
    state = state_with_batch(_turn_message="Combine them")
    route_mapper(FakeCtx(state), decision)
    assert state["_turn_intent"] == decision["intent"] and not state.get(REGENERATE_IDS_KEY)
    assert not state.get(COMBINE_KEY)


def test_a_combination_writes_one_post_and_its_writer_sees_every_text():
    state = state_with_batch(_turn_message="Rewrite posts 1 to 3 as one post")
    state[REGENERATE_IDS_KEY], state[COMBINE_KEY] = ["p0", "p1", "p2"], True

    norm = normalize_plan(state, PostPlan(brief="one post from the three"))

    assert norm.total_posts == 1 and norm.regeneration_ids == ["p0", "p1", "p2"]
    assert norm.combine_source_texts == ["garden variant 0", "garden variant 1", "garden variant 2"]
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "## Posts being combined into this one" in brief
    assert all(f"garden variant {i}" in brief for i in range(3))


async def test_a_combination_replaces_its_targets_with_the_one_post(monkeypatch, fake_redis):  # noqa: F811
    state = state_with_batch(_session_id="t105-combine", _turn_message="Combine posts 1 and 2 into one")
    state[REGENERATE_IDS_KEY], state[COMBINE_KEY] = ["p0", "p1"], True

    async def writer(ctx, slug, brief, norm, index, guard):
        assert "garden variant 0" in brief and "garden variant 1" in brief
        ctx.state[f"_pending_post:new{index}"] = make_session_post(id=f"new{index}", post="both")
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "one post"}))

    assert summary["created"] == 1
    assert {p["id"] for p in state["archived_posts"]} == {"p0", "p1"}
    assert [p["id"] for p in state["posts"]] == ["p2", "unrelated"]


# ---------------------------------------------------------------------------
# the Recreate button carries the entry as the typed redo does
# ---------------------------------------------------------------------------


async def test_the_recreate_button_on_a_saved_post_hands_its_entry_to_the_new_one(monkeypatch, fake_redis):  # noqa: F811
    state = state_with_batch(_session_id="t105-button", _turn_message="Recreate", selected_post_id="p1")
    state["posts"][1].update(saved_draft_id="d1", saved_revision="r1", placed_at=LATER)
    state[TURN_INTENT_KEY] = RECREATE_INTENT

    async def writer(ctx, slug, brief, norm, index, guard):
        ctx.state[f"_pending_post:new{index}"] = make_session_post(id=f"new{index}", post="fresh")
        return {"success": True, "post_id": f"new{index}"}

    monkeypatch.setattr(dispatch, "run_one_post", writer)
    summary = _summary(await _run(FakeCtx(state), {"brief": "Recreate"}))

    assert summary["created"] == 1
    new = state["_pending_post:new0"]
    assert new["saved_draft_id"] == "d1" and new["saved_revision"] is None and new["placed_at"] == LATER
    # It is that draft now: the placement never saves it as a second entry.
    assert _place("u", state, [new], {"kind": "drafts"}) == ([], {}, {})


def test_a_saved_card_no_replacement_took_goes_back_on_the_board():
    saved = make_session_post(id="a", post="old a", saved_draft_id="da")
    plain = make_session_post(id="b", post="old b")
    state = {"posts": [], "archived_posts": [{**saved, "archived_at": LATER}, {**plain, "archived_at": LATER}],
             "_turn_archived_count": 2, "_pending_post:n0": make_session_post(id="n0", post="new")}

    left = carry_archived_entries(state, ["b", "a"], [{"success": True, "post_id": "n0"}])

    # "b" came first but holds no entry: the new post takes "a"'s.
    assert left == [] and state["_pending_post:n0"]["saved_draft_id"] == "da"
    state = {"posts": [], "archived_posts": [{**saved, "archived_at": LATER},
                                             {**make_session_post(id="c", post="old c", saved_draft_id="dc"),
                                              "archived_at": LATER}],
             "_turn_archived_count": 2, "_pending_post:n0": make_session_post(id="n0", post="new")}
    left = carry_archived_entries(state, ["a", "c"], [{"success": True, "post_id": "n0"}])
    assert left == ["c"] and [p["id"] for p in state["posts"]] == ["c"]
    assert state["_turn_archived_count"] == 1 and state[KEPT_ENTRIES_KEY] == ["c"]


# "make the X version a bit shorter" said "now 274 characters (was 296)" while the open
# Threads tab still read 296: a measured length of one network's version names the version.

def _headline(ctx, op, result):
    from app.agents.graph.pipeline.turn_headline import edit_done, edit_headline

    return edit_headline(ctx.state, edit_done(ctx.state, [op], [result]))


@pytest.mark.asyncio
async def test_a_relative_length_of_one_version_names_the_version_in_the_reply():
    # Threads' own version: 34 characters; "a bit shorter" aims for 29 (band 27-31).
    ctx = FakeCtx(_chat(), responses=['{"text": "Threads take on sourdough!", "parts": null}',
                                      '{"text": "Threads take on our sourdough.", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Make the Threads version a bit shorter",
                       network="Threads", relative_length="a_bit_shorter", change_note="shorter Threads version")

    result = await _run_edit_op(ctx, op, 0)

    assert result["success"] and result["network"] == "threads" and result["lengths"] == [34, 30]
    assert _headline(ctx, op, result) == "Updated post 1: Threads version now 30 characters (was 34)."


@pytest.mark.asyncio
async def test_a_named_number_on_one_version_names_the_version_in_the_reply():
    ctx = FakeCtx(_chat(), responses=['{"text": "Threads: sourdough Fridays.", "parts": null}'])
    op = EditOperation(post_id="p1", op="rewrite", instruction="Cut the Threads version to under 30 characters",
                       network="Threads", change_note="under 30 characters")

    result = await _run_edit_op(ctx, op, 0, user_char_limit=30, char_limit_is_max=True)

    assert _headline(ctx, op, result) == "Updated post 1: Threads version now 27 characters (was 34)."


@pytest.mark.asyncio
async def test_a_version_edit_with_no_length_keeps_the_planners_note():
    ctx = FakeCtx(_chat(), responses=['{"text": "Threads take on sourdough Fridays! 🍞", "parts": null}'])
    op = EditOperation(post_id="p1", op="polish", instruction="Add an emoji to the Threads version",
                       network="Threads", change_note="added an emoji to Threads")

    result = await _run_edit_op(ctx, op, 0)

    assert "lengths" not in result and "length_ask" not in result
    assert _headline(ctx, op, result) == "Updated post 1: added an emoji to Threads."
