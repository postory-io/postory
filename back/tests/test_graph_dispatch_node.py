"""Graph engine: `create_dispatch_node` — the CREATE branch's orchestration.

This node runs, in a fixed order: parse plan -> pure-remove shortcut -> resolve
model -> ARCHIVE -> web search -> history -> voice -> fan out briefs -> summarize.
The ORDER is the contract. Every guard that sits after the archive step can
destroy the user's posts and then bail out with an error, which is exactly the
shape of bug B2 pinned below.

The other thing only a test can see is the fan-out arithmetic: `total = count x
len(languages)` decides how many paid writer runs one billed generation buys.

Split from `test_graph_dispatch.py` on the 500-line rule; the per-post retry loop
lives in `test_graph_dispatch_writer_loop.py`.
"""

import json

import pytest

from app import edition
from app.agents import model_config
from app.agents.graph.pipeline import dispatch, history, post_runs
from app.agents.graph.pipeline.dispatch import create_dispatch_node
from app.agents.graph.pipeline.planner import coerce_post_plan
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.graph.progress import parse_progress_marker
from tests.support.fakes.graph import (
    WRITER_SLOT_POSTS,
    FakeCtx,
    slot_run_node,
    stub_batch_guard_embeddings,
    writer_slot,
)

WRITER_SLUG = "sonnet"
POST_TYPE = {"name": "Post", "slug": "post"}
OK_REPLY = '{"text": "a generated post", "parts": null}'

@pytest.fixture(autouse=True)
def _offline_batch_guard(monkeypatch):
    """No paid embedding call inside a unit test.

    `BatchGuard` embeds every candidate through OpenRouter to catch "the same
    post, said differently". Unstubbed that is a real network round trip per
    option, and two unrelated fixture strings can still land above the cosine
    threshold and trigger a re-roll. The fake is deterministic and keeps the
    check live — see `tests/support/fakes/graph.fake_embed_post`.
    """
    stub_batch_guard_embeddings(monkeypatch)


@pytest.fixture(autouse=True)
def _pinned_model_config(db, monkeypatch):
    """Pin WRITER_SLUG's provider so the writer Agent builds without the DB.

    See test_graph_dispatch_writer_loop.py for the full rationale; the real
    registry is loaded once and asserted to still contain WRITER_SLUG so the pin
    can't outlive the slug it pins.
    """
    model_config.reset_model_configs()
    model_config._load_configs_from_db()
    assert WRITER_SLUG in model_config._model_configs, (
        f"WRITER_SLUG {WRITER_SLUG!r} is not a live ai_models slug "
        f"(registry has {sorted(model_config._model_configs)})."
    )
    model_config.reset_model_configs()
    monkeypatch.setattr(
        model_config,
        "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _state(**extra):
    """Session state with the model pinned in-session, so _resolve_writer_slug
    answers from config and never queries ai_models."""
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [],
        "post_type": POST_TYPE,
        "models": {"slug": WRITER_SLUG},
        # The planner's count is kept only when its count_quote is this turn's
        # words; _run quotes this message for plans that name a count.
        "_turn_message": "write the requested posts",
    }
    state.update(extra)
    return state


def _posts(n):
    return [{"id": f"p{i}", "post": f"post {i}", "model": WRITER_SLUG} for i in range(1, n + 1)]


async def _run(ctx, plan):
    if isinstance(plan, dict) and plan.get("count_explicit") and "count_quote" not in plan:
        plan = {**plan, "count_quote": ctx.state.get("_turn_message") or ""}
    return [ev async for ev in create_dispatch_node(ctx, plan)]


def _summary(events):
    """The node's payload event.

    NOT `events[0]`: every pre-step (web search, history fetch) yields a progress
    chip first, and a chip carries `output=None`. Indexing position 0 turns an
    assertion about the payload into a TypeError that passes for a bail-out test
    and hides the assertion that actually matters.
    """
    return next(ev.output for ev in reversed(events) if getattr(ev, "output", None))


def _chips(events):
    names = []
    for ev in events:
        content = getattr(ev, "content", None)
        if content is not None and getattr(content, "parts", None):
            name = parse_progress_marker(content.parts[0].text or "")
            if name:
                names.append(name)
    return names


def _briefs(ctx):
    return [c["node_input"] for c in ctx.run_calls]


def _no_writer(*_a, **_kw):
    raise AssertionError("no writer run was expected on this path")


async def _fake_search(_query, result):
    return result


class TestGuardsBeforeAnyGeneration:
    @pytest.mark.parametrize("raw", [None, "null", "None", "n/a"])
    async def test_nullish_planner_optional_fields_do_not_block_writer(self, raw):
        ctx = FakeCtx(_state(), responses=[OK_REPLY])
        events = await _run(ctx, {"brief": "coffee", "count": 1, "count_explicit": True,
                                  "facts_question": raw, "media_request": raw})
        assert _summary(events)["created"] == 1
        assert not _summary(events).get("facts_question")

    async def test_missing_event_facts_writes_the_draft_then_asks(self):
        """A solid draft first, the question after it — the
        planner's facts_question no longer stops the writers."""
        state = _state()
        ctx = FakeCtx(state, responses=[OK_REPLY])

        events = await _run(ctx, {
            "brief": "write about yesterday's match", "count": 1, "count_explicit": True,
            "facts_question": "Який був рахунок і хто грав?",
        })

        assert _summary(events)["created"] == 1
        assert _summary(events)["facts_question"] == "Який був рахунок і хто грав?"

    @pytest.mark.parametrize("source", ["handoff", "research", "cached_research", "fresh_link", "history", "FROM_LINK", "FROM_TEXT"])
    async def test_source_of_facts_overrides_stale_facts_question(self, monkeypatch, source):
        state = _state()
        if source == "handoff":
            state[HANDOFF_BRIEF_KEY] = "The match finished 2:1."
        if source == "research":
            state["_web_search_result"] = "The match finished 2:1."
        if source == "cached_research":
            state["_web_search_result"] = "The match finished 2:1."
        if source == "fresh_link":
            state.update(_parsed_fresh=True, _parsed_content="The match finished 2:1.")
        async def _history(*_args, **_kwargs):
            return {"success": True, "posts": [{"post_text": "The match finished 2:1."}]}
        monkeypatch.setattr(history, "get_my_posts_impl", _history)
        plan = {
            "brief": "write about the match", "count": 1, "count_explicit": True,
            "facts_question": "Who played?", "sub_mode": source if source in {"FROM_LINK", "FROM_TEXT", "FORMAT"} else "CREATE",
        }
        if source == "research":
            plan["web_search_query"] = "match result"
            state[HANDOFF_BRIEF_KEY] = "Use researched facts."
        elif source == "history":
            plan["history_request"] = {"mode": "recent"}
        elif source in {"FROM_TEXT", "FORMAT"}:
            plan["source_text"] = "The match finished 2:1."
        ctx = FakeCtx(state, responses=[OK_REPLY])

        events = await _run(ctx, plan)

        assert _summary(events)["created"] == 1
        assert not _summary(events).get("facts_question")

    @pytest.mark.parametrize("note, named, asks", [
        ({"summary": "A dashboard", "text": "Agents: 4 running"}, [1], False),
        ({"summary": "A dashboard", "details": "Four agent sessions listed"}, [], False),  # this turn's photo
        ({"summary": "A dashboard", "text": "", "details": ""}, [1], True),  # nothing read past the summary
        ({"summary": "A dashboard", "text": "Agents: 4", "failed": True}, [1], True),  # its read failed
    ])
    async def test_a_read_photo_the_post_is_about_is_its_source_not_a_question(self, note, named, asks):
        """A caption for a sent screenshot was stopped by the planner's
        question (it sees summaries only) though the writer gets the photo's full text."""
        from app.agents.graph.pipeline.photo_notes import NOTES_KEY
        from app.services.chat_attachments.registry import REGISTRY_KEY, TURN_META_KEY

        state = _state(**{REGISTRY_KEY: [{"n": 1, "id": "ph1"}], NOTES_KEY: {"ph1": note},
                          TURN_META_KEY: {"photos": ["ph1"]}})
        ctx = FakeCtx(state, responses=[OK_REPLY])

        events = await _run(ctx, {"brief": "a caption for this photo", "count": 1, "count_explicit": True,
                                  "facts_question": "How many agents do you run?", "photos": named})

        assert (_summary(events).get("facts_question") == "How many agents do you run?") is asks
        assert _summary(events)["created"] == 1  # the draft is written either way

    def test_old_plan_without_facts_question_parses_as_no_question(self):
        assert coerce_post_plan({"brief": "Why I love football"}).facts_question == ""

    async def test_unparseable_plan_relays_an_error_without_running_a_writer(self):
        """The planner's structured output can come back as prose. Fanning out
        writers on a plan we could not read bills the user for garbage."""
        ctx = FakeCtx(_state(), run_node=_no_writer)
        events = await _run(ctx, "garbage")
        assert len(events) == 1
        assert events[0].output["error"].startswith("Something went wrong while planning this request")
        assert ctx.run_calls == []

    async def test_missing_model_bails_out_before_archiving(self, monkeypatch):
        """The no-model guard is correctly placed BEFORE the archive step. If it
        ever moves after it, an account with no enabled model loses every post
        and gets nothing back. This is the ordering B2 breaks elsewhere."""
        state = _state(posts=_posts(2))
        del state["models"]
        # Empty registry, not a stubbed _resolve_writer_slug: the real resolver
        # runs, so this also pins that an empty ai_models table yields None here
        # rather than an IndexError inside a Celery worker.
        monkeypatch.setattr(dispatch, "get_active_model_slugs", lambda: [])
        ctx = FakeCtx(state, run_node=_no_writer)
        events = await _run(ctx, {"brief": "x", "archive_first": "all"})
        assert "No AI model is available" in events[0].output["error"]
        assert [p["id"] for p in state["posts"]] == ["p1", "p2"]
        assert state.get("archived_posts", []) == []

    async def test_history_needs_account_must_not_archive_first(self, monkeypatch):
        async def _needs_account(*_a, **_kw):
            return {
                "success": False,
                "needs_account": "no_account",
                "user_message": "Connect a social account first.",
            }

        monkeypatch.setattr(history, "get_my_posts_impl", _needs_account)
        state = _state(posts=_posts(1), selected_post_id="p1")
        ctx = FakeCtx(state, run_node=_no_writer)
        events = await _run(ctx, {
            "brief": "write like my last posts",
            "archive_first": "selected",
            "history_request": {"mode": "recent"},
        })
        # The get_my_posts chip is yielded before the fetch, so the error is the
        # LAST output-bearing event, never events[0].
        assert _chips(events) == ["get_my_posts"]
        assert "Connect a social account" in _summary(events)["error"]
        # The only assertion this xfail is really about: the guard fired, so the
        # post must still be there. Today the archive at dispatch.py:409 already
        # moved it, and nothing replaces it.
        assert [p["id"] for p in state["posts"]] == ["p1"]
        assert state.get("archived_posts", []) == []

    async def test_successful_create_history_fetch_records_only_same_account_check_fact(self, monkeypatch):
        async def _history(*_args, **_kwargs):
            return {
                "success": True, "count": 1, "mode": "recent",
                "posts": [{"post_text": "private imported example"}],
            }

        monkeypatch.setattr(history, "get_my_posts_impl", _history)
        state = _state(
            social_connection_id="connection-1",
            social_connection_platform="threads",
            social_connection_username="synthetic_user",
        )
        ctx = FakeCtx(state, responses=[OK_REPLY])
        events = await _run(ctx, {
            "brief": "write from my history", "count": 1, "count_explicit": True,
            "history_request": {"mode": "recent", "limit": 5},
        })

        assert _summary(events)["created"] == 1
        fact = state["_last_posts_check"]
        assert (fact["connection_id"], fact["mode"], fact["limit"], fact["count"]) == (
            "connection-1", "recent", 5, 1,
        )
        assert "private imported example" not in str(fact)


class TestWebSearchEnrichment:
    async def test_exhausted_enrichment_budget_skips_the_paid_search(self, monkeypatch):
        """_enrichment_allowed is the fair-use cap. A search that runs anyway is
        an uncapped third-party spend, and the chip would promise research the
        brief does not contain."""
        monkeypatch.setattr(dispatch, "web_search_impl", _no_writer)
        state = _state(_enrichment_allowed=False)
        ctx = FakeCtx(state, responses=[OK_REPLY])
        events = await _run(ctx, {
            "brief": "x", "count": 1, "count_explicit": True,
            "web_search_query": "saas pricing 2026",
        })
        assert _summary(events)["created"] == 1
        assert _chips(events) == []
        assert state.get("external_apis", []) == []
        assert "## Web research results" not in _briefs(ctx)[0]

    async def test_successful_search_reaches_state_the_brief_and_the_badge(self, monkeypatch):
        """Four separate consumers: session state (re-used on later turns), the
        Sources pill (`_kb_sources`, written by the real `record_web_sources`),
        the writer brief, and the `external_apis` badge the FE shows. A partial
        write looks fine in one place and broken in another.

        Only Exa is stubbed. `record_web_sources` is pure state manipulation, so
        it runs for real — asserting "the spy saw the items" would pass even if
        the sources never reached the pill the user clicks.
        """
        monkeypatch.setattr(
            dispatch, "web_search_impl",
            lambda q: _fake_search(q, {
                "success": True,
                "content": "market findings",
                "sources": ["https://a.io", "https://b.io"],
                "source_items": [{"url": "https://a.io", "title": "A"}],
            }),
        )
        state = _state()
        ctx = FakeCtx(state, responses=[OK_REPLY])
        events = await _run(ctx, {
            "brief": "x", "count": 1, "count_explicit": True,
            "web_search_query": "saas pricing 2026",
        })
        assert _chips(events) == ["web_search"]
        assert _summary(events)["notes"] == []  # nothing was decided for the user this turn
        assert state["_web_search_result"] == "market findings"
        assert state["_web_search_sources"] == ["https://a.io", "https://b.io"]
        assert state["external_apis"] == ["web_search"]
        assert state["_kb_sources"] == [
            {"source_id": "https://a.io", "title": "A",
             "url": "https://a.io", "tags": ["web"]}
        ]
        assert state["_kb_sources_ts"] is not None
        brief = _briefs(ctx)[0]
        assert "## Web research results" in brief
        assert "market findings" in brief
        assert "Sources:\n[1] https://a.io\n[2] https://b.io" in brief

    async def test_failed_search_degrades_to_a_plain_post(self, monkeypatch):
        """Exa being down must cost the user a worse post, not the whole turn."""
        monkeypatch.setattr(
            dispatch, "web_search_impl",
            lambda q: _fake_search(q, {"success": False, "error": "exa down"}),
        )
        state = _state()
        ctx = FakeCtx(state, responses=[OK_REPLY])
        events = await _run(ctx, {
            "brief": "x", "count": 1, "count_explicit": True,
            "web_search_query": "anything",
        })
        assert _summary(events)["created"] == 1
        assert state.get("external_apis", []) == []  # no surcharge for a failed search
        assert "_web_search_result" not in state and "_kb_sources" not in state
        assert "## Web research results" not in _briefs(ctx)[0]

    async def test_chip_order_matches_the_execution_order(self, monkeypatch):
        """Chips are the only progress the user sees during a 2-minute turn;
        emitting them out of order (or after the work) makes the UI lie."""
        monkeypatch.setattr(
            dispatch, "web_search_impl",
            lambda q: _fake_search(q, {"success": True, "content": "c",
                                       "sources": [], "source_items": []}),
        )

        async def _history(*_a, **_kw):
            return {"success": True, "posts": [{"post_text": "an older post"}]}

        monkeypatch.setattr(history, "get_my_posts_impl", _history)
        ctx = FakeCtx(_state(), responses=[OK_REPLY])
        events = await _run(ctx, {
            "brief": "x", "count": 1, "count_explicit": True,
            "web_search_query": "q",
            "history_request": {"mode": "recent"},
        })
        assert _chips(events) == ["web_search", "get_my_posts"]
        assert events[-1].output["created"] == 1


class TestFanOut:
    async def test_count_multiplies_by_language_in_config_order(self):
        """total = count x len(languages) is unbounded by language count: 2 posts
        x 3 languages is SIX paid writer runs inside ONE billed generation. Pin
        the arithmetic and the per-language assignment order."""
        state = _state(language=[{"name": "English"}, {"name": "Spanish"}, {"name": "French"}])
        ctx = FakeCtx(state, run_node=slot_run_node())
        events = await _run(ctx, {"brief": "x", "count": 2, "count_explicit": True})
        assert _summary(events)["created"] == 6
        langs = [
            next(w for w in ("English", "Spanish", "French")
                 if f"Write in {w}." in b)
            for b in _briefs(ctx)
        ]
        assert langs == ["English", "English", "Spanish", "Spanish", "French", "French"]

    async def test_partial_failure_is_summarized_without_losing_the_successes(self):
        """finalize bills the turn on `created > 0`. Collapsing a partial run to
        a plain failure would hand back free generations for real work done.

        The two survivors answer with DIFFERENT text on purpose: `BatchGuard`
        re-rolls an option that reprints a sibling, so identical canned replies
        would spend extra writer runs here for a reason unrelated to the partial
        failure this pins. Exactly one writer call per success, and the full five
        attempts for the one that never returns valid JSON.
        """
        state = _state()
        ctx = FakeCtx(state, run_node=slot_run_node({2: "{ broken"}))
        events = await _run(ctx, {"brief": "x", "count": 3, "count_explicit": True})
        summary = _summary(events)
        assert summary["created"] == 2
        assert summary["failed"] == 1
        assert summary["failures"] == ["the AI model kept returning invalid output."]
        assert summary["note"] == ""
        assert len(ctx.run_calls) == 2 + post_runs.MAX_ATTEMPTS
        assert len([k for k in state if k.startswith("_pending_post:")]) == 2


class TestBatchDeduplication:
    """A batch de-duplicates itself before anything is persisted.

    Parallel writers cannot see each other, so the only place "all three options
    are the same post" can be caught is at persist time. `BatchGuard` compares
    each finished candidate against the siblings already accepted and sends a
    clash back for ONE re-roll with the sibling quoted as a negative example.
    Without this the fixtures above would pass just as happily with the guard
    deleted.
    """

    async def test_an_option_that_reprints_a_sibling_is_re_rolled_once(self):
        reprint = json.dumps({"text": WRITER_SLOT_POSTS[0], "parts": None})
        diverged = slot_run_node()

        def _run_node(node=None, brief=None, *, run_id="post0-try1", **kw):
            # Every writer lands on the SAME post first; the re-roll diverges.
            if run_id.endswith("-try1"):
                return reprint
            return diverged(node, brief, run_id=f"post{writer_slot(run_id) + 1}-try1", **kw)

        state = _state()
        ctx = FakeCtx(state, run_node=_run_node)
        events = await _run(ctx, {"brief": "x", "count": 3, "count_explicit": True})

        summary = _summary(events)
        assert summary["created"] == 3 and summary["failed"] == 0
        # One accepted straight away, two re-rolled exactly once each.
        assert len(ctx.run_calls) == 5
        rerolls = [b for b in _briefs(ctx) if "## PREVIOUS ATTEMPT REJECTED" in b]
        assert len(rerolls) == 2
        assert all(
            "Another post of this batch already says this" in b
            and WRITER_SLOT_POSTS[0] in b
            for b in rerolls
        )
        assert len([k for k in state if k.startswith("_pending_post:")]) == 3


# --------------------------------------------------------------------------- #
# Which route a create turn's writer runs on, by who chose its model: no session model
# (the first active row), the composer's untouched default (a session model without
# `picked`, every session before the flag), or a picker choice. With no key route and
# no system rule, Claude runs as Claude through OpenRouter whoever chose it; the cloud's
# twin to Luna is test_graph_dispatch_node_cloud.
# --------------------------------------------------------------------------- #
WRITER_MODEL_CHOICES = [
    None,
    {"slug": WRITER_SLUG},
    {"slug": WRITER_SLUG, "picked": False},
    {"slug": WRITER_SLUG, "picked": True},
]


async def writer_routes(monkeypatch, models) -> set[tuple]:
    """The routes of each writer a one-post create turn runs, the session's model as ``models``."""
    monkeypatch.setattr(dispatch, "get_active_model_slugs", lambda: [WRITER_SLUG])
    state = _state()
    if models is None:
        del state["models"]
    else:
        state["models"] = models
    ctx = FakeCtx(state, responses=[OK_REPLY])

    await _run(ctx, {"brief": "one post about tea", "count": 1, "count_explicit": True})

    writers = [c["node"] for c in ctx.run_calls if getattr(c["node"], "name", "").startswith("writer_")]
    assert writers, ctx.run_calls
    return {tuple(r.model for r in w.model.routes()) for w in writers}


@pytest.mark.skipif(edition.CLOUD, reason="the cloud's key route: test_graph_dispatch_node_cloud")
@pytest.mark.parametrize("models", WRITER_MODEL_CHOICES)
async def test_a_writer_runs_claude_through_openrouter_whoever_chose_it(monkeypatch, models):
    assert await writer_routes(monkeypatch, models) == {("openrouter/anthropic/claude-sonnet-4.5",)}
