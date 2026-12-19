"""The pure parsers `sessions.py` builds every chat/post response body from.

All session content — posts, archives, selection, config, KB pills — lives in one JSON
`sessions.state` blob plus the ADK event log, both written by *other* writers (the Celery
worker mid-run, older releases, ADK itself). These functions are the only thing between a
malformed value and a 500 on `GET /sessions/{id}`, which the FE polls in a loop — so
"never raise" is a behavioural requirement here, not politeness.

No DB, no Redis, no network.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.progress import parse_progress_marker
from app.agents.shared.event_authors import INTENT_ROUTER_NAME
from app.agents.slug_compat import normalize_model_slug
from app.api.routes import sessions
from app.models.user import User
from app.schemas.session import ChatMessage, MessageType
from app.services.sessions import messages as session_messages
from app.services.sessions import state as session_state
from tests.support.time import NOW, freeze

pytestmark = pytest.mark.unit

TS = 1_800_000_000.0  # any fixed epoch; only ordering matters
UTC10 = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)


# --- builders ---------------------------------------------------------------- #
def post_dict(post_id: str = "p1", **over) -> dict:
    """A post as the agent stores it in `state["posts"]`."""
    d = {"id": post_id, "post": "hello", "created_at": UTC10.isoformat(), "updated_at": UTC10.isoformat()}
    d.update(over)
    return d


def part(text: str | None = None, thought: bool = False, function_call=None):
    return SimpleNamespace(text=text, thought=thought, function_call=function_call)


def event(author: str, *parts, timestamp: float | None = TS):
    """An ADK event shaped exactly as `_parse_events_to_messages` reads it."""
    return SimpleNamespace(
        author=author, content=SimpleNamespace(parts=list(parts)) if parts else None, timestamp=timestamp
    )


def agent_msg(ts: float, content: str = "answer") -> ChatMessage:
    return ChatMessage(type=MessageType.agent, content=content, timestamp=datetime.fromtimestamp(ts, tz=timezone.utc))


def in_progress(monkeypatch, *, posts=(), updates=(), archived=()) -> list:
    """Fake the three cross-process in-progress stores; returns the call log.

    Patched on `app.services.sessions.state`, where `get_posts_from_state` reads them —
    the route only re-exports it, so a patch on the route would bind nothing."""
    seen: list = []
    for name, value in (
        ("get_in_progress_posts", list(posts)),
        ("get_in_progress_updates", list(updates)),
        ("get_in_progress_archived_ids", set(archived)),
    ):
        monkeypatch.setattr(session_state, name, (lambda n, v: lambda sid: seen.append((n, sid)) or v)(name, value))
    return seen


@pytest.fixture(autouse=True)
def _clean_messages_cache():
    """The parse cache is a module global; a leaked entry silently skips a parse."""
    sessions._messages_cache.clear()
    yield
    sessions._messages_cache.clear()


# --- parse_post ------------------------------------------------------ #
@pytest.mark.parametrize("raw", [None, "", "null", "[1,2]", "42", '"text"', "not json {"])
def test_parse_post_returns_none_for_anything_but_a_json_object(raw):
    """A bare JSON scalar/list is plain agent prose, not a post.

    Without the isinstance guard `data.get` raises, and that 500 wedges the session
    GET the FE polls — one bad message froze whole sessions in a reload loop.
    """
    assert sessions.parse_post(raw) is None


def test_parse_post_reads_the_post_field():
    assert sessions.parse_post('{"post":"hi"}').post == "hi"


def test_parse_post_defaults_a_dict_without_post_to_empty_string():
    """A JSON object is still a post envelope even when the key is missing."""
    assert sessions.parse_post('{"other":"x"}').post == ""


# --- _parse_post ---------------------------------------------------- #
def test_parse_post_dict_fills_every_default_from_an_id_only_entry():
    """Posts written by older releases carry only an id; the FE needs a full object."""
    with freeze():
        post = sessions._parse_post({"id": "p1"})
    assert post.post == ""
    assert post.created_at == NOW and post.updated_at == NOW
    assert post.share_with_followers is True
    assert post.per_connection_settings == {}


def test_parse_post_dict_without_id_returns_none():
    """A KeyError here would take down the whole session GET."""
    assert sessions._parse_post({"post": "orphan"}) is None


@pytest.mark.parametrize("field", ["created_at", "updated_at", "archived_at"])
@pytest.mark.parametrize(
    "value",
    ["2026-01-01T10:00:00", datetime(2026, 1, 1, 10, 0), "2026-01-01T12:00:00+02:00", UTC10],
)
def test_parse_post_dict_normalizes_every_timestamp_shape(field, value):
    """run_agent archives with naive `datetime.now()`; the routes use aware UTC. Naive
    values must be relabelled UTC (mixing them makes `archived_posts.sort()` raise) and
    aware ones must keep their instant. All three fields carry their own guard."""
    assert getattr(sessions._parse_post(post_dict(**{field: value})), field) == UTC10


@pytest.mark.parametrize(
    "parts,flag,expected",
    [(["a", "b"], None, True), (["a"], False, False), (None, True, True)],
)
def test_parse_post_dict_resolves_the_thread_flag(parts, flag, expected):
    """`is_thread` drives multi-part publishing; a wrong value posts the wrong shape.

    len(parts) > 1 derives it, an explicit flag wins when there are no parts.
    """
    raw = post_dict(parts=parts)
    if flag is not None:
        raw["is_thread"] = flag
    assert sessions._parse_post(raw).is_thread is expected


def test_parse_post_dict_normalizes_a_legacy_model_slug():
    """Old state holds versioned slugs; the FE only knows family slugs."""
    assert sessions._parse_post(post_dict(model="grok-4-5")).model == "grok"


def test_saved_platform_intent_reaches_active_and_pending_session_cards():
    state = {
        "posts": [post_dict("p1", content_platform="threads")],
        "_pending_post:p2": post_dict("p2", content_platform="bluesky"),
    }
    active, _, _ = sessions.get_posts_from_state(state)
    assert [(post.id, post.content_platform) for post in active] == [
        ("p1", "threads"), ("p2", "bluesky"),
    ]


def test_parse_post_dict_swallows_an_unparseable_timestamp():
    assert sessions._parse_post(post_dict(created_at="garbage")) is None


# --- get_posts_from_state ------------------------------------------ #
def test_get_posts_from_state_returns_posts_and_selection():
    state = {"posts": [post_dict("p1"), post_dict("p2")], "selected_post_id": "p2"}
    active, archived, selected = sessions.get_posts_from_state(state)
    assert [p.id for p in active] == ["p1", "p2"]
    assert archived == [] and selected == "p2"


def test_get_posts_from_state_shows_a_pending_post_not_yet_merged():
    """Parallel writers park posts under `_pending_post:*` until run_agent merges them;
    skipping them makes a finished generation look empty until the next poll."""
    state = {"posts": [post_dict("p1")], "_pending_post:writer_a": post_dict("p2")}
    active, _, _ = sessions.get_posts_from_state(state)
    assert [p.id for p in active] == ["p1", "p2"]


def test_get_posts_from_state_orders_pending_and_in_progress_batch(monkeypatch):
    in_progress(monkeypatch, posts=[
        post_dict("second", planned_ordinal=1),
        post_dict("third", planned_ordinal=2),
    ])
    state = {
        "posts": [post_dict("existing")],
        "_pending_post:a": post_dict("third", planned_ordinal=2),
        "_pending_post:b": post_dict("first", planned_ordinal=0),
    }

    active, _, _ = sessions.get_posts_from_state(state, session_id="s1")

    assert [p.id for p in active] == ["existing", "first", "second", "third"]


def test_get_posts_from_state_dedupes_a_pending_post_already_merged():
    """The merge and the poll race; the same post must never render twice."""
    state = {"posts": [post_dict("p1")], "_pending_post:writer_a": post_dict("p1")}
    active, _, _ = sessions.get_posts_from_state(state)
    assert [p.id for p in active] == ["p1"]


def test_get_posts_from_state_appends_in_progress_posts(monkeypatch):
    in_progress(monkeypatch, posts=[post_dict("p3")])
    active, _, _ = sessions.get_posts_from_state({"posts": [post_dict("p1")]}, session_id="s1")
    assert [p.id for p in active] == ["p1", "p3"]


def test_get_posts_from_state_hides_posts_archived_during_the_run(monkeypatch):
    """ADK persists state only after the run, so an archive is invisible in `posts`;
    without the in-progress set the FE keeps showing a post the agent threw away."""
    in_progress(monkeypatch, archived=["p1"])
    state = {"posts": [post_dict("p1"), post_dict("p2")]}
    active, _, _ = sessions.get_posts_from_state(state, session_id="s1")
    assert [p.id for p in active] == ["p2"]


def test_get_posts_from_state_applies_an_in_progress_update_without_mutating_state(monkeypatch):
    """The update is applied to a copy — the state dict is the post-run merge's input."""
    in_progress(monkeypatch, updates=[{"post_id": "p1", "content": "new", "parts": ["a", "b"]}])
    raw = post_dict("p1", post="old")
    active, _, _ = sessions.get_posts_from_state({"posts": [raw]}, session_id="s1")
    assert (active[0].post, active[0].parts, active[0].is_thread) == ("new", ["a", "b"], True)
    assert raw["post"] == "old" and "parts" not in raw


def test_get_posts_from_state_ignores_an_in_progress_update_for_an_unknown_post(monkeypatch):
    in_progress(monkeypatch, updates=[{"post_id": "ghost", "content": "new"}])
    active, _, _ = sessions.get_posts_from_state({"posts": [post_dict("p1")]}, session_id="s1")
    assert [(p.id, p.post) for p in active] == [("p1", "hello")]


def test_get_posts_from_state_sorts_archived_newest_first_across_mixed_timestamps():
    """`archived_at` may be absent (falls back to `updated_at`), naive or offset-aware —
    comparing a naive against an aware datetime raises TypeError and 500s the GET."""
    state = {
        "archived_posts": [
            post_dict("a1", archived_at="2026-03-01T00:00:00", updated_at="2026-01-01T00:00:00"),
            post_dict("a2", archived_at=None, updated_at="2026-06-01T00:00:00+00:00"),
            post_dict("a3", archived_at="2026-02-01T00:00:00+02:00", updated_at="2026-01-01T00:00:00"),
        ]
    }
    _, archived, _ = sessions.get_posts_from_state(state)
    assert [p.id for p in archived] == ["a2", "a1", "a3"]


def test_get_posts_from_state_never_touches_the_store_without_a_session_id(monkeypatch):
    """The admin/read paths pass no session id; a Redis round-trip there is a bug."""
    seen = in_progress(monkeypatch, posts=[post_dict("p9")])
    active, _, _ = sessions.get_posts_from_state({"posts": [post_dict("p1")]})
    assert seen == [] and [p.id for p in active] == ["p1"]


# --- dropdowns ----------------------------------------------------- #
@pytest.mark.parametrize(
    "state",
    [{"post_type": None, "post_format": {"slug": "listicle", "name": "n"}}, {"size": {"slug": "listicle", "name": "n"}}],
)
def test_get_dropdown_from_state_walks_the_backward_compat_alias_chain(state):
    """Sessions created before each rename still have to render their config."""
    option = sessions.get_dropdown_from_state(state, "post_type")
    assert (option.slug, option.name) == ("listicle", "Listicle")  # the card's name, never the stored one


def test_a_removed_post_format_reads_as_none():
    """A chat that stored a removed format shows none, with no error."""
    assert sessions.get_dropdown_from_state({"post_type": {"slug": "hot_take", "name": "Hot Take"}}, "post_type") is None


def test_get_dropdown_from_state_returns_none_for_a_dict_without_slug():
    assert sessions.get_dropdown_from_state({"mode": {"name": "n"}}, "mode") is None


def test_get_dropdown_list_from_state_wraps_a_legacy_single_dict():
    """`models` was one object before multi-model; old sessions must not 500."""
    result = sessions.get_dropdown_list_from_state({"models": {"slug": "s", "name": "n"}}, "models")
    assert [o.slug for o in result] == ["s"]


def test_get_dropdown_list_from_state_drops_only_the_malformed_entries():
    state = {"models": [{"slug": "a", "name": "A"}, {"slug": "b"}, "junk"]}
    assert [o.slug for o in sessions.get_dropdown_list_from_state(state, "models")] == ["a"]


def test_get_dropdown_list_from_state_returns_none_when_nothing_survives():
    """None (not []) so the response field stays absent rather than an empty picker."""
    assert sessions.get_dropdown_list_from_state({"models": [{"slug": "b"}]}, "models") is None


# --- _parse_events_to_messages ------------------------------------- #
def test_parse_events_renders_a_user_turn_and_an_agent_answer():
    messages, latest = sessions._parse_events_to_messages(
        [event("user", part("hi")), event("consultant", part("hello"))]
    )
    assert [(m.type, m.content) for m in messages] == [
        (MessageType.user, "hi"),
        (MessageType.agent, "hello"),
    ]
    assert messages[0].timestamp == datetime.fromtimestamp(TS, tz=timezone.utc)
    assert latest is None


def test_parse_events_turns_a_json_answer_into_a_post_message():
    """The generated post reaches the FE only through this branch."""
    messages, latest = sessions._parse_events_to_messages([event("consultant", part('{"post":"x"}'))])
    assert messages[0].type is MessageType.post
    assert messages[0].generated_post.post == "x"
    assert latest.post == "x"


def test_parse_events_emits_a_thought_for_a_user_facing_author():
    messages, _ = sessions._parse_events_to_messages([event("consultant", part("reasoning", thought=True))])
    assert [m.type for m in messages] == [MessageType.thought]


def test_parse_events_suppresses_thoughts_from_internal_writers():
    """Writer reasoning is raw prompt-shaped plumbing; leaking it into chat is a leak."""
    messages, _ = sessions._parse_events_to_messages([event("writer_sonnet", part("scratchpad", thought=True))])
    assert messages == []


def test_parse_events_maps_a_progress_marker_to_a_tool_chip():
    """`[progress:x]` is the graph's only live-progress channel — never a chat bubble."""
    messages, _ = sessions._parse_events_to_messages([event("postory_root", part("[progress:web_search]"))])
    assert [(m.type, m.tool_name, m.content) for m in messages] == [
        (MessageType.tool_call, "web_search", "web_search")
    ]


def test_parse_events_renders_internal_author_text_as_a_tool_chip():
    """Router/planner JSON must surface as activity, never as something the user reads."""
    messages, _ = sessions._parse_events_to_messages([event(INTENT_ROUTER_NAME, part('{"route":"POSTS"}'))])
    assert [(m.type, m.content) for m in messages] == [(MessageType.tool_call, INTENT_ROUTER_NAME)]


def test_parse_events_records_a_function_call():
    messages, _ = sessions._parse_events_to_messages(
        [event("consultant", part(function_call=SimpleNamespace(name="web_search")))]
    )
    assert [(m.type, m.tool_name) for m in messages] == [(MessageType.tool_call, "web_search")]


@pytest.mark.parametrize("evt", [event("user"), event("user", timestamp=TS)])
def test_parse_events_skips_events_without_content(evt):
    assert sessions._parse_events_to_messages([evt]) == ([], None)


def test_parse_events_falls_back_to_now_for_a_timestampless_event():
    """Crafted node-input events are appended without a Runner stamp."""
    with freeze():
        messages, _ = sessions._parse_events_to_messages([event("user", part("hi"), timestamp=None)])
    assert messages[0].timestamp == NOW


# --- events_to_messages cache -------------------------------------- #
def _count_parses(monkeypatch) -> list[int]:
    """Record how many events each real parse was handed.

    Patched on `app.services.sessions.messages`, where `events_to_messages` reads it."""
    sizes: list[int] = []
    real = session_messages._parse_events_to_messages
    monkeypatch.setattr(
        session_messages, "_parse_events_to_messages", lambda events: sizes.append(len(events)) or real(events)
    )
    return sizes


def test_events_to_messages_reparses_nothing_when_the_log_is_unchanged(monkeypatch):
    """Every GET/poll re-reads the whole event log; re-parsing it is the hot path."""
    sizes = _count_parses(monkeypatch)
    events = [event("user", part("hi")), event("consultant", part("yo"))]
    first, _ = sessions.events_to_messages(events, session_id="s1")
    second, _ = sessions.events_to_messages(events, session_id="s1")
    assert sizes == [2]
    assert [m.content for m in second] == [m.content for m in first]


def test_events_to_messages_parses_only_the_new_tail(monkeypatch):
    """ADK events are append-only, so only the tail can contain new messages."""
    sizes = _count_parses(monkeypatch)
    events = [event("user", part("a")), event("consultant", part("b"))]
    sessions.events_to_messages(events, session_id="s1")
    events += [event("user", part("c")), event("consultant", part("d"))]
    incremental, _ = sessions.events_to_messages(events, session_id="s1")
    assert sizes == [2, 2]  # the spy is on the module attribute: measure before re-parsing
    full, _ = sessions._parse_events_to_messages(events)
    assert [m.content for m in incremental] == [m.content for m in full]


def test_events_to_messages_returns_a_list_the_caller_may_mutate():
    """`_attach_kb_sources` and the route both build on the returned list; handing back
    the cached list itself lets one request's edit leak into every later poll. Walks all
    three return sites: full parse, cache hit, incremental tail parse."""
    events = [event("consultant", part("a"))]
    for step in range(3):
        if step == 2:
            events.append(event("consultant", part("b")))  # forces the incremental branch
        returned, _ = sessions.events_to_messages(events, session_id="s1")
        returned.append(agent_msg(TS, "injected"))
        fresh, _ = sessions.events_to_messages(events, session_id="s1")
        assert "injected" not in [m.content for m in fresh], f"aliased at step {step}"


def test_events_to_messages_keeps_the_cached_post_when_the_tail_has_none():
    """The FE's `latest_post` must survive a follow-up turn that only chats."""
    events = [event("consultant", part('{"post":"x"}'))]
    sessions.events_to_messages(events, session_id="s1")
    events.append(event("consultant", part("just talking")))
    _, latest = sessions.events_to_messages(events, session_id="s1")
    assert latest.post == "x"


def test_events_to_messages_without_a_session_id_does_not_cache():
    sessions.events_to_messages([event("user", part("hi"))], session_id=None)
    assert sessions._messages_cache == {}


def test_events_to_messages_cache_stays_bounded():
    """One entry per session id, in a long-lived web process — unbounded is a leak."""
    for i in range(sessions._MESSAGES_CACHE_MAX + 1):
        sessions.events_to_messages([event("user", part("hi"))], session_id=f"s{i}")
    assert len(sessions._messages_cache) <= sessions._MESSAGES_CACHE_MAX


def test_invalidate_messages_cache_forces_a_full_reparse(monkeypatch):
    """Deleting a session must not leave its messages readable from cache."""
    sizes = _count_parses(monkeypatch)
    events = [event("user", part("hi"))]
    sessions.events_to_messages(events, session_id="s1")
    sessions.invalidate_messages_cache("s1")
    sessions.events_to_messages(events, session_id="s1")
    assert sizes == [1, 1]


# --- KB source binding --------------------------------------------- #
def test_kb_source_sets_orders_flushed_turns_then_the_current_one():
    state = {
        "_kb_sources_log": [
            {"sources": [{"source_id": "a"}], "ts": 1.0},
            {"sources": [{"source_id": "b"}], "ts": 2.0},
        ],
        "_kb_sources": [{"source_id": "c"}],
        "_kb_sources_ts": 3.0,
    }
    assert [s["ts"] for s in sessions._kb_source_sets(state)] == [1.0, 2.0, 3.0]


def test_kb_source_sets_drops_empty_sets():
    state = {"_kb_sources_log": [{"sources": [], "ts": 1.0}, {"sources": [{"source_id": "a"}], "ts": 2.0}]}
    assert [s["ts"] for s in sessions._kb_source_sets(state)] == [2.0]


def test_attach_kb_sources_binds_each_turn_to_its_own_answer():
    """Two turns whose KB calls both land between answer 1 and answer 2 — the case that
    needs *both* halves of the algorithm. The `>= ts` scan must skip answer 0 (it predates
    both calls) and the already-bound set must skip answer 1, or one answer carries both
    pills while its neighbour shows sources it never used."""
    messages = [agent_msg(TS, "before"), agent_msg(TS + 100, "first"), agent_msg(TS + 200, "second")]
    state = {
        "_kb_sources_log": [{"sources": [{"source_id": "a"}], "ts": TS + 50}],
        "_kb_sources": [{"source_id": "b"}],
        "_kb_sources_ts": TS + 60,
    }
    out = sessions._attach_kb_sources(messages, state)
    assert out[0].kb_sources is None
    assert [s.source_id for s in out[1].kb_sources] == ["a"]
    assert [s.source_id for s in out[2].kb_sources] == ["b"]


def test_attach_kb_sources_binds_a_legacy_timestampless_set_to_the_last_answer():
    """Sets written before `_kb_sources_ts` existed still have to render somewhere."""
    out = sessions._attach_kb_sources([agent_msg(TS), agent_msg(TS + 100)], {"_kb_sources": [{"source_id": "a"}]})
    assert out[0].kb_sources is None
    assert [s.source_id for s in out[1].kb_sources] == ["a"]


def test_attach_kb_sources_drops_a_set_newer_than_every_message():
    """A KB call whose answer event has not landed yet must not abort the response."""
    state = {
        "_kb_sources_log": [{"sources": [{"source_id": "late"}], "ts": TS + 10_000}],
        "_kb_sources": [{"source_id": "ok"}],
        "_kb_sources_ts": TS - 1,
    }
    out = sessions._attach_kb_sources([agent_msg(TS)], state)
    assert [s.source_id for s in out[0].kb_sources] == ["ok"]


def test_attach_kb_sources_copies_instead_of_mutating_the_cached_messages():
    """These messages come straight out of `_messages_cache`, so mutating them in place
    pins one request's pills onto every later poll — including an admin's."""
    cached = [agent_msg(TS)]
    out = sessions._attach_kb_sources(cached, {"_kb_sources": [{"source_id": "a"}]})
    assert out is not cached and out[0] is not cached[0]
    assert cached[0].kb_sources is None


def test_to_kb_refs_skips_malformed_entries_and_coerces_the_rest():
    refs = sessions._to_kb_refs(["junk", {"title": "no id"}, {"source_id": 7, "internal": 1}])
    assert len(refs) == 1
    assert (refs[0].source_id, refs[0].title, refs[0].tags) == ("7", "", [])


# --- surface / mode reconciliation + shared helpers ---------------- #
@pytest.mark.parametrize(
    "surface,mode_slug,expected_surface",
    [
        ("posts", None, "posts"),
        ("posts", "auto", "posts"),
    ],
)
def test_surface_and_mode_are_reconciled_both_ways(db, surface, mode_slug, expected_surface):
    """They are two names for the same fact and either half can arrive from the client.
    If they are allowed to disagree the graph routes on one while the rail lists on the
    other, and the chat is invisible in the surface that owns it."""
    from app.schemas.session import CreateSessionRequest, DropdownOption

    data = CreateSessionRequest(
        message="hi",
        surface=surface,
        mode=DropdownOption(slug=mode_slug, name=mode_slug.title()) if mode_slug else None,
    )
    resolved_surface, mode_state = sessions._resolve_surface_and_mode(
        db, data, User(is_admin=False)
    )
    assert resolved_surface == expected_surface


@pytest.mark.parametrize(
    "text,expected",
    [
        ("[progress:web_search]", "web_search"),
        ("  [progress:web_search]  ", "web_search"),
        ("[progress:Web]", None),
        ("prefix [progress:x]", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_progress_marker_matches_only_a_whole_lowercase_marker(text, expected):
    """A loose match would swallow user text that merely mentions the sentinel."""
    assert parse_progress_marker(text) == expected


@pytest.mark.parametrize(
    "slug,expected", [(None, None), ("grok-4-5", "grok"), ("opus-4-6", "opus"), ("unknown", "unknown")]
)
def test_normalize_model_slug_maps_versioned_slugs_and_passes_the_rest(slug, expected):
    assert normalize_model_slug(slug) == expected


# --- the history cache ------------------------------------ #
def test_a_message_inserted_before_an_event_already_read_is_shown_after_reload():
    """A Stop on a queued turn rescues the user's message into the transcript ahead of
    an event the cache already parsed: the cache rebuilds, never only the new tail."""
    from app.services.sessions import messages as m

    def ev(eid, author, text, ts):
        return SimpleNamespace(id=eid, author=author, content=SimpleNamespace(parts=[part(text)]), timestamp=ts)

    sid = "s-cache-prefix"
    m._messages_cache.pop(sid, None)
    first = [ev("e1", "user", "one", TS), ev("e2", "consultant", "answer", TS + 2)]
    assert [x.content for x in m.events_to_messages(first, sid)[0]] == ["one", "answer"]
    rescued = [first[0], ev("e3", "user", "two", TS + 1), first[1]]
    assert [x.content for x in m.events_to_messages(rescued, sid)[0]] == ["one", "two", "answer"]
    tail = [*rescued, ev("e4", "consultant", "more", TS + 3)]
    assert [x.content for x in m.events_to_messages(tail, sid)[0]] == ["one", "two", "answer", "more"]
    m._messages_cache.pop(sid, None)


def test_an_event_rewritten_in_place_is_parsed_again_by_its_revision(monkeypatch):
    """A clearing keeps the event's id and count; an unchanged chat is not parsed again."""
    from app.services.sessions import messages as m

    def ev(eid, text, revision=None):
        meta = {"llm_route": "r", **({m.EVENT_REVISION_KEY: revision} if revision else {})}
        return SimpleNamespace(id=eid, author="consultant", content=SimpleNamespace(parts=[part(text)]), timestamp=TS,
                               custom_metadata=meta)

    sid, parses, parse = "s-cache-revision", [], m._parse_events_to_messages
    monkeypatch.setattr(m, "_parse_events_to_messages", lambda events: parses.append(len(events)) or parse(events))
    m._messages_cache.pop(sid, None)

    def shown(*events):
        return [x.content for x in m.events_to_messages(list(events), sid)[0]]

    assert shown(ev("e1", "a link"), ev("e2", "b")) == ["a link", "b"]
    assert shown(ev("e1", "gone", "r1"), ev("e2", "b")) == ["gone", "b"]
    assert shown(ev("e1", "gone", "r1"), ev("e2", "b"), ev("e3", "c")) == ["gone", "b", "c"]
    assert shown(ev("e1", "gone again", "r2"), ev("e2", "b"), ev("e3", "c"), ev("e4", "d")) == ["gone again", "b", "c", "d"]
    assert shown(ev("e1", "gone again", "r2"), ev("e2", "b"), ev("e3", "c"), ev("e4", "d")) == ["gone again", "b", "c", "d"]
    assert parses == [2, 2, 1, 4]
    m._messages_cache.pop(sid, None)
