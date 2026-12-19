"""Graph pipeline, end to end: the EDIT / THREAD_EDIT / MANAGE / CONSULT branches.

Same harness as `tests/test_graph_pipeline_integration.py` (see
`tests/factories/graph_pipeline_harness.py`): the real `build_root_workflow()`
on a real Runner, with only the LLM agents and the writer seam faked.
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.shared.constants import (
    ARCHIVE_OFFER_KEY,
    ARCHIVE_POSTS_INTENT,
    TURN_INTENT_KEY,
    TURN_OFFER_ID_KEY,
)
from app.agents.graph.pipeline.schemas import WriterOutput

from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture import)
    agent_stub,
    drive,
    graph_env,
    graph_state,
    make_post,
    pending_posts,
    reply,
    stub_writer,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.asyncio


# --------------------------------------------------------------------------- #
# EDIT branch
# --------------------------------------------------------------------------- #
async def test_edit_rewrite_stages_a_pending_update_and_leaves_the_original_intact(monkeypatch):
    """rewrite must not mutate `posts` during the run — the post-run merge archives the
    old copy first, so an in-place write would lose the undo history."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "EDIT"}))
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {
        "operations": [{"post_id": "p1", "op": "rewrite", "instruction": "Make it shorter"}],
    }))
    stub_writer(monkeypatch, WriterOutput(text="short version", parts=None))

    events, state = await drive(
        graph_state(posts=[make_post("p1", "the long original")]), "make it shorter"
    )

    assert state["_pending_update:p1"]["content"] == "short version"
    assert state["posts"][0]["post"] == "the long original"
    assert reply(events) == "Updated post 1."
    assert not state.get("_noop")


async def test_edit_translate_creates_a_sibling_post_instead_of_updating(monkeypatch):
    """Translation is additive by contract; staging an update would destroy the source."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "EDIT"}))
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {
        "operations": [{
            "post_id": "p1", "op": "translate",
            "instruction": "Translate", "target_language": "Spanish",
        }],
    }))
    stub_writer(monkeypatch, WriterOutput(text="hola mundo", parts=None))

    events, state = await drive(graph_state(posts=[make_post("p1")]), "add a Spanish version")

    assert [p["post"] for p in pending_posts(state)] == ["hola mundo"]
    assert "_pending_update:p1" not in state
    assert reply(events) == "Added a Spanish version of post 1 as post 2."


async def test_edit_planner_error_is_relayed_and_no_writer_runs(monkeypatch):
    """A planner-declared error is a no-op turn: relay it verbatim and don't charge."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "EDIT"}))
    monkeypatch.setattr(pw, "create_edit_planner", agent_stub("edit_planner", {
        "operations": [], "error": "No posts to edit.",
    }))
    calls = stub_writer(monkeypatch)

    events, state = await drive(graph_state(), "make it funnier")

    assert reply(events) == "No posts to edit."
    assert state["_noop"] is True
    assert calls == []


# --------------------------------------------------------------------------- #
# THREAD_EDIT branch
# --------------------------------------------------------------------------- #
async def test_thread_edit_compound_plan_applies_in_original_index_space(monkeypatch):
    """Every planner index references the ORIGINAL thread. Mixing a reorder with an add
    and a remove is where a naive in-order apply silently targets the wrong part."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", {
        "operations": [
            {"action": "reorder", "post_id": "t1", "order": [3, 1, 2]},
            {"action": "remove", "post_id": "t1", "index": 1},
            {"action": "add", "post_id": "t1", "content": "D", "position": 0},
        ],
    }))
    seed = graph_state(
        posts=[make_post("t1", parts=["A", "B", "C"], db_post_id=str(uuid.uuid4()))]
    )

    events, state = await drive(seed, "shuffle the thread")

    assert state["posts"][0]["parts"] == ["C", "B", "D"]
    assert reply(events) == "Updated post 1: added a part, removed a part, reordered the parts."
    assert state["archived_posts"], "no restore snapshot was taken before mutating"
    assert state["_thread_shadow_sync"] == ["t1"]


@pytest.mark.parametrize(
    "plan, expected",
    [
        ({"operations": [], "error": "No thread post exists."}, "No thread post exists."),
        (
            {"operations": [{"action": "edit", "post_id": "t1", "index": 8, "content": "x"}]},
            "Failed: Part index 8 is out of range (1..3).",
        ),
    ],
    ids=["planner_error", "index_out_of_range"],
)
async def test_thread_edit_failures_are_relayed_and_never_billed(monkeypatch, plan, expected):
    """Both the planner's own refusal and a core rejection must end as a no-op turn."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "THREAD_EDIT"}))
    monkeypatch.setattr(pw, "create_thread_planner", agent_stub("thread_planner", plan))

    events, state = await drive(
        graph_state(posts=[make_post("t1", parts=["A", "B", "C"])]), "fix the thread"
    )

    assert reply(events) == expected
    assert state["_noop"] is True
    assert state["posts"][0]["parts"] == ["A", "B", "C"]


# --------------------------------------------------------------------------- #
# MANAGE branch
# --------------------------------------------------------------------------- #
def _click(state: dict, offer: dict) -> dict:
    """The archive offer's button: its intent and the offer's id."""
    return dict(state, **{TURN_INTENT_KEY: ARCHIVE_POSTS_INTENT, TURN_OFFER_ID_KEY: offer["offer_id"]})


async def test_manage_archive_is_an_offer_and_the_click_clears_the_selection(monkeypatch):
    """A typed "remove it" lists the post and archives nothing; the offer's click
    archives it and drops the selection — a dangling selected_post_id scopes every later turn to a
    post that no longer exists."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "MANAGE"}))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "archive", "post_id": "p2"}],
    }))
    seed = graph_state(
        posts=[make_post("p1"), make_post("p2", "about tea"), make_post("p3")], selected_post_id="p2",
    )

    events, state = await drive(seed, "remove it")

    assert [p["id"] for p in state["posts"]] == ["p1", "p2", "p3"] and not state.get("archived_posts")
    assert reply(events) == ("This post will go to your Archive:\n- about tea\n\n"
                             "Nothing is archived yet — press Archive post below to confirm, or Cancel.")
    assert state["_noop"] is True  # a manage turn writes no post

    events, state = await drive(_click(state, state[ARCHIVE_OFFER_KEY]), "Archive post")

    assert [p["id"] for p in state["posts"]] == ["p1", "p3"]
    assert [p["id"] for p in state["archived_posts"]] == ["p2"]
    assert state["selected_post_id"] is None
    assert reply(events) == "Moved \u201cabout tea\u201d to your Archive."
    assert state[ARCHIVE_OFFER_KEY] is None and state["_noop"] is True


async def test_manage_typed_clear_all_offers_and_the_click_archives(monkeypatch):
    """Text never archives every post. A typed "clear the posts" lists them in one
    offer; the click (intent "archive_posts" with the offer's id) moves every post to the archive."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub(
        "intent_router", {"intent": "MANAGE", "asks_to_replace_all": True},
    ))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "archive_all"}],
    }))
    seed = graph_state(posts=[make_post(f"p{i}") for i in range(4)])

    events, state = await drive(seed, "clear the posts")

    assert len(state["posts"]) == 4 and not state.get("archived_posts")
    assert reply(events).startswith("These 4 posts will go to your Archive:")
    offer = state[ARCHIVE_OFFER_KEY]
    assert offer["kind"] == "manage" and len(offer["posts"]) == 4

    events, state = await drive(_click(state, offer), "Archive 4 posts")

    assert state["posts"] == []
    assert len(state["archived_posts"]) == 4
    assert reply(events) == "Moved 4 posts to your Archive."


async def test_an_archive_click_spends_only_its_own_reply_offer(monkeypatch):
    """A click with another offer's id, or after a later turn replaced the offer, archives nothing."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "MANAGE"}))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "archive", "post_id": "p1"}],
    }))
    _, state = await drive(graph_state(posts=[make_post("p1"), make_post("p2")]), "delete the first")
    offer = state[ARCHIVE_OFFER_KEY]

    events, after = await drive(_click(state, {"offer_id": "crafted"}), "Archive post")
    assert [p["id"] for p in after["posts"]] == ["p1", "p2"]
    assert reply(events).startswith("That button has expired")

    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "show_history"}],
    }))
    _, later = await drive(dict(state, **{TURN_INTENT_KEY: None}), "show history")
    assert later[ARCHIVE_OFFER_KEY] is None
    _, after = await drive(_click(later, offer), "Archive post")
    assert [p["id"] for p in after["posts"]] == ["p1", "p2"]


async def test_qa_case_delete_the_second_of_one_archived_post_deletes_nothing(monkeypatch):
    """qa: one archived post, "delete the second" → «Permanently deleted!». The
    agent never deletes forever: the reply names the Archive or the count."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "MANAGE"}))
    archived = [make_post("a1", "the kept copy", archived_at="2026-07-01T00:00:00+00:00")]
    for misread in (2, 1):
        monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
            "operations": [{"action": "delete_forever", "position": misread, "list": "archived"}],
        }))
        events, state = await drive(
            graph_state(archived_posts=list(archived), _reply_about_archive=True), "delete the second"
        )
        assert [p["id"] for p in state["archived_posts"]] == ["a1"]
        assert "Permanently deleted" not in reply(events)
        if misread == 2:
            assert reply(events).startswith("That post isn't in your archive")
        else:
            assert reply(events).startswith("Only you can delete posts permanently")


async def test_manage_show_history_is_read_only_and_newest_first(monkeypatch):
    """show_history renders the archive; it must not move a single post."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "MANAGE"}))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "show_history"}],
    }))
    seed = graph_state(
        posts=[make_post("p1")],
        archived_posts=[
            make_post("a1", "oldest", archived_at="2026-07-01T00:00:00+00:00"),
            make_post("a2", "middle", archived_at="2026-07-02T00:00:00+00:00"),
            make_post("a3", "newest", archived_at="2026-07-03T00:00:00+00:00"),
        ],
    )
    before = json.dumps([seed["posts"], seed["archived_posts"]], sort_keys=True)

    events, state = await drive(seed, "show history")

    assert reply(events) == "Archived posts:\n1. newest\n2. middle\n3. oldest"
    assert json.dumps([state["posts"], state["archived_posts"]], sort_keys=True) == before


async def test_manage_save_to_drafts_writes_one_draft_owned_by_the_state_user(db, user, monkeypatch):
    """The only DB write in this domain. It must take the owner from session state —
    a request-scoped user here would let one chat write into another user's drafts.
    The post's legacy versioned slug must land normalized, or the draft is labelled
    with a model slug the rest of the app no longer resolves."""
    from app.models.post import Post

    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "MANAGE"}))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [{"action": "save_to_drafts", "post_id": "p1"}],
    }))
    seed = graph_state(
        posts=[make_post("p1", "draft me", model="opus-4-6")], _user_id=str(user.id)
    )

    events, _ = await drive(seed, "save it to drafts")

    rows = db.query(Post).filter(Post.user_id == user.id).all()
    assert len(rows) == 1
    assert (rows[0].content, rows[0].status, rows[0].model) == ("draft me", "draft", "opus")
    # On no account, the reply says so — never a bare "Saved to drafts!".
    assert reply(events).startswith("Saved to drafts!\n\nYou have no account connected, so it is a draft on no account")


# --------------------------------------------------------------------------- #
# CONSULT + domain isolation
# --------------------------------------------------------------------------- #
async def test_consult_payload_carries_the_cited_sources_digest_then_the_conversation(monkeypatch):
    """A follow-up like "where did you get this?" is answerable only if earlier KB
    citations are replayed into the payload — the tail carries text, not sources."""
    seen: list = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CONSULT"}))
    monkeypatch.setattr(pw, "create_consultant_agent", agent_stub(
        "consultant", "From the pricing guide.", seen=seen))
    seed = graph_state(_kb_sources_log=[
        {"sources": [{"source_id": "s1", "title": "Pricing guide", "url": "https://ex.io/p"}], "ts": 1.0},
    ])

    events, _ = await drive(seed, "where did you get this?")

    payload = seen[0]
    # The posts domain leads with the board (so the agent can discuss the posts),
    # then the digest, then the conversation.
    assert payload.startswith("Posts on the board:\n")
    assert "## Sources cited earlier in this conversation" in payload
    assert payload.index("## Sources cited earlier") < payload.index("Recent conversation:")
    assert '"Pricing guide" — https://ex.io/p' in payload
    assert payload.index("Recent conversation:") < payload.index("User message:")
    assert reply(events) == "From the pricing guide."


