"""A stopped link request is retried from its source, never from a profile topic."""

import pytest
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.graph import posts_workflow as pw
from app.agents.graph.pipeline import context
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.source_request import (
    SOURCE_REQUEST_KEY, SOURCE_RETRY_KEY, complete_source_request,
    start_source_request,
)
from app.agents.graph.routing import route_mapper
from app.agents.graph.workflow import build_root_workflow
from app.agents.shared.constants import TURN_INTENT_KEY
from app.agents.tools.link_tools.extract import YOUTUBE_READER_VERSION
from tests.factories.graph_pipeline_harness import (  # noqa: F401 — pytest fixtures
    agent_stub, graph_env, graph_state, make_post, pending_posts, reply, stub_writer,
)
from tests.factories.link_fixtures import credits_cover_every_act, video_length  # noqa: F401  (fixture imports)
from tests.support.fakes.graph import FakeCtx, stub_batch_guard_embeddings, text_event
from tests.support.fakes.redis import fake_redis  # noqa: F401 — pytest fixture

URL = "https://www.youtube.com/watch?v=synthetic01"
REQUEST = f"Write 2 posts in Spanish under 180 characters from {URL}"
BODY = (
    "The video explains why planting native flowers helps pollinators. Plant several "
    "species with overlapping bloom times, leave bare soil for nesting bees, and "
    "avoid pesticides so a small garden can support insects through the season."
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    stub_batch_guard_embeddings(monkeypatch)
    monkeypatch.setattr(context, "build_creator_profile", lambda state, recent: "")


def initial_state(**extra):
    return graph_state(studio_source="link", **extra)


def test_source_is_persisted_before_router_and_ignores_crafted_inputs():
    state = initial_state(_turn_message=REQUEST)
    ctx = FakeCtx(state, [
        text_event("user", "https://invalid.example/crafted", invocation_id=""),
        text_event("user", REQUEST, invocation_id="first"),
    ])
    start_source_request(ctx)
    assert state[SOURCE_REQUEST_KEY] == {"message": REQUEST, "url": URL, "status": "pending"}
    # A new context with only persisted state models reload after stopping router.
    reloaded = FakeCtx(dict(state, _turn_message="Recreate", **{TURN_INTENT_KEY: "recreate"}))
    route_mapper(reloaded, {"intent": "CREATE"})
    assert reloaded.state["_turn_message"] == REQUEST
    assert reloaded.state[SOURCE_RETRY_KEY]


def test_source_retry_honors_original_quotes_instead_of_wrong_selected_post():
    state = initial_state(
        _turn_message=REQUEST, _turn_source_retry=True,
        **{TURN_INTENT_KEY: "recreate"}, selected_post_id="wrong",
        posts=[make_post("wrong", "A generic productivity topic", language="English")],
    )
    plan = PostPlan(
        brief="Summarize the source", count=2, count_explicit=True, count_quote="2 posts",
        output_language="Spanish", output_language_quote="in Spanish",
        length_counts="post_characters", user_char_limit=180, char_limit_quote="under 180 characters",
    )
    norm = normalize_plan(state, plan)
    assert norm.total_posts == 2
    assert norm.languages == ["Spanish"]
    assert norm.char_limit == 180
    assert norm.recreate_source_text is None
    assert not norm.board_recreate
    assert plan.sub_mode == "FROM_LINK"


def test_a_later_video_stopped_during_router_retries_the_latest_source():
    second = "Write one English post from https://www.youtube.com/watch?v=synthetic02"
    state = initial_state(_turn_message=second, **{SOURCE_REQUEST_KEY: {
        "message": REQUEST, "url": URL, "status": "done",
    }})
    start_source_request(FakeCtx(state))
    assert state[SOURCE_REQUEST_KEY]["message"] == second
    state.update(_turn_message="Recreate", **{TURN_INTENT_KEY: "recreate"})
    start_source_request(FakeCtx(state))
    route_mapper(FakeCtx(state), {"intent": "CREATE"})
    assert state["_turn_message"] == second


@pytest.mark.parametrize("message,resume,status", [
    ("Try that again", True, "pending"),
    ("Write a post about pottery", False, "superseded"),
])
def test_router_interprets_retry_versus_fresh_topic(message, resume, status):
    state = initial_state(_turn_message=message, **{SOURCE_REQUEST_KEY: {
        "message": REQUEST, "url": URL, "status": "pending",
    }})
    route_mapper(FakeCtx(state), {"intent": "CREATE", "resume_source_request": resume})
    assert state[SOURCE_REQUEST_KEY]["status"] == status
    assert state["_turn_message"] == (REQUEST if resume else message)


def test_extraction_without_a_finished_source_post_does_not_resolve_request():
    state = {SOURCE_REQUEST_KEY: {"message": REQUEST, "url": URL, "status": "pending"},
             "_parsed_url": URL, "_parsed_content": BODY, "_parsed_fresh": True}
    complete_source_request(state, "FROM_LINK", 0)
    assert state[SOURCE_REQUEST_KEY]["status"] == "pending"
    complete_source_request(state, "CREATE", 1)
    assert state[SOURCE_REQUEST_KEY]["status"] == "pending"
    complete_source_request(state, "FROM_LINK", 1)
    assert state[SOURCE_REQUEST_KEY]["status"] == "done"


def test_non_url_initial_prompt_opens_no_source_request():
    ctx = FakeCtx(initial_state(_turn_message="Write about pottery"), [text_event("user", "Write about pottery")])
    start_source_request(ctx)
    assert SOURCE_REQUEST_KEY not in ctx.state


def test_a_source_question_does_not_force_future_recreate_back_to_that_link():
    state = initial_state(_turn_message=f"What do you think of {URL}?")
    ctx = FakeCtx(state, [text_event("user", state["_turn_message"])])
    start_source_request(ctx)
    route_mapper(ctx, {"intent": "CONSULT"})
    assert state[SOURCE_REQUEST_KEY]["status"] == "superseded"


def test_retry_button_does_not_depend_on_the_router_reading_its_label():
    state = initial_state(_turn_message="arbitrary UI label", **{
        TURN_INTENT_KEY: "recreate", SOURCE_REQUEST_KEY: {
            "message": REQUEST, "url": URL, "status": "pending",
        },
    })
    assert route_mapper(FakeCtx(state), {"intent": "CONSULT"}).actions.route == "CREATE"
    assert state["_turn_message"] == REQUEST


@pytest.mark.parametrize("grounded,status", [(True, "done"), (False, "pending")])
def test_legacy_completion_needs_a_successful_source_plan_not_just_a_board(grounded, status):
    state = initial_state(_turn_message="Recreate", _parsed_url=URL, _parsed_content=BODY,
                          posts=[make_post()], **{TURN_INTENT_KEY: "recreate"})
    events = [Event(author="user", invocation_id="first", message=REQUEST)]
    if grounded:
        events.extend([
            Event(author="post_planner", invocation_id="first", output={"sub_mode": "FROM_LINK"}),
            Event(author="posts_wf", invocation_id="first", output={"created": 1}),
        ])
    start_source_request(FakeCtx(state, events, invocation_id="retry"))
    assert state[SOURCE_REQUEST_KEY]["status"] == status
    if grounded:
        route_mapper(FakeCtx(state), {"intent": "CREATE"})
        assert state["_turn_message"] == "Recreate"
        assert not state[SOURCE_RETRY_KEY]


async def _legacy_retry(monkeypatch, *, failure=False, cached=False):
    planner_seen = []
    monkeypatch.setattr(pw, "create_intent_router", agent_stub("intent_router", {"intent": "CREATE"}))
    monkeypatch.setattr(pw, "create_post_planner", agent_stub("post_planner", {
        "sub_mode": "FROM_LINK", "brief": "Native pollinator gardens from the video",
        "count": 2, "count_explicit": True, "count_quote": "2 posts",
        "output_language": "Spanish", "output_language_quote": "in Spanish",
        "length_counts": "post_characters", "user_char_limit": 180, "char_limit_quote": "under 180 characters",
    }, seen=planner_seen))
    calls = stub_writer(monkeypatch, per_slot=True)
    extracted = []

    async def extract(url, state, **_):
        extracted.append(url)
        if failure:
            return {"success": False, "error": "Video unavailable"}
        state["_parsed_url"], state["_parsed_content"] = url, BODY
        return {"success": True, "source_type": "youtube_video"}

    monkeypatch.setattr(context, "extract_link_content_impl", extract)
    state = initial_state(posts=[make_post("wrong", "Unrelated account analytics advice.")],
                          **{TURN_INTENT_KEY: "recreate"})
    if cached:
        state.update(_parsed_url=URL, _parsed_content=BODY,
                     _parsed_meta={"v": YOUTUBE_READER_VERSION, "source_type": "youtube_video"})
    service = InMemorySessionService()
    session = await service.create_session(app_name="retry-test", user_id="u", session_id=state["_session_id"], state=state)
    await service.append_event(session, Event(author="user", invocation_id="initial", content=types.Content(role="user", parts=[types.Part(text=REQUEST)])))
    await service.append_event(session, Event(author="postory_root", invocation_id="run-rescue-old", message="Stopped"))
    # A prior buggy button recreate wrote a wrong-topic post. It must not be
    # mistaken for successful completion of the source obligation on reload.
    await service.append_event(session, Event(author="postory_root", invocation_id="inline-old", actions=EventActions(state_delta={TURN_INTENT_KEY: "recreate"})))
    await service.append_event(session, Event(author="user", invocation_id="old-recreate", content=types.Content(role="user", parts=[types.Part(text="Recreate")])))
    await service.append_event(session, Event(author="post_planner", invocation_id="old-recreate", output={"sub_mode": "CREATE"}))
    await service.append_event(session, Event(author="posts_wf", invocation_id="old-recreate", output={"created": 1}))
    runner = Runner(agent=build_root_workflow(), app_name="retry-test", session_service=service)
    events = [event async for event in runner.run_async(user_id="u", session_id=session.id, new_message=types.Content(role="user", parts=[types.Part(text="Recreate")]))]
    saved = await service.get_session(app_name="retry-test", user_id="u", session_id=session.id)
    return events, saved.state, extracted, planner_seen, calls


async def test_legacy_wrong_board_retry_extracts_original_and_writes_from_source(monkeypatch):
    events, state, extracted, seen, calls = await _legacy_retry(monkeypatch)
    assert extracted == [URL]
    assert seen and REQUEST in seen[0]
    assert "Unrelated account analytics advice" not in seen[0]
    assert len(calls) == 2
    assert all(BODY in call["brief"] for call in calls)
    assert all("Unrelated account analytics advice" not in call["brief"] for call in calls)
    assert len(pending_posts(state)) == 2
    assert not state["posts"]
    assert state["archived_posts"][0]["id"] == "wrong"
    assert state[SOURCE_REQUEST_KEY]["status"] == "done"
    assert "Created" in reply(events) or "Replaced" in reply(events)


async def test_retry_source_failure_preserves_board_and_never_calls_planner_or_writer(monkeypatch):
    events, state, extracted, seen, calls = await _legacy_retry(monkeypatch, failure=True)
    assert extracted
    assert not seen and not calls
    assert state["posts"][0]["id"] == "wrong"
    assert state[SOURCE_REQUEST_KEY]["status"] == "pending"
    assert "Video unavailable" in reply(events)


async def test_stop_after_extraction_reuses_cache_but_still_runs_original_request(monkeypatch):
    _, state, extracted, seen, calls = await _legacy_retry(monkeypatch, cached=True)
    assert not extracted
    assert REQUEST in seen[0]
    assert all(BODY in call["brief"] for call in calls)
    assert state[SOURCE_REQUEST_KEY]["status"] == "done"
