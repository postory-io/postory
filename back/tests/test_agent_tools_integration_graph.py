"""Tool ↔ graph ↔ route integration.

These pin the contracts that span module boundaries and that nothing raises on:
the cross-turn web source memory (tool → entry node → digest → response layer),
the in-progress store → `GET /sessions/{id}` overlay, and the link extraction
wiring that spends money (web search's is ``test_graph_dispatch_node.py``'s).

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
