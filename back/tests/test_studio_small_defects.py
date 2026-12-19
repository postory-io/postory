"""Six small Studio defects from the 10-30 workers.

1. "write posts from it" after a turn that only discussed a pasted link writes from
   that page: the router's ``source_in_earlier_message`` field, never the words.
2. A post number in a chat with 0 posts names no "(1–0)" range.
3. (front) the extract chip is transient — toolInfo.test.ts.
4. A lone board post is the manage target when none is selected.
5. A writer error on the last attempt keeps an earlier usable post.
6. The Post assistant's hand-off count is the count written.
"""

from types import SimpleNamespace

import pytest

from app.agents import model_config
from app.agents.graph.manage_finalize import _board_not_found_message
from app.agents.graph.pipeline import context as context_mod
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS
from app.agents.graph.pipeline.earlier_source import EARLIER_SOURCE_URL_KEY
from app.agents.graph.pipeline.edit_planner_recovery import position_not_found
from app.agents.graph.pipeline.manage import manage_context_node
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.planner import DEFAULT_COUNT
from app.agents.graph.pipeline.schemas import EditPlan, PostPlan
from app.agents.graph.pipeline.source_request import SOURCE_REQUEST_KEY
from app.agents.graph.routing import domain_entry_node, route_mapper
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, HANDOFF_POST_COUNT_KEY, hand_off_to_writer
from tests.support.fakes.graph import FakeCtx

URL = "https://example.com/pollinators"
ARTICLE = (
    "Planting native flowers helps pollinators: several species with overlapping bloom "
    "times, bare soil for nesting bees and no pesticides let a small garden feed insects "
    "from spring to autumn."
)
WRITER_SLUG = "sonnet"


def _state(message="", **extra):
    state = {
        "surface": "posts",
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [], "archived_posts": [], "selected_post_id": None,
        "post_type": {"name": "Post", "slug": "post"},
        "studio_source": "idea",
        "_turn_message": message,
    }
    state.update(extra)
    return state


# --- 1. an earlier message's link -------------------------------------------------

def _after_link_discussion(message):
    """The state after a turn that only discussed a pasted link (the record of it)."""
    return _state(message, **{SOURCE_REQUEST_KEY: {
        "message": f"what do you think of {URL}?", "url": URL, "status": "superseded"}})


class _Extractor:
    def __init__(self):
        self.calls = []

    async def __call__(self, url, state):
        self.calls.append(url)
        state.update({"_parsed_content": ARTICLE, "_parsed_url": url})
        return {"success": True, "source_type": "article", "cleaned_length": len(ARTICLE)}


async def _link_turn(state, monkeypatch):
    extractor = _Extractor()
    monkeypatch.setattr(context_mod, "extract_link_content_impl", extractor)
    monkeypatch.setattr(context_mod, "build_creator_profile", lambda state, recent: "")
    events = [e async for e in context_mod.link_context_node(FakeCtx(state), None)]
    return extractor, events[-1].output


async def test_write_from_it_reads_the_earlier_link(monkeypatch):
    state = _after_link_discussion("write posts from it")
    route_mapper(FakeCtx(state), {"intent": "CREATE", "source_in_earlier_message": True})
    assert state[EARLIER_SOURCE_URL_KEY] == URL

    extractor, payload = await _link_turn(state, monkeypatch)
    assert extractor.calls == [URL]
    assert f"Extracted source content IS available (from {URL}" in payload
    assert "pasted in an earlier message" in payload
    # The planner's topic read becomes the page.
    plan = PostPlan(brief="posts about pollinators", sub_mode="CREATE", topic_from_profile=True)
    normalize_plan(state, plan)
    assert plan.sub_mode == "FROM_LINK" and plan.topic_from_profile is False


async def test_another_topic_in_the_same_chat_never_reads_the_old_link(monkeypatch):
    state = _after_link_discussion("write posts about tea")
    route_mapper(FakeCtx(state), {"intent": "CREATE", "source_in_earlier_message": False})
    assert state[EARLIER_SOURCE_URL_KEY] == ""

    extractor, payload = await _link_turn(state, monkeypatch)
    assert extractor.calls == []
    assert "Link status: No extracted link content." in payload
    plan = PostPlan(brief="posts about tea", sub_mode="CREATE")
    normalize_plan(state, plan)
    assert plan.sub_mode == "CREATE"


def test_a_link_in_the_message_wins_and_a_new_turn_starts_clean():
    state = _after_link_discussion("write posts from https://other.example/x")
    route_mapper(FakeCtx(state), {"intent": "CREATE", "source_in_earlier_message": True})
    assert state[EARLIER_SOURCE_URL_KEY] == ""

    state = _after_link_discussion("write posts from it")
    route_mapper(FakeCtx(state), {"intent": "CREATE", "source_in_earlier_message": True})
    ctx = FakeCtx(state)
    domain_entry_node(ctx, None)
    assert state[EARLIER_SOURCE_URL_KEY] == ""


# --- 2. no "(1–0)" range at 0 posts -----------------------------------------------

def test_a_post_number_at_zero_posts_names_no_range():
    answer = position_not_found(_state("rewrite post 1"), EditPlan(referenced_position=1))
    assert answer == "There's no post 1 — this chat has 0 posts."
    two = _state("rewrite post 3", posts=[{"id": "p1"}, {"id": "p2"}])
    assert position_not_found(two, EditPlan(referenced_position=3)).endswith("(1–2)?")
    # One post: no "(1–1)".
    one = _state("remove the image from post 2", posts=[{"id": "p1"}])
    assert position_not_found(one, EditPlan(referenced_position=2)) == "There's no post 2 — there's only post 1."


@pytest.mark.parametrize("uk", [False, True])
def test_the_manage_answer_at_zero_posts_names_no_number(uk):
    message = _board_not_found_message({"total": 0}, uk)
    assert "1–0" not in message and "0" not in message


# --- 4. a lone board post is the target ------------------------------------------

def test_a_lone_post_is_the_manage_target():
    state = _state("заархівуй пост", posts=[{"id": "only", "post": "Tea"}])
    payload = manage_context_node(FakeCtx(state), None).output
    assert "ONE ACTIVE POST (id=only)" in payload and "NO SELECTION" not in payload

    two = _state("заархівуй пост", posts=[{"id": "a", "post": "Tea"}, {"id": "b", "post": "Coffee"}])
    assert "NO SELECTION" in manage_context_node(FakeCtx(two), None).output


# --- 5. a writer error on the last attempt keeps an earlier post -------------------

@pytest.fixture
def _writer_config(monkeypatch):
    model_config.reset_model_configs()
    monkeypatch.setattr(
        model_config, "_model_configs",
        {WRITER_SLUG: {"provider": "anthropic", "api_name": "claude-sonnet-4-5"}},
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def _reply(length):
    return '{"text": "' + "x" * length + '", "parts": null}'


async def test_a_last_attempt_error_keeps_the_closest_earlier_post(_writer_config):
    state = _state("3 posts about tea, ~195 chars per post")
    norm = normalize_plan(state, PostPlan(
        brief="tea", length_counts="post_characters", user_char_target=195, char_target_quote="~195 chars per post"))
    replies = [_reply(400), _reply(300), _reply(380), _reply(420), RuntimeError("provider down")]
    ctx = FakeCtx(state, responses=replies)
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
    assert len(ctx.run_calls) == MAX_ATTEMPTS
    assert result["success"] is True and result["note"] == "longer than the requested length"
    kept = [v for k, v in state.items() if k.startswith("_pending_post:")]
    assert len(kept[0]["post"]) == 300


async def test_errors_on_every_attempt_still_fail(_writer_config):
    state = _state("a post about tea")
    norm = normalize_plan(state, PostPlan(brief="tea"))
    ctx = FakeCtx(state, responses=[RuntimeError("provider down")])
    result = await run_one_post(ctx, WRITER_SLUG, "BASE BRIEF", norm, 0)
    assert result == {"success": False, "reason": "the AI model failed to respond."}


# --- 6. the hand-off count ---------------------------------------------------------

async def test_the_hand_off_keeps_its_post_count():
    tool_ctx = SimpleNamespace(state={})
    await hand_off_to_writer("Пост про вибір кавомолки", tool_ctx, post_count=1)
    assert tool_ctx.state[HANDOFF_POST_COUNT_KEY] == 1


def test_one_agreed_post_writes_one_even_with_no_count_quote():
    state = _state("напиши це", **{HANDOFF_BRIEF_KEY: "Пост про вибір кавомолки для дому",
                                   HANDOFF_POST_COUNT_KEY: 1})
    norm = normalize_plan(state, PostPlan(brief="grinder", count=1, count_explicit=True))
    assert norm.total_posts == 1
    # The planner gave no count at all: the hand-off's still holds.
    norm = normalize_plan(state, PostPlan(brief="grinder"))
    assert norm.total_posts == 1


def test_a_count_quoted_this_turn_wins_and_a_stale_hand_off_count_is_ignored():
    state = _state("напиши 2 пости", **{HANDOFF_BRIEF_KEY: "Пост про кавомолки",
                                        HANDOFF_POST_COUNT_KEY: 1})
    norm = normalize_plan(state, PostPlan(brief="g", count=2, count_explicit=True,
                                          count_quote="2 пости"))
    assert norm.total_posts == 2
    # No brief this turn: an old count decides nothing.
    stale = _state("write about tea", **{HANDOFF_BRIEF_KEY: None, HANDOFF_POST_COUNT_KEY: 1})
    assert normalize_plan(stale, PostPlan(brief="tea")).total_posts == DEFAULT_COUNT
