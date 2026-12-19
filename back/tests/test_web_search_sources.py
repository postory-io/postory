"""Web search: recording sources into the per-message "Sources" pill.

Pure logic — no DB/network, safe against the shared dev DB. ``record_web_sources``
appends web results onto the same ``_kb_sources`` state list KB retrieval uses, so
they ride the existing per-message bind + render rails. We lock in the dict shape,
dedup, KB coexistence, and the timestamp stamp that the binding depends on.
"""
from app.agents.tools.web_search import record_web_sources

WEB = [
    {"url": "https://a.com/x", "title": "Alpha"},
    {"url": "https://b.com/y", "title": "Beta"},
]


def test_appends_web_entries_to_empty_state():
    state = {}
    record_web_sources(state, WEB)
    srcs = state["_kb_sources"]
    assert [s["source_id"] for s in srcs] == ["https://a.com/x", "https://b.com/y"]
    assert srcs[0] == {
        "source_id": "https://a.com/x",
        "title": "Alpha",
        "url": "https://a.com/x",
        "tags": ["web"],
    }
    # The timestamp the bind step (_attach_kb_sources) keys on must be stamped.
    assert isinstance(state["_kb_sources_ts"], float)


def test_dedupes_by_url():
    state = {}
    record_web_sources(state, WEB)
    record_web_sources(state, [{"url": "https://a.com/x", "title": "Alpha again"}])
    urls = [s["source_id"] for s in state["_kb_sources"]]
    assert urls == ["https://a.com/x", "https://b.com/y"]  # no duplicate


def test_coexists_with_kb_sources_no_collision():
    # KB sources have UUID source_ids; web has url ids — different keys, both kept.
    state = {
        "_kb_sources": [
            {"source_id": "11111111-1111-1111-1111-111111111111",
             "title": "KB article", "url": "https://help.x.com/a", "tags": ["x"]},
        ]
    }
    record_web_sources(state, [{"url": "https://a.com/x", "title": "Alpha"}])
    srcs = state["_kb_sources"]
    assert len(srcs) == 2
    assert srcs[0]["tags"] == ["x"]
    assert srcs[1]["tags"] == ["web"]


def test_missing_title_becomes_empty_string():
    state = {}
    record_web_sources(state, [{"url": "https://a.com/x"}])
    assert state["_kb_sources"][0]["title"] == ""


def test_skips_items_without_url():
    state = {}
    record_web_sources(state, [{"title": "no url"}, {"url": "", "title": "blank"}])
    assert state.get("_kb_sources", []) == []


def test_noop_on_empty_or_none():
    state = {}
    record_web_sources(state, [])
    record_web_sources(state, None)
    # Nothing recorded, and no timestamp stamped (nothing to bind).
    assert "_kb_sources" not in state
    assert "_kb_sources_ts" not in state
