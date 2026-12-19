"""Graph pipeline, end to end: the CREATE branch, the event stream and billing.

Only the LLM seams are faked — see `tests/factories/graph_pipeline_harness.py`
for the harness and why the agent stubs are nested Workflows. The EDIT /
THREAD_EDIT / MANAGE / CONSULT branches live in
`tests/test_graph_pipeline_branches.py`.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline import dispatch, post_runs
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.progress import parse_progress_marker
from app.agents.shared.constants import (
    ARCHIVE_OFFER_KEY,
    ARCHIVE_POSTS_INTENT,
    RECREATE_INTENT,
    TURN_INTENT_KEY,
    TURN_OFFER_ID_KEY,
)
from app.services import adk_session

from tests.factories.link_fixtures import credits_cover_every_act  # noqa: F401  (fixture imports)
from tests.factories.graph_pipeline_harness import (  # noqa: F401  (fixture imports)
    agent_stub,
    all_text,
    drive,
    graph_env,
    graph_state,
    inmemory_adk,
    make_post,
    pending_posts,
    reply,
    run_turn,
    stub_writer,
)
from tests.support.fakes.graph import (
    DRAWN_LINE,
    fake_image_draw,
    FakeCtx,
    slot_run_node,
    stub_batch_guard_embeddings,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.asyncio

# Link extraction that yields under `context.MIN_LINK_CONTENT_CHARS` now routes
# FAIL — a "successful" extraction with nothing readable in it left the pipeline
# in FROM_LINK and the writer invented the article. Fixtures modelling a real
# page have to carry real length.
ARTICLE_BODY = (
    "ARTICLE BODY about pricing: usage-based plans move the risk onto the vendor, "
    "because the customer pays for what they consumed last month instead of "
    "committing a year ahead of knowing whether they will use it."
)


@pytest.fixture(autouse=True)
def _offline_batch_guard(monkeypatch):
    """`BatchGuard` must not make a paid embedding call inside these tests.

    It embeds every finished option to catch "the same post, said differently";
    unstubbed that is a real OpenRouter round trip per writer, and two unrelated
    canned strings can still clash above the cosine threshold and cost a re-roll.
    The fake is deterministic and leaves the check itself live.
    """
    stub_batch_guard_embeddings(monkeypatch)


async def _paywalled(url, state):
    return {"success": False, "error": "Paywalled"}


# --------------------------------------------------------------------------- #
# CREATE branch
# --------------------------------------------------------------------------- #
async def test_create_happy_path_stages_one_pending_post_per_requested_count(monkeypatch):
    """The count the planner asked for is the number of writer runs AND of staged posts.

    `per_slot` because the batch now de-duplicates itself: three writers all
    answering "written post" is a real clash and buys real re-rolls, so the
    one-run-per-post arithmetic this pins can only be read off a batch whose
    options genuinely differ.
    """
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "why tests matter", "count": 3, "count_explicit": True,
        "count_quote": "three posts", "count_is_options": False,
    }))
    calls = stub_writer(monkeypatch, per_slot=True)

    events, state = await drive(graph_state(), "write three posts about testing")

    assert len(calls) == 3
    assert len(pending_posts(state)) == 3
    assert state["_pending_post_count"] == 3
    assert reply(events) == "Wrote posts 1–3."
    assert not state.get("_noop")


@pytest.mark.parametrize("message,quote,is_options,expected", [
    ("write three posts about testing", "three posts", False, "Wrote posts 1–3."),
    ("напиши три пости про тестування", "три пости", False, "Wrote posts 1–3."),
    ("write 3 posts about testing", "3 posts", False, "Wrote posts 1–3."),
    ("write a few posts about testing", "a few posts", True, "Wrote 3 options to choose from: posts 1–3."),
])
async def test_a_named_count_is_a_set_and_no_number_is_options(
    monkeypatch, message, quote, is_options, expected,
):
    """A count named in words or digits is a set of posts; several with no number named
    are takes to choose from — the planner says which (``count_is_options``), never a
    digits-only read of its quote ("three posts" read as no number)."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "why tests matter", "count": 3, "count_explicit": True,
        "count_quote": quote, "count_is_options": is_options,
    }))
    stub_writer(monkeypatch, per_slot=True)

    events, state = await drive(graph_state(), message)

    assert len(pending_posts(state)) == 3
    assert reply(events) == expected


@pytest.mark.parametrize("message,expected_note", [
    ("Write one Threads post about customer interviews and generate an image.", DRAWN_LINE),
])
async def test_the_image_drawn_is_the_saved_created_reply(monkeypatch, inmemory_adk, message, expected_note):  # noqa: F811
    """The post is written, then its image is drawn in the same turn
    (create_draw) and its line is the reply's, saved as such."""
    drawn = fake_image_draw(monkeypatch)
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "customer interview questions", "count": 1,
        "count_explicit": True, "count_quote": "one Threads post", "media_request": "generate",
    }))
    stub_writer(monkeypatch, WriterOutput(text="Ask open questions in customer interviews."))
    state = graph_state()
    uid = uuid.uuid4()
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"], state=state,
    )
    result = await run_turn(uid, state["_session_id"], message)

    expected = "Wrote post 1.\n\n" + expected_note
    assert result["response"] == expected
    assert [event["content"] for event in result["events"] if "content" in event] == [expected]
    saved = await inmemory_adk.get_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"],
    )
    assert reply(saved.events) == expected
    assert len(drawn) == 1 and drawn[0]["target"]["kind"] == "post"


async def test_create_from_link_feeds_extracted_content_to_planner_and_writer(monkeypatch):
    """The extracted text must reach BOTH the planner payload and the writer brief —
    losing either silently produces a post about a link nobody read."""
    seen: list = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "FROM_LINK", "brief": "summarise the article",
    }, seen=seen))
    calls = stub_writer(monkeypatch)

    async def _extract(url, state):
        state["_parsed_content"] = ARTICLE_BODY
        state["_parsed_url"] = url
        return {"success": True, "source_type": "article", "cleaned_length": 900}

    monkeypatch.setattr(link_context, "extract_link_content_impl", _extract)

    events, state = await drive(graph_state(), "make a post from https://ex.io/a")

    # Extracted on THIS turn, so the planner is told the source is live rather
    # than carried over from an earlier one.
    assert state["_parsed_fresh"] is True
    assert "Extracted source content IS available" in seen[0]
    assert ARTICLE_BODY in calls[0]["brief"]
    assert state["external_apis"] == ["web_page"]
    # No count named: one post.
    assert reply(events) == "Wrote post 1."


async def test_create_link_failure_relays_the_error_and_never_reaches_the_planner(monkeypatch):
    """A dead link must stop the branch: no plan, no web-search fallback, no charge."""
    planner_seen: list = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "x"}, seen=planner_seen))
    calls = stub_writer(monkeypatch)
    searched: list = []
    monkeypatch.setattr(dispatch, "web_search_impl", lambda *a, **kw: searched.append(a))
    monkeypatch.setattr(link_context, "extract_link_content_impl", _paywalled)

    events, state = await drive(graph_state(), "write from https://ex.io/paywalled")

    assert reply(events) == "Paywalled"
    assert state["_noop"] is True
    assert pending_posts(state) == []
    assert planner_seen == [] and calls == [] and searched == []


async def test_the_recreate_button_on_a_selection_archives_it_and_writes_one_replacement(monkeypatch):
    """The Recreate button (intent "recreate") replaces the selected post even when
    the planner leaves archive_first="none" — code reads the click, not the word.

    The reply SAYS the replacement happened. Archiving a post the user may
    have hand-edited and answering "Created!" was the second-worst pattern in the
    production corpus: the post was gone, nothing said so, and the undo was
    undiscoverable. The turn-notes channel names the count and offers "restore".
    """
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "another take", "archive_first": "none",
    }))
    stub_writer(monkeypatch)
    seed = graph_state(
        posts=[make_post("p1", "first"), make_post("p2", "second")], selected_post_id="p1",
        **{TURN_INTENT_KEY: RECREATE_INTENT},
    )

    events, state = await drive(seed, "Recreate")

    assert [p["id"] for p in state["archived_posts"]] == ["p1"]
    assert len(pending_posts(state)) == 1
    assert state["selected_post_id"] is None
    assert state["_selection_replace_pending"] is True
    assert reply(events) == (
        'Wrote post 1.\n\nReplaced 1 earlier post — say "restore" to bring it back.'
    )


async def test_the_recreate_button_with_no_selection_replaces_the_board(monkeypatch):
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "again", "count": 2, "count_explicit": True,
        "count_quote": "Recreate",
    }))
    stub_writer(monkeypatch)
    seed = graph_state(posts=[make_post("p1"), make_post("p2")], **{TURN_INTENT_KEY: RECREATE_INTENT})

    events, state = await drive(seed, "Recreate")

    assert sorted(p["id"] for p in state["archived_posts"]) == ["p1", "p2"]
    assert len(pending_posts(state)) == 2
    assert 'Replaced 2 earlier posts' in reply(events)


@pytest.mark.parametrize("archive_first, archived", [("selected", ["p1"]), ("all", [])])
async def test_replace_it_on_a_selected_post_replaces_only_that_post(monkeypatch, archive_first, archived):
    """On a selected post "replace it" replaces that post (archive_first="selected"
    is bounded to it); a planner that proposes "all" for it archives nothing."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "another take", "count": 1, "count_explicit": True,
        "count_quote": "replace it",
        "archive_first": archive_first,
    }))
    stub_writer(monkeypatch)
    seed = graph_state(
        posts=[make_post("p1", "first"), make_post("p2", "second")], selected_post_id="p1",
    )

    events, state = await drive(seed, "replace it")

    assert [p["id"] for p in state.get("archived_posts") or []] == archived
    assert len(pending_posts(state)) == 1
    assert "p2" in [p["id"] for p in state["posts"]]


@pytest.mark.parametrize("asks, offered", [(False, None), (True, ["p1", "p2"])])
async def test_a_typed_wipe_adds_alongside_and_offers_the_button_only_when_asked(
    monkeypatch, asks, offered
):
    """A typed "replace them with … about tea" never archives —
    the planner's archive_first="all" is a proposal (pages, pastes and the user's
    own text cannot authorize a wipe). The new posts are added alongside, and the
    reply offers the one-click archive of the earlier ones only when the router read
    a replace-all request ("write a post about morning walks" got an unasked
    offer)."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub(
        "intent_router", {"intent": "CREATE", "asks_to_replace_all": asks},
    ))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "tea", "count": 1, "count_explicit": True,
        "count_quote": "one about tea",
        "archive_first": "all",
    }))
    stub_writer(monkeypatch)
    seed = graph_state(posts=[make_post("p1", "coffee one"), make_post("p2", "coffee two")])

    events, state = await drive(seed, "replace them with one about tea")

    assert not state.get("archived_posts")
    assert len(pending_posts(state)) == 1
    text = reply(events)
    if offered is None:
        assert text == "Wrote post 3."
        assert not state.get(ARCHIVE_OFFER_KEY)
    else:
        offer = state[ARCHIVE_OFFER_KEY]
        assert offer["kind"] == "create" and [p["session_post_id"] for p in offer["posts"]] == offered
        assert text.startswith("Wrote post 3.\n\nKept your 2 earlier posts and added the new one alongside.\n\n"
                               "These 2 posts will go to your Archive:\n- coffee one\n- coffee two\n\n")


async def test_the_archive_offer_click_archives_the_earlier_posts_without_a_model(monkeypatch):
    calls = stub_writer(monkeypatch)
    offer = {"offer_id": "o1", "kind": "create", "posts": [
        {"session_post_id": pid, "post_id": None, "preview": pid, "connection_ids": [], "status": "draft", "at": None}
        for pid in ("p1", "p2")]}
    seed = graph_state(
        posts=[make_post("p1"), make_post("p2"), make_post("n1")],
        **{TURN_INTENT_KEY: ARCHIVE_POSTS_INTENT, TURN_OFFER_ID_KEY: "o1", ARCHIVE_OFFER_KEY: offer},
    )

    events, state = await drive(seed, "Archive 2 posts")

    assert sorted(p["id"] for p in state["archived_posts"]) == ["p1", "p2"]
    assert [p["id"] for p in state["posts"]] == ["n1"]
    assert calls == []
    assert reply(events) == "Moved 2 posts to your Archive."


async def test_create_pure_remove_archives_without_running_a_writer(monkeypatch):
    """count=0 explicit is the misrouted-"remove it" backstop: never generate a replacement,
    never bill; the archive is an offer."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "remove", "count": 0,
        "count_explicit": True, "archive_first": "selected",
    }))
    calls = stub_writer(monkeypatch)
    seed = graph_state(posts=[make_post("p1")], selected_post_id="p1")

    events, state = await drive(seed, "remove it")

    assert [p["id"] for p in state["posts"]] == ["p1"] and not state.get("archived_posts")
    assert [p["session_post_id"] for p in state[ARCHIVE_OFFER_KEY]["posts"]] == ["p1"]
    assert calls == []
    assert reply(events).startswith("This post will go to your Archive:")
    assert state["_noop"] is True


async def test_create_all_writers_failing_reports_a_sanitized_reason_and_does_not_bill(monkeypatch):
    """Provider error text (keys, URLs, model ids) must never reach the chat stream."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "b", "count": 2, "count_explicit": True,
        "count_quote": "two posts",
    }))
    calls = stub_writer(monkeypatch, RuntimeError("openrouter.ai 401 key sk-or-LEAKME"))

    events, state = await drive(graph_state(), "write two posts")

    assert len(calls) == 2 * post_runs.MAX_ATTEMPTS
    assert reply(events) == "Failed: the AI model failed to respond."
    assert state["_noop"] is True
    assert pending_posts(state) == []
    assert "LEAKME" not in all_text(events)


async def test_create_thread_on_x_persists_one_multi_part_post(monkeypatch):
    """A thread is ONE writer run producing one post with N parts — not N posts."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "thread on shipping", "is_thread": True, "thread_parts": 3,
    }))
    calls = stub_writer(monkeypatch, WriterOutput(text="A", parts=["A", "B", "C"]))

    events, state = await drive(
        graph_state(social_connection_platform="x"), "write a 3-part thread"
    )

    assert len(calls) == 1
    created = pending_posts(state)
    assert len(created) == 1
    assert created[0]["parts"] == ["A", "B", "C"]
    assert created[0]["is_thread"] is True
    assert reply(events) == "Wrote post 1 (a thread)."


async def test_create_thread_refused_on_a_non_thread_platform_overrides_the_brief(monkeypatch):
    """LinkedIn can't thread: the brief must actively override the "Thread" post type,
    or every writer attempt returns parts and gets rejected."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "b", "is_thread": True, "count": 1, "count_explicit": True,
    }))
    calls = stub_writer(monkeypatch)

    events, state = await drive(
        graph_state(social_connection_platform="linkedin"), "make it a thread"
    )

    assert "## IMPORTANT: single post only" in calls[0]["brief"]
    assert pending_posts(state)[0]["parts"] is None
    assert reply(events).endswith(
        "LinkedIn takes no threads, so each post stands alone."
    )


async def test_parallel_writer_runs_are_isolation_scoped_per_attempt(monkeypatch):
    """`run_id == override_isolation_scope` is the ONLY thing stopping parallel writers
    from seeing each other's briefs. Drift here is silent and timing-dependent.

    One writer run per option, so every writer answers with its own post: an
    option that reprints a sibling is re-rolled by `dispatch.BatchGuard`, and the
    extra `postN-try2` runs would make the one-scope-per-option list unreadable.
    The planner's angles still land on the option they were written for — code
    pairs each with a structural shape rather than cycling them.
    """
    state = graph_state()
    state["_turn_message"] = "write three posts"
    ctx = FakeCtx(state, run_node=slot_run_node())

    async for _ in dispatch.create_dispatch_node(ctx, {
        "sub_mode": "CREATE", "brief": "b", "count": 3, "count_explicit": True,
        "count_quote": "three posts", "angles": ["contrarian", "personal story", "stat-led"],
    }):
        pass

    calls = sorted(ctx.run_calls, key=lambda c: c["run_id"])
    assert [c["run_id"] for c in calls] == ["post0-try1", "post1-try1", "post2-try1"]
    assert all(c["scope"] == c["run_id"] for c in calls)
    assert "## This post's idea\ncontrarian\n" in calls[0]["node_input"]
    assert "personal story" not in calls[0]["node_input"]
    assert "## This post's idea\nstat-led\n" in calls[2]["node_input"]


# --------------------------------------------------------------------------- #
# run_agent: event stream, billability, cross-turn state
# --------------------------------------------------------------------------- #
async def test_run_agent_keeps_planner_payloads_out_of_chat_content(monkeypatch, inmemory_adk):
    """Router/planner JSON is authored by the agent name and must render as a progress
    chip. If `is_internal_graph_author` is dropped, the user sees raw plan JSON."""
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "SECRET-PLANNER-BRIEF", "count": 1, "count_explicit": True,
    }))
    stub_writer(monkeypatch)
    state = graph_state()
    uid = uuid.uuid4()
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"], state=state,
    )

    result = await run_turn(uid, state["_session_id"], "write a post")

    contents = [e["content"] for e in result["events"] if "content" in e]
    chips = [c for e in result["events"] for c in e.get("tool_calls", [])]
    assert result["response"] == "Wrote post 1."
    assert contents == ["Wrote post 1."]
    assert not any("SECRET-PLANNER-BRIEF" in c for c in contents)
    assert {"intent_router", "post_planner"} <= set(chips)
    assert not any(parse_progress_marker(c) for c in contents)


@pytest.mark.parametrize(
    "case, expected_billable",
    [("created", True), ("link_failed", False), ("archived", False), ("restored", False),
     ("deleted_forever", False), ("writers_failed", False)],
)
async def test_run_agent_billability_matches_whether_work_happened(
    monkeypatch, inmemory_adk, case, expected_billable
):
    """`_noop` is the invoice. A missing mark_noop charges for a failed turn; a spurious
    one hands out free generations. A manage turn writes no post: never billed."""
    manage_ops = {
        "archived": {"action": "archive", "post_id": "p1"},
        "restored": {"action": "restore_last"},
        "deleted_forever": {"action": "remove_archived", "position": 1, "list": "archived"},
    }
    intent = "MANAGE" if case in manage_ops else "CREATE"
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": intent}))
    monkeypatch.setattr(pw, "create_manage_planner", agent_stub("manage_planner", {
        "operations": [manage_ops.get(case, manage_ops["archived"])],
    }))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "b", "count": 1, "count_explicit": True,
    }))
    stub_writer(
        monkeypatch,
        RuntimeError("down") if case == "writers_failed" else WriterOutput(text="ok"),
    )
    monkeypatch.setattr(link_context, "extract_link_content_impl", _paywalled)

    state = graph_state(
        posts=[make_post("p1")],
        archived_posts=[make_post("a1", archived_at="2026-07-01T00:00:00+00:00")],
    )
    uid = uuid.uuid4()
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=state["_session_id"], state=state,
    )
    text = "use https://ex.io/x" if case == "link_failed" else "do it"

    result = await run_turn(uid, state["_session_id"], text)

    assert result["billable"] is expected_billable
    assert result["external_apis"] == []


async def test_second_turn_reads_its_own_message_and_flushes_the_previous_turn_sources(
    monkeypatch, inmemory_adk
):
    """Turn 2 must not inherit turn 1: its own message is stashed, the tail carries the
    PRIOR exchange only (excluding this invocation, or every branch payload duplicates
    the user message), each answer keeps its own "Sources" pill, and the per-turn
    enrichment markers reset.

    The two turns also pin the surcharge metadata in BOTH directions: turn 1 records
    web_search use in state and `run_agent` must surface it (a hardcoded `[]` /
    `False` would satisfy an all-empty assertion), turn 2 must come back clean.

    Whether `_turn_message` came from node_input or from an event scan is NOT
    distinguishable here — the stubs are FunctionNodes, so ADK never appends the crafted
    single_turn input that makes the scan go stale. That half is pinned by the
    node_input-vs-event-scan unit case in `test_graph_routing.py`.
    """
    intents = ["CONSULT", "CREATE"]

    def _route(ctx, node_input):
        return {"intent": intents.pop(0) if intents else "CREATE"}

    def _consult(ctx, node_input):
        ctx.state["_kb_sources"] = [{"source_id": "s1", "title": "Guide", "url": "https://ex.io/g"}]
        ctx.state["_kb_sources_ts"] = 1.5
        ctx.state["external_apis"] = ["web_search", "web_search"]
        return "Here are three ideas."

    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", _route))
    monkeypatch.setattr(pw, "create_consultant_agent", agent_stub("consultant", _consult))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "CREATE", "brief": "b", "count": 1, "count_explicit": True,
    }))
    stub_writer(monkeypatch)

    state = graph_state()
    uid, sid = uuid.uuid4(), state["_session_id"]
    await inmemory_adk.create_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=sid, state=state,
    )

    turn1 = await run_turn(uid, sid, "what should I post about?")
    turn2 = await run_turn(uid, sid, "ok write the first one")

    # Deduped, non-empty, and flagged — the surcharge metadata really comes from the
    # state this run wrote, and turn 2 starts from zero again.
    assert (turn1["external_apis"], turn1["enriched"]) == (["web_search"], True)
    assert (turn2["external_apis"], turn2["enriched"]) == ([], False)

    final = await inmemory_adk.get_session(
        app_name=adk_session.APP_NAME, user_id=str(uid), session_id=sid
    )
    st = final.state
    assert st["_turn_message"] == "ok write the first one"
    assert "what should I post about?" in st["_turn_tail"]
    assert "ok write the first one" not in st["_turn_tail"]
    assert st["_kb_sources_log"] == [
        {"sources": [{"source_id": "s1", "title": "Guide", "url": "https://ex.io/g"}], "ts": 1.5}
    ]
    assert st["_kb_sources"] == [] and st["_kb_sources_ts"] is None
    assert st["external_apis"] == []
