"""Tool ↔ graph ↔ route integration.

These pin the contracts that span module boundaries and that nothing raises on:
the cross-turn web source memory (tool → entry node → digest → response layer),
the in-progress store → `GET /sessions/{id}` overlay, and the two dispatch-node
wirings that spend money (link extraction, web search).

Companion file: ``test_agent_tools_integration.py`` (the DB-backed tool half).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.agents.graph.pipeline.context import link_context_node
from app.agents.graph.routing import domain_entry_node
from app.agents.graph.summaries import build_cited_sources_digest
from app.agents.tools.post_core import (
    archive_post_core,
    persist_new_post,
    persist_post_update,
)
from app.agents.tools.web_search import record_web_sources
from app.schemas.session import ChatMessage, MessageType
from tests.support.fakes.graph import FakeCtx, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401

UTC = timezone.utc


def _session_post(**kw):
    now = datetime.now(UTC).isoformat()
    base = {
        "id": str(uuid.uuid4()),
        "post": "hello world",
        "parts": None,
        "is_thread": False,
        "created_at": now,
        "updated_at": now,
        "archived_at": None,
        "model": None,
    }
    base.update(kw)
    return base


# --------------------------------------------------------------------------- #
# cross-turn source memory round trip (tool → entry node → digest).
# --------------------------------------------------------------------------- #
async def test_web_sources_survive_a_turn_boundary():
    """"Where did you get this?" must be answered from memory, not a re-search.

    Three modules share ``_kb_sources`` / ``_kb_sources_log`` (historical names):
    web search writes it, ``domain_entry_node`` flushes it at the next turn, and
    the digest replays it. Break any link and the follow-up either re-runs a paid
    search or answers "I don't have sources".
    """
    state: dict = {}

    # Turn 1: web search records two sources and stamps the turn timestamp.
    record_web_sources(
        state,
        [
            {"url": "https://web.test/threads", "title": "Threads guide"},
            {"url": "https://web.test/x", "title": "X guide"},
        ],
    )
    turn_one_ts = state["_kb_sources_ts"]
    # The stamp is what binds this set to this turn's answer — it must be real.
    assert isinstance(turn_one_ts, float) and turn_one_ts > 0
    assert [s["source_id"] for s in state["_kb_sources"]] == [
        "https://web.test/threads",
        "https://web.test/x",
    ]

    # Turn 2 begins: the entry node flushes turn 1 into the persistent log.
    entry_ctx = FakeCtx(state, [text_event("user", "and for X?")])
    domain_entry_node(entry_ctx, "and for X?")

    assert state["_kb_sources"] == []
    assert len(state["_kb_sources_log"]) == 1
    assert state["_kb_sources_log"][0]["ts"] == turn_one_ts
    assert [s["source_id"] for s in state["_kb_sources_log"][0]["sources"]] == [
        "https://web.test/threads",
        "https://web.test/x",
    ]

    # Turn 2: a second search; a URL repeated within it must not dupe.
    record_web_sources(
        state,
        [
            {"url": "https://web.test/a", "title": "Web A"},
            {"url": "https://web.test/a", "title": "Web A again"},
        ],
    )

    # Deduped by the PRODUCER, not just by the digest — a duplicated entry here
    # ships two identical pills in the FE payload.
    assert [s["source_id"] for s in state["_kb_sources"]] == ["https://web.test/a"]

    digest = build_cited_sources_digest(state)
    assert digest.count("\n- ") == 3
    assert digest.index("Threads guide") < digest.index("X guide") < digest.index("Web A")


# --------------------------------------------------------------------------- #
# each turn's source set binds to ITS OWN answer message.
# --------------------------------------------------------------------------- #
def _msg(kind: MessageType, content: str, ts: datetime) -> ChatMessage:
    return ChatMessage(type=kind, content=content, timestamp=ts)


def test_each_turns_sources_bind_to_its_own_answer():
    """The Sources pill is bound by TIMESTAMP, not by position in the list.

    Three turns; only turns 1 and 3 searched the web. Sources are recorded BEFORE
    the answer event, so each set binds to the earliest still-unbound agent
    message at/after its stamp. A walk that just took "the next unbound agent
    message" would hang turn 3's citations under turn 2's unrelated answer —
    exactly the mis-attribution this timestamp comparison exists to prevent,
    and invisible in any fixture where every turn cites something.
    """
    from app.api.routes import sessions as sessions_route

    t0 = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)
    messages = [
        _msg(MessageType.user, "q1", t0),
        _msg(MessageType.agent, "a1", t0 + timedelta(seconds=10)),
        _msg(MessageType.user, "q2", t0 + timedelta(seconds=20)),
        _msg(MessageType.agent, "a2 (no sources)", t0 + timedelta(seconds=30)),
        _msg(MessageType.user, "q3", t0 + timedelta(seconds=40)),
        _msg(MessageType.agent, "a3", t0 + timedelta(seconds=50)),
    ]
    state = {
        "_kb_sources_log": [
            {
                "sources": [{"source_id": "s1", "title": "First"}],
                "ts": (t0 + timedelta(seconds=5)).timestamp(),
            },
            {
                "sources": [{"source_id": "s3", "title": "Third"}],
                "ts": (t0 + timedelta(seconds=45)).timestamp(),
            },
        ]
    }

    out = sessions_route._attach_kb_sources(messages, state)

    assert [s.source_id for s in out[1].kb_sources] == ["s1"]
    assert out[3].kb_sources is None  # skipped: its turn cited nothing
    assert [s.source_id for s in out[5].kb_sources] == ["s3"]
    assert out[0].kb_sources is None and out[2].kb_sources is None
    # The originals are copied, never mutated (they are cached across requests).
    assert all(m.kb_sources is None for m in messages)


def test_legacy_untimestamped_sources_bind_to_the_latest_answer():
    """Sets written before ``_kb_sources_ts`` existed still have to land somewhere."""
    from app.api.routes import sessions as sessions_route

    t0 = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)
    messages = [
        _msg(MessageType.agent, "a1", t0),
        _msg(MessageType.agent, "a2", t0 + timedelta(seconds=10)),
    ]
    state = {"_kb_sources_log": [{"sources": [{"source_id": "s1"}], "ts": None}]}

    out = sessions_route._attach_kb_sources(messages, state)

    assert out[0].kb_sources is None
    assert [s.source_id for s in out[1].kb_sources] == ["s1"]


# --------------------------------------------------------------------------- #
# the in-progress store overlays GET /sessions/{id} mid-run.
# --------------------------------------------------------------------------- #
def test_get_session_overlays_the_in_progress_store(
    client, user_token, monkeypatch, fake_redis
):
    """ADK persists state only when the run ENDS; this is what the FE polls until then.

    Three overlays have to agree in one response: archived ids hide a post,
    the in-progress posts list adds the freshly created one, and a pending
    update replaces content and recomputes ``is_thread`` from ``parts``.
    """
    from app.api.routes import sessions as sessions_route

    session_id = str(uuid.uuid4())
    kept = _session_post(post="kept post")
    doomed = _session_post(post="doomed post")
    # What the DB holds: the pre-run snapshot. ADK does not persist a running
    # turn's state, so this is exactly what the route reads while the worker
    # is still writing — the overlays are the ONLY live signal.
    persisted = {
        "_session_id": session_id,
        "posts": [dict(kept), dict(doomed)],
        "archived_posts": [],
        "selected_post_id": None,
    }
    live = {
        "_session_id": session_id,
        "posts": [kept, doomed],
        "archived_posts": [],
        "selected_post_id": None,
    }

    # Mid-run tool activity — no merge, exactly as the runner leaves it.
    assert archive_post_core(live, doomed["id"])["success"] is True
    created = persist_new_post(live, "brand new post", None, "grok-4-5")
    persist_post_update(live, kept["id"], "kept part one", existing_parts=["old", "two"])

    async def _get_session(_user_id, _session_id):
        return SimpleNamespace(id=session_id, events=[], state=persisted)

    monkeypatch.setattr(sessions_route, "get_session", _get_session)

    response = client.get(
        f"/api/sessions/{session_id}", headers={"Authorization": f"Bearer {user_token}"}
    )

    assert response.status_code == 200
    posts = {p["id"]: p for p in response.json()["posts"]}
    assert doomed["id"] not in posts                 # hidden by the archived set
    assert posts[created["id"]]["post"] == "brand new post"
    assert posts[kept["id"]]["post"] == "kept part one"
    assert posts[kept["id"]]["parts"] == ["kept part one", "two"]
    assert posts[kept["id"]]["is_thread"] is True    # recomputed from parts
    # The overlay copies `updated_at` unvalidated (ISO str in the store, datetime
    # on the model); the FE does `new Date(...)` on it, so it must still parse.
    datetime.fromisoformat(posts[kept["id"]]["updated_at"])


# --------------------------------------------------------------------------- #
# link extraction wired into the creation pipeline's context node.
# --------------------------------------------------------------------------- #
async def _drain(agen):
    return [event async for event in agen]


def _route(event):
    return getattr(getattr(event, "actions", None), "route", None)


def _link_state(message: str, **extra) -> dict:
    """Node state with a post type set, so the config summary needs no DB."""
    state = {
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
        "post_type": {"slug": "tip", "name": "Tip", "description": "a short tip"},
        "_turn_message": message,
    }
    state.update(extra)
    return state


async def test_link_context_extracts_youtube_and_routes_to_the_planner(monkeypatch):
    """The REAL router + state writes, with only the video reader faked.

    (``test_graph_link_context.py`` stubs the whole extractor; this is the
    integration counterpart that proves the YouTube arm actually populates
    ``_parsed_content``/``_parsed_url`` and that the source_type it returns maps
    to the "youtube" enrichment marker the runner bills on.) The planner is told
    only that a source exists — the text itself goes to the writer brief.
    """
    from app.agents.tools.link_tools import extract, youtube
    from app.agents.tools.link_tools.youtube import VideoNotes

    async def _notes(_video_id, _seconds, _title):
        return VideoNotes("word " * 400)

    async def _title(_video_id):
        return "How to grow on X"

    async def _length(_video_id):
        return 600

    monkeypatch.setattr(youtube, "readable_seconds", _length)
    monkeypatch.setattr(extract, "read_youtube_video", _notes)
    monkeypatch.setattr(extract, "fetch_youtube_title", _title)

    state = _link_state("summarize https://youtu.be/dQw4w9WgXcQ please")
    events = await _drain(link_context_node(FakeCtx(state), None))

    assert state["_parsed_url"] == "https://youtu.be/dQw4w9WgXcQ"
    assert state["_parsed_content"].startswith("Video title: How to grow on X")
    assert state["external_apis"] == ["youtube"]
    assert state["_turn_charges"] == {"link:youtube:dQw4w9WgXcQ": {"part": "youtube", "seconds": 600}}

    plan_event = events[-1]
    assert _route(plan_event) == "PLAN"
    payload = plan_event.output
    # The planner is told a source exists and how big it is, never what it
    # says — its output includes archive_first, so page content must
    # not be able to reach it. The writer gets the full text downstream.
    assert "Extracted source content IS available" in payload
    assert state["_parsed_content"] not in payload
    assert "How to grow on X" not in payload


async def test_link_failure_aborts_the_turn_without_a_web_search_fallback(monkeypatch):
    """A dead link is a user-facing error, never a silently different answer.

    Falling back to web search here would spend Exa credits and answer about
    something the user did not link. The extractor's exact string is relayed
    (the node has no wording of its own on this path).
    """
    import importlib

    from app.agents.tools.link_tools import extract

    web_search_mod = importlib.import_module("app.agents.tools.web_search")

    async def _boom(_url):
        raise ValueError("crawl timed out")

    def _never(*_a, **_kw):  # pragma: no cover - the assertion is that it is unused
        raise AssertionError("web search must not run after a link failure")

    monkeypatch.setattr(extract, "process_article", _boom)
    monkeypatch.setattr(web_search_mod, "web_search_impl", _never)

    state = _link_state("write about https://example.test/post")
    events = await _drain(link_context_node(FakeCtx(state), None))

    fail_event = events[-1]
    assert _route(fail_event) == "FAIL"
    assert fail_event.output == {
        # The plain message, never the exception's text.
        "link_error": extract.PAGE_FETCH_ERROR
    }
    assert "_parsed_content" not in state
    assert "external_apis" not in state
    assert not any(_route(e) == "PLAN" for e in events)


# --------------------------------------------------------------------------- #
# create_dispatch_node's web-search wiring and its off switch.
# --------------------------------------------------------------------------- #
def _stub_dispatch(monkeypatch, *, search_result=None, on_search=None):
    """Replace everything around the research step: writers, slug lookup, voice."""
    from app.agents.graph.pipeline import dispatch

    briefs: list[str] = []
    calls: list[str] = []

    async def _web_search_impl(query):
        calls.append(query)
        if on_search is not None:
            on_search(query)
        return search_result

    # `_guard` has no default on purpose: dispatch hands every writer run the
    # batch de-duplication guard for its language (None when the batch is a
    # single post), and a stub that silently tolerated its absence would keep
    # passing if the fan-out stopped passing one.
    async def _run_one_post(_ctx, _slug, brief, _norm, _index, _guard):
        briefs.append(brief)
        return {"success": True, "post_id": str(uuid.uuid4())}

    monkeypatch.setattr(dispatch, "web_search_impl", _web_search_impl)
    monkeypatch.setattr(dispatch, "run_one_post", _run_one_post)
    monkeypatch.setattr(dispatch, "_resolve_writer_slug", lambda _state: "grok")
    monkeypatch.setattr(dispatch, "_voice_examples", lambda _state, _plan: "")
    return dispatch, briefs, calls


def _dispatch_state(**extra) -> dict:
    """Dispatch state with a post type set, so the brief needs no DB lookup."""
    state = {
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
        "post_type": {"slug": "tip", "name": "Tip", "description": "a short tip"},
        # The turn _plan's count is quoted from (the count-quote rule).
        "_turn_message": "write 1 post about the launch",
    }
    state.update(extra)
    return state


def _plan(**kw):
    from app.agents.graph.pipeline.schemas import PostPlan

    base = {
        "sub_mode": "CREATE",
        "brief": "write about the launch",
        "count": 1,
        "count_explicit": True,
        "count_quote": "1 post",
        "web_search_query": "postory launch",
    }
    base.update(kw)
    return PostPlan(**base)


async def test_dispatch_wires_web_search_into_state_sources_and_the_brief(monkeypatch):
    """One search feeds four consumers, and the `[n]` numbering must line up.

    ``sources`` (URL-only) drives the inline citation linkifier, ``source_items``
    the Sources pill, ``external_apis`` the surcharge, and the ``Sources:`` block
    is what lets the writer cite ``[1]`` and mean the first URL.
    """
    dispatch, briefs, calls = _stub_dispatch(
        monkeypatch,
        search_result={
            "success": True,
            "content": "Postory launched [1] and grew [2].",
            "sources": ["https://a.test", "https://b.test"],
            "source_items": [
                {"url": "https://a.test", "title": "A"},
                {"url": "https://b.test", "title": "B"},
            ],
        },
    )
    state = _dispatch_state(_enrichment_allowed=True)
    ctx = FakeCtx(state)

    events = await _drain(dispatch.create_dispatch_node(ctx, _plan()))

    assert calls == ["postory launch"]
    assert state["external_apis"] == ["web_search"]
    assert state["_web_search_sources"] == ["https://a.test", "https://b.test"]
    assert [s["source_id"] for s in state["_kb_sources"]] == [
        "https://a.test",
        "https://b.test",
    ]
    assert all(s["tags"] == ["web"] for s in state["_kb_sources"])
    assert len(briefs) == 1
    assert "Sources:\n[1] https://a.test\n[2] https://b.test" in briefs[0]
    # `notes` is the turn-reporting channel (topic chosen for the user, posts
    # replaced, count clamped, research unavailable). This turn made none of
    # those calls on the user's behalf, so it must come back EMPTY — a note here
    # would tell the user something that did not happen.
    assert events[-1].output == {
        "created": 1, "failed": 0, "failures": [], "note": "", "notes": [],
        "sticky_language": None, "sticky_account": None,
    }


async def test_dispatch_skips_web_search_when_enrichment_is_off(monkeypatch):
    """The money guard is one ``if``; its removal must be a red test.

    ``_enrichment_allowed=False`` has to skip the paid call entirely and still
    produce posts — a plain post is the degraded mode, not an error.
    """
    def _never(_query):  # pragma: no cover - the assertion is that it is unused
        raise AssertionError("Exa must not be called when enrichment is disabled")

    dispatch, briefs, calls = _stub_dispatch(monkeypatch, on_search=_never)
    state = _dispatch_state(_enrichment_allowed=False)

    events = await _drain(dispatch.create_dispatch_node(FakeCtx(state), _plan()))

    assert calls == []
    assert "external_apis" not in state
    assert "_web_search_result" not in state
    assert "_kb_sources" not in state
    assert len(briefs) == 1
    assert "Sources:" not in briefs[0]
    # Posts are still produced — degraded, not failed.
    assert events[-1].output["created"] == 1


async def test_dispatch_survives_a_web_search_that_failed(monkeypatch):
    """Exa returning ``success: False`` degrades the post; it must not bill or crash.

    The failure arm only logs, so nothing else in the node is guarded: reading
    ``result["content"]`` there would KeyError mid-run, and recording
    ``external_apis`` would surcharge the user for a search that returned
    nothing. The turn still has to produce the post it was asked for.
    """
    dispatch, briefs, calls = _stub_dispatch(
        monkeypatch, search_result={"success": False, "error": "exa 502"}
    )
    state = _dispatch_state(_enrichment_allowed=True)

    events = await _drain(dispatch.create_dispatch_node(FakeCtx(state), _plan()))

    assert calls == ["postory launch"]
    assert "external_apis" not in state       # no surcharge for a failed search
    assert "_web_search_result" not in state
    assert "_kb_sources" not in state
    assert len(briefs) == 1
    assert "Sources:" not in briefs[0]
    assert "write about the launch" in briefs[0]
    assert events[-1].output["created"] == 1
