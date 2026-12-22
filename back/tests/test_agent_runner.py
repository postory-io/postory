"""`run_agent` — the run + post-run merge engine, driven through a fake Runner.

Where a chat turn becomes money and data: the merge is the ONLY thing that persists a
generated post into session state, `billable` is the only thing deciding whether the turn
is charged, and the busy flag is the only thing keeping a concurrent inline edit from
corrupting the run. Runner, session service and shadow-DB session are faked; Redis is
`fakeredis`, so busy flag, delta queue and in-progress stores run for real.

"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import httpx
from google.adk.events import Event
from google.genai import types
from litellm import exceptions as lite

from app.agents.tools import in_progress
from app.services import agent_runner
from app.services.adk_session import _busy_key, peek_pending_deltas, queue_state_delta
from app.services.agent_runner import AgentError, run_agent
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.unit

SID, UID = "sess-runner", uuid.uuid4()
_SAME = object()


# --- doubles ----------------------------------------------------------------- #
def ev(author: str = "consultant", text: str = "hello", *, thought: bool = False, usage=None) -> Event:
    """A real ADK Event — `run_agent` relies on ADK's own `is_final_response()`."""
    parts = [types.Part(text=text, thought=thought or None)]
    return Event(author=author, usage_metadata=usage, content=types.Content(role="model", parts=parts))


class FakeRunner:
    """Yields a scripted event list; an Exception entry raises at that point."""

    def __init__(self, script, log, on_start=None):
        self.script, self.log, self.on_start = list(script), log, on_start

    async def run_async(self, **kwargs):
        self.log.append(("run_async", kwargs))
        if self.on_start:
            self.on_start()
        for item in self.script:
            if isinstance(item, Exception):
                raise item
            yield item


class FakeSessionService:
    """Returns a scripted state per `get_session` call (pre-run, then post-run)."""

    def __init__(self, states, log):
        self.states, self.log, self.calls = list(states), log, 0

    async def get_session(self, *, app_name, user_id, session_id, config=None):
        self.log.append(("get_session", session_id))
        state, self.calls = self.states[min(self.calls, len(self.states) - 1)], self.calls + 1
        return None if state is None else SimpleNamespace(state=state)


class FakeDb:
    """Stand-in for the shadow-post session `run_agent` opens via `get_db()`."""

    def __init__(self, rows=()):
        self.rows, self.deleted, self.commits, self.closed = list(rows), [], 0, 0
        self.rollbacks = 0

    def query(self, _model): return self

    def filter(self, *_a): return self

    def first(self): return self.rows.pop(0) if self.rows else None

    def delete(self, obj): self.deleted.append(obj)

    def commit(self): self.commits += 1

    def rollback(self): self.rollbacks += 1

    def close(self): self.closed += 1


def make_env(monkeypatch, *, pre_state=None, post_state=_SAME, script=(), on_start=None):
    """Patch every collaborator `run_agent` reaches for and record the call order."""
    log: list = []
    svc = FakeSessionService([pre_state, pre_state if post_state is _SAME else post_state], log)
    runner, tracked = FakeRunner(script, log, on_start), []

    # `bypass_busy_queue` is captured, not ignored: the post-run merge runs while
    # THIS run still holds the busy flag, so a merge write that forgets the flag
    # is queued behind the run's own flag and the turn's posts never land.
    direct: list[dict] = []
    picks: list[bool] = []

    async def _update(user_id, session_id, delta, *, with_events=True,
                      bypass_busy_queue=False):
        log.append(("update_state", delta))
        if bypass_busy_queue:
            direct.append(delta)

    def _get_runner(consultant_slug=None, consultant_picked=True):
        log.append(("get_runner", consultant_slug))
        picks.append(consultant_picked)
        return runner

    monkeypatch.setattr(agent_runner, "get_session_service", lambda: svc)
    monkeypatch.setattr(agent_runner, "update_session_state", _update)
    monkeypatch.setattr(agent_runner, "get_runner", _get_runner)
    # The preview-access read opens its own SessionLocal: a turn for a
    # user with no preview access, as an unread one runs (public networks only).
    monkeypatch.setattr(agent_runner, "_turn_user", lambda user_id: None)

    async def _rows_fresh():  # the model rows are the graph's; get_runner is faked here
        return None

    monkeypatch.setattr(agent_runner, "refresh_model_configs", _rows_fresh)
    monkeypatch.setattr(
        agent_runner,
        "track_generation",
        lambda *a, **kw: tracked.append(a + (kw,)),
    )
    return SimpleNamespace(log=log, svc=svc, runner=runner, tracked=tracked, direct=direct, picks=picks)


def deltas(env) -> list[dict]:
    return [v for k, v in env.log if k == "update_state"]


def patch_db(monkeypatch, db: FakeDb) -> None:  # run_agent opens its own shadow session
    monkeypatch.setattr("app.database.get_db", lambda: iter([db]))


def a_post(pid: str, **over) -> dict:
    return {"id": pid, "post": pid, "created_at": "2026-01-01T00:00:00", **over}


@pytest.fixture(autouse=True)
def _redis(fake_redis):  # busy flag, delta queue and in-progress stores share one fake
    return fake_redis


@pytest.fixture(autouse=True)
def _no_runner_singleton():
    agent_runner._runners.clear()
    yield
    agent_runner._runners.clear()


# --- AgentError.from_exception ------------------------------------- #
# Every chat model runs through LiteLLM (Claude on the Anthropic API since
# 2026-10-29, the rest on OpenRouter), so these are
# litellm's own classes — constructed exactly as litellm constructs them, not
# faked, or a signature change would leave the mapping green and broken.
LLM = "openrouter/google/gemini-3.5-flash-lite"


class _Status(Exception):
    """An upstream error litellm did not classify, carrying only a status code."""

    def __init__(self, status_code: int) -> None:
        super().__init__("unclassified")
        self.status_code = status_code


def _response(code: int) -> httpx.Response:
    """`PermissionDeniedError` is the one class whose `response` is required."""
    return httpx.Response(code, request=httpx.Request("POST", "https://openrouter.ai"))


@pytest.mark.parametrize(
    "exc,expected",
    [
        (
            lite.RateLimitError("slow down", llm_provider="openrouter", model=LLM),
            "Too many requests",
        ),
        (
            lite.ContentPolicyViolationError("blocked", llm_provider="openrouter", model=LLM),
            "safety filter",
        ),
        (
            lite.ContextWindowExceededError("too big", model=LLM, llm_provider="openrouter"),
            "too long",
        ),
        (
            lite.ServiceUnavailableError("down", llm_provider="openrouter", model=LLM),
            "temporarily unavailable",
        ),
        (
            lite.InternalServerError("boom", llm_provider="openrouter", model=LLM),
            "temporarily unavailable",
        ),
        (
            lite.Timeout("timed out", llm_provider="openrouter", model=LLM),
            "temporarily unavailable",
        ),
        (_Status(418), "418"),
    ],
    ids=["rate-limit", "policy", "context", "unavailable", "500", "timeout", "unmatched"],
)
def test_from_exception_maps_each_litellm_error_to_actionable_copy(exc, expected):
    """These strings are the user's only signal; a wrong branch tells them to retry forever."""
    assert expected in AgentError.from_exception(exc).user_message


def _anthropic(cls, error_type: str, **extra):
    """A litellm exception carrying Anthropic's JSON error body, as litellm raises it."""
    import json

    body = json.dumps({"type": "error", "error": {"type": error_type, "message": "m", **extra}})
    return cls(
        message=f"AnthropicException - {body}", llm_provider="anthropic",
        model="anthropic/claude-sonnet-5-6",
    )


@pytest.mark.parametrize(
    "exc",
    [
        # litellm 1.92 reports Anthropic's 402 as a 500 connection error.
        _anthropic(lite.APIConnectionError, "billing_error"),
        # The usage-tier monthly cap is a 429 with its own code, not a rate limit.
        _anthropic(
            lite.RateLimitError, "rate_limit_error",
            details={"error_code": "enforced_spend_limit_reached"},
        ),
    ],
    ids=["402-as-500", "tier-cap-429"],
)
def test_a_spent_anthropic_key_is_our_account_never_an_outage(exc, caplog):
    """Read the way the key chain reads it (the provider's status, error type and code): when
    every route failed and the last word was a spent key, the user is told it is
    our account, and it reaches error tracking."""
    with caplog.at_level("ERROR"):
        error = AgentError.from_exception(exc)
    message = error.user_message

    assert error.code == "service_unavailable"
    assert "provider" not in message
    assert "temporarily unavailable" not in message
    assert "Model provider account error" in caplog.text


def test_an_ordinary_anthropic_rate_limit_stays_too_many_requests():
    exc = _anthropic(lite.RateLimitError, "rate_limit_error")

    assert "Too many requests" in AgentError.from_exception(exc).user_message


def _openai_429(body):
    """litellm's RateLimitError for an OpenAI 429, chained as litellm raises it: its
    own text and ``body`` carry nothing; the SDK's error object is ``.body`` on the
    ``__context__`` (litellm's OpenAIError, then ``openai.RateLimitError``) — the
    shape probed 11-26 on a spent dev balance."""

    class _SdkError(Exception):
        status_code = 429

        def __init__(self):
            super().__init__("Error code: 429")
            self.body = body

    try:
        try:
            raise _SdkError()
        except _SdkError:
            raise lite.RateLimitError(
                message="OpenAIException - no details", llm_provider="openai",
                model="gpt-4o-mini",
            )
    except lite.RateLimitError as exc:
        return exc


def test_a_spent_openai_balance_is_our_account(caplog):
    exc = _openai_429({
        "message": "m", "type": "insufficient_quota", "param": None,
        "code": "credit_balance_exhausted",
    })
    with caplog.at_level("ERROR"):
        error = AgentError.from_exception(exc)

    assert error.code == "service_unavailable"
    assert "Model provider account error" in caplog.text


@pytest.mark.parametrize(
    "body",
    [
        None,
        {"message": "m", "type": "requests", "param": None, "code": "rate_limit_exceeded"},
        {"error": {"message": "m", "type": "tokens", "code": "rate_limit_exceeded"}},
    ],
    ids=["no-body", "requests", "wrapped-tokens"],
)
def test_an_ordinary_openai_rate_limit_stays_too_many_requests(body):
    assert AgentError.from_exception(_openai_429(body)).code == "rate_limited"


def test_an_anthropic_overload_stays_an_outage():
    exc = _anthropic(lite.InternalServerError, "overloaded_error")

    assert "temporarily unavailable" in AgentError.from_exception(exc).user_message


def test_from_exception_keeps_the_original_text_for_logs():
    """The internal message is what gets recorded on the failed agent_requests row."""
    err = AgentError.from_exception(RuntimeError("boom"))
    assert str(err) == "boom"
    assert "Something went wrong" in err.user_message


# --- event classification ------------------------------------------ #
async def test_run_agent_returns_the_final_text_of_a_user_facing_event(monkeypatch):
    make_env(monkeypatch, pre_state={}, script=[ev(text="Here is your post")])
    result = await run_agent(SID, UID, "hi")
    assert result["response"] == "Here is your post"
    assert [e.get("content") for e in result["events"]] == ["Here is your post"]


async def test_run_agent_uses_task_id_as_busy_token_when_provided(monkeypatch, fake_redis):
    busy_during_run = []
    make_env(
        monkeypatch, pre_state={}, script=[ev(text="done")],
        on_start=lambda: busy_during_run.append(fake_redis.get(_busy_key(SID))),
    )

    await run_agent(SID, UID, "hi", run_token="celery-task-id")

    assert busy_during_run == ["celery-task-id"]
    assert fake_redis.get(_busy_key(SID)) is None


@pytest.mark.parametrize(
    "author,text,chip",
    [("writer_sonnet", '{"post":"x"}', "writer_sonnet"), ("postory_root", "[progress:web_search]", "web_search")],
)
async def test_run_agent_never_answers_with_graph_plumbing(monkeypatch, author, text, chip):
    """Writer JSON and `[progress:x]` sentinels become chips; as the answer they would
    reach the user as raw JSON or gibberish."""
    make_env(monkeypatch, pre_state={}, script=[ev(author=author, text=text)])
    result = await run_agent(SID, UID, "hi")
    assert result["response"] is None
    assert result["events"][0]["tool_calls"] == [chip]
    assert "content" not in result["events"][0]


async def test_run_agent_tracks_google_usage_once_per_event(monkeypatch):
    """Chat model spend is only visible in product analytics through this call."""
    usage = types.GenerateContentResponseUsageMetadata(prompt_token_count=3, candidates_token_count=4)
    env = make_env(monkeypatch, pre_state={}, script=[ev(usage=usage)])
    await run_agent(SID, UID, "hi")
    assert len(env.tracked) == 1
    # The slug is what splits the product analytics spend by model. It travels as a kwarg,
    # so a fake that only captured *args hid the day it was added. The latency
    # rides on the event (`RetryingLiteLlm`'s stamp), never a runner-side clock.
    assert "selected_model_slug" in env.tracked[0][3]


# --- pre-run + lifecycle ------------------------------------------- #
async def test_run_agent_clears_the_pending_update_flag_before_the_stream(monkeypatch):
    """A stale flag makes the graph re-apply the previous turn's edit."""
    env = make_env(monkeypatch, pre_state={"_has_pending_update": True}, post_state={}, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert [k for k, _ in env.log][:4] == ["get_session", "update_state", "get_runner", "run_async"]
    assert deltas(env)[0] == {"_has_pending_update": False}


async def test_run_agent_builds_the_runner_with_the_normalized_model_slug(monkeypatch):
    """State can still hold a versioned slug; the consultant lookup only knows families."""
    env = make_env(monkeypatch, pre_state={"models": {"slug": "grok-4-5"}}, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert ("get_runner", "grok") in env.log


@pytest.mark.parametrize("models, picked", [
    ({"slug": "sonnet", "name": "Sonnet"}, False),
    ({"slug": "sonnet", "name": "Sonnet", "picked": False}, False),
    ({"slug": "sonnet", "name": "Sonnet", "picked": True}, True),
])
async def test_run_agent_runs_the_consultant_as_picked_only_on_a_picker_choice(monkeypatch, models, picked):
    """The composer's untouched default is the session model but no pick, so
    with the keys spent the Post assistant twins to Luna."""
    env = make_env(monkeypatch, pre_state={"models": models}, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert ("get_runner", "sonnet") in env.log and env.picks == [picked]


async def test_run_agent_holds_the_busy_flag_only_for_the_stream(monkeypatch, fake_redis):
    """The flag is what makes an inline edit queue instead of appending mid-run."""
    seen: dict = {}
    make_env(monkeypatch, pre_state={}, script=[ev()],
             on_start=lambda: seen.update(busy=fake_redis.exists(_busy_key(SID))))
    await run_agent(SID, UID, "hi")
    assert seen["busy"] == 1
    assert fake_redis.exists(_busy_key(SID)) == 0


async def test_run_agent_releases_the_busy_flag_when_the_run_explodes(monkeypatch, fake_redis):
    """A leaked busy flag freezes every inline write on the session for 900s."""
    make_env(monkeypatch, pre_state={}, script=[ValueError("boom")])
    with pytest.raises(AgentError):
        await run_agent(SID, UID, "hi")

    assert fake_redis.exists(_busy_key(SID)) == 0


async def test_run_agent_hands_the_progress_stores_to_the_rescue_when_the_run_explodes(monkeypatch):
    """Clearing them here IS the data loss: until the merge runs, the stores
    hold the only copy of every finished draft, so a run that never reached the
    merge must leave them for the turn's rescue to drain. Their 900s TTL
    bounds the leak if the rescue never gets to run."""
    in_progress.add_in_progress_post(SID, {"id": "p1"})
    in_progress.add_in_progress_update(SID, {"post_id": "p1", "content": "x"})
    in_progress.add_in_progress_archived_ids(SID, ["p2"])
    make_env(monkeypatch, pre_state={}, script=[ValueError("boom")])
    with pytest.raises(AgentError):
        await run_agent(SID, UID, "hi")

    assert [p["id"] for p in in_progress.get_in_progress_posts(SID)] == ["p1"]
    assert in_progress.get_in_progress_updates(SID) == [{"post_id": "p1", "content": "x"}]
    assert in_progress.get_in_progress_archived_ids(SID) == {"p2"}


async def test_run_agent_clears_the_progress_stores_once_the_merge_completed(monkeypatch):
    """The mirror only exists to bridge the run; keeping it after a successful
    merge double-shows every post in the polled session view."""
    in_progress.add_in_progress_post(SID, {"id": "p1"})
    in_progress.add_in_progress_archived_ids(SID, ["p2"])
    make_env(monkeypatch, pre_state={}, post_state={"posts": []}, script=[ev()])
    await run_agent(SID, UID, "hi")

    assert in_progress.get_in_progress_posts(SID) == []
    assert in_progress.get_in_progress_archived_ids(SID) == set()


async def test_run_agent_reraises_an_agent_error_unchanged(monkeypatch):
    """Re-wrapping would replace the graph's specific copy with the generic fallback."""
    boom = AgentError("internal detail", "friendly")
    make_env(monkeypatch, pre_state={}, script=[boom])
    with pytest.raises(AgentError) as exc:
        await run_agent(SID, UID, "hi")
    assert exc.value is boom


async def test_run_agent_applies_queued_deltas_before_reading_the_final_state(monkeypatch):
    """Applied after the merge reads state, they overwrite merged posts with pre-run data."""
    queue_state_delta(SID, {"a": 1, "b": 1})
    queue_state_delta(SID, {"b": 2})
    env = make_env(monkeypatch, pre_state={}, post_state={}, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert [k for k, _ in env.log] == ["get_session", "get_runner", "run_async", "update_state", "get_session"]
    assert deltas(env) == [{"a": 1, "b": 2}]


async def test_run_agent_keeps_queued_edit_through_failed_write_then_acknowledges(monkeypatch):
    queue_state_delta(SID, {"selected_post_id": "edited"})
    env = make_env(monkeypatch, pre_state={}, post_state={}, script=[ev()])
    original = agent_runner.update_session_state
    attempts = 0

    async def flaky(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            assert peek_pending_deltas(SID) == [{"selected_post_id": "edited"}]
            raise RuntimeError("db unavailable")
        return await original(*args, **kwargs)

    monkeypatch.setattr(agent_runner, "update_session_state", flaky)
    await run_agent(SID, UID, "hi")

    assert attempts == 2
    assert deltas(env) == [{"selected_post_id": "edited"}]
    assert peek_pending_deltas(SID) == []


async def test_run_agent_terminal_flush_failure_drops_stale_snapshot_before_idle(monkeypatch, fake_redis):
    queue_state_delta(SID, {"posts": [a_post("manual-edit")]})
    make_env(monkeypatch, pre_state={}, post_state={}, script=[ev()])

    async def failed_write(*_args, **_kwargs):
        assert peek_pending_deltas(SID)
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(agent_runner, "update_session_state", failed_write)
    with pytest.raises(RuntimeError, match="db unavailable"):
        await run_agent(SID, UID, "hi")

    assert peek_pending_deltas(SID) == []
    assert fake_redis.get(_busy_key(SID)) is None


# --- post-run merge: pending posts, selection, updates ------------- #
async def test_run_agent_merges_pending_posts_in_sorted_key_order(monkeypatch):
    """Losing this merge loses the turn's entire output while still billing for it."""
    post_state = {
        "posts": [a_post("p0")],
        "_pending_post:b": a_post("pb", created_at="2026-01-02T00:00:00"),
        "_pending_post:a": a_post("pa"),
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert [p["id"] for p in delta["posts"]] == ["p0", "pa", "pb"]
    assert delta["_pending_post:a"] is None and delta["_pending_post:b"] is None
    assert delta["_pending_post_count"] == 0


async def test_run_agent_merges_batch_in_planned_order_not_uuid_order(monkeypatch):
    post_state = {
        "posts": [a_post("existing")],
        "_pending_post:a": a_post("third", planned_ordinal=2),
        "_pending_post:b": a_post("first", planned_ordinal=0),
        "_pending_post:c": a_post("second", planned_ordinal=1),
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])

    await run_agent(SID, UID, "hi")

    assert [p["id"] for p in deltas(env)[-1]["posts"]] == [
        "existing", "first", "second", "third",
    ]


async def test_run_agent_ignores_an_already_cleared_pending_slot(monkeypatch):
    """A `None` slot is a merged post, not a post — appending it corrupts `posts`."""
    post_state = {"posts": [], "_pending_post:a": a_post("pa"), "_pending_post:x": None}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert [p["id"] for p in delta["posts"]] == ["pa"]
    assert "_pending_post:x" not in delta


async def test_run_agent_promotes_the_replacement_when_selection_was_archived(monkeypatch):
    """`archive_all_posts` + regenerate clears the selection; nothing else restores it. Only a single
    replacement takes the slot: several new posts are new, none selected."""
    post_state = {
        "posts": [],
        "_selection_replace_pending": True,
        "_pending_post:b": a_post("new", created_at="2026-02-01T00:00:00"),
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert delta["selected_post_id"] == "new"
    assert delta["_selection_replace_pending"] is False


async def test_run_agent_selects_none_of_several_replacements(monkeypatch):
    """A recreate that wrote two posts in place of the selected one leaves none selected."""
    post_state = {
        "posts": [],
        "_selection_replace_pending": True,
        "_pending_post:a": a_post("old", created_at="2026-01-01T00:00:00"),
        "_pending_post:b": a_post("new", created_at="2026-02-01T00:00:00"),
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert "selected_post_id" not in delta
    assert delta["_selection_replace_pending"] is False


async def test_run_agent_clears_a_one_post_boards_hidden_selection_when_the_board_grows(monkeypatch):
    """One post shows no checkbox, so its selection is hidden; two new posts beside it end it."""
    pre_state = {"posts": [a_post("p1")], "selected_post_id": "p1"}
    post_state = {
        "posts": [a_post("p1")], "selected_post_id": "p1",
        "_pending_post:a": a_post("pa"), "_pending_post:b": a_post("pb"),
    }
    env = make_env(monkeypatch, pre_state=pre_state, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert delta["selected_post_id"] is None
    assert delta["selected_post_ids"] == []


async def test_run_agent_resets_the_selection_flag_even_with_nothing_to_promote(monkeypatch):
    """A sticky flag would hijack the *next* turn's first post as the selection."""
    post_state = {"posts": [], "_selection_replace_pending": True}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert deltas(env)[-1] == {"_selection_replace_pending": False}


async def test_run_agent_archives_the_previous_version_when_merging_an_update(monkeypatch):
    """Edit history is the user's only undo; the archived copy must be complete."""
    post_state = {
        "posts": [a_post("p1", post="old", parts=["o1", "o2"], is_thread=True, model="sonnet")],
        "_pending_update:u1": {"post_id": "p1", "content": "new", "updated_at": "2026-02-02T00:00:00"},
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    merged = delta["posts"][0]
    assert (merged["id"], merged["post"], merged["updated_at"]) == ("p1", "new", "2026-02-02T00:00:00")
    archived = delta["archived_posts"][0]
    assert archived["original_post_id"] == "p1" and archived["id"] != "p1"
    assert (archived["post"], archived["parts"], archived["is_thread"]) == ("old", ["o1", "o2"], True)
    assert delta["_pending_update:u1"] is None


async def test_run_agent_persists_a_new_explicit_post_limit(monkeypatch):
    post_state = {
        "posts": [a_post("p1", post="old", requested_char_limit=300)],
        "_pending_update:u1": {
            "post_id": "p1", "content": "new", "requested_char_limit": 400,
        },
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])

    await run_agent(SID, UID, "hi")

    delta = deltas(env)[-1]
    assert delta["posts"][0]["requested_char_limit"] == 400


async def test_run_agent_persists_new_named_edit_platform(monkeypatch):
    post_state = {
        "posts": [a_post("p1", post="old")],
        "_pending_update:u1": {"post_id": "p1", "content": "new", "content_platform": "bluesky"},
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert deltas(env)[-1]["posts"][0]["content_platform"] == "bluesky"


@pytest.mark.parametrize("parts,is_thread", [(["a", "b", "c"], True), (["a"], False)])
async def test_run_agent_recomputes_the_thread_flag_from_merged_parts(monkeypatch, parts, is_thread):
    """`is_thread` decides single-post vs multi-part publishing on X/Threads."""
    post_state = {
        "posts": [a_post("p1", parts=["old"], is_thread=False)],
        "_pending_update:u1": {"post_id": "p1", "content": parts[0], "parts": parts},
    }
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    merged = deltas(env)[-1]["posts"][0]
    assert merged["parts"] == (parts if is_thread else None) and merged["is_thread"] is is_thread


async def test_run_agent_drops_an_update_targeting_a_missing_post(monkeypatch):
    """Documents the current data-drop path: the key is cleared, the edit is lost."""
    post_state = {"posts": [a_post("p1")], "_pending_update:u1": {"post_id": "ghost", "content": "new"}}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    assert delta["_pending_update:u1"] is None
    assert [p["post"] for p in delta["posts"]] == ["p1"]
    assert delta["archived_posts"] == []


async def test_run_agent_does_not_rewrite_posts_when_nothing_was_pending(monkeypatch):
    """Rewriting `posts` needlessly would clobber a concurrent inline edit."""
    env = make_env(monkeypatch, pre_state={"posts": [a_post("p1")]}, post_state={"posts": [a_post("p1")]},
                   script=[ev()])
    await run_agent(SID, UID, "hi")
    assert deltas(env) == []


# --- shadow-post fan-out ------------------------------------------- #
async def test_run_agent_rehomes_thread_text_onto_the_shadow_post(monkeypatch):
    """The shadow Post is what schedule/publish reads — thread tools only touch state."""
    calls: list = []
    monkeypatch.setattr("app.services.posts.sync_shadow_thread_text", lambda *a, **kw: calls.append(a))
    db = FakeDb(rows=[SimpleNamespace(id=uuid.uuid4())])
    patch_db(monkeypatch, db)
    p1 = a_post("p1", parts=["a", "b"], db_post_id=str(uuid.uuid4()))
    post_state = {"posts": [p1], "_thread_shadow_sync": ["p1"]}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert len(calls) == 1 and calls[0][2] == ["a", "b"] and calls[0][3] == UID
    assert db.commits == 1 and db.closed == 1
    assert deltas(env)[-1] == {"_thread_shadow_sync": []}


async def test_run_agent_syncs_a_thread_the_update_merge_just_created(monkeypatch):
    """update_post never writes `_thread_shadow_sync`; the merge has to add it itself."""
    calls: list = []
    monkeypatch.setattr("app.services.posts.sync_shadow_thread_text", lambda *a, **kw: calls.append(a))
    patch_db(monkeypatch, FakeDb(rows=[SimpleNamespace(id=uuid.uuid4())]))
    post_state = {
        "posts": [a_post("p1", db_post_id=str(uuid.uuid4()))],
        "_pending_update:u1": {"post_id": "p1", "content": "a", "parts": ["a", "b"]},
    }
    make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    assert len(calls) == 1 and calls[0][2] == ["a", "b"]


async def test_run_agent_survives_a_failing_shadow_sync(monkeypatch):
    """A broken shadow must not lose the merged posts or wedge the key forever."""
    calls: list = []

    def _boom(*a, **kw):
        calls.append(a)
        raise RuntimeError("db gone")

    monkeypatch.setattr("app.services.posts.sync_shadow_thread_text", _boom)
    patch_db(monkeypatch, FakeDb(rows=[SimpleNamespace(id=uuid.uuid4())]))
    p1 = a_post("p1", parts=["a", "b"], db_post_id=str(uuid.uuid4()))
    post_state = {"posts": [p1], "_thread_shadow_sync": ["p1"]}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    result = await run_agent(SID, UID, "hi")
    assert len(calls) == 1 and result["billable"] is True
    assert deltas(env)[-1] == {"_thread_shadow_sync": []}


# --- billing contract ---------------------------------------------- #
@pytest.mark.parametrize(
    "post_state,apis,enriched",
    [
        ({"external_apis": ["web_search", "web_search", "youtube"]}, ["web_search", "youtube"], True),
        ({}, [], False),
        ({"external_apis": []}, [], False),
    ],
)
async def test_run_agent_dedupes_external_apis_and_flags_enrichment(monkeypatch, post_state, apis, enriched):
    """`enriched` carries the API add-on cost; a duplicate would inflate the breakdown."""
    make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    result = await run_agent(SID, UID, "hi")
    assert result["external_apis"] == apis and result["enriched"] is enriched


@pytest.mark.parametrize(
    "post_state,billable", [({"_noop": True}, False), ({}, True), ({"_noop": False}, True)]
)
async def test_run_agent_bills_only_a_run_that_did_real_work(monkeypatch, post_state, billable):
    """A guard run that only says "connect an account" must not spend a generation."""
    make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    assert (await run_agent(SID, UID, "hi"))["billable"] is billable


@pytest.mark.parametrize("noop", [True, False])
async def test_a_generation_that_saved_nothing_bills_nothing_and_tells_what_it_did(monkeypatch, noop):
    """Its end reads the parts as work done (``post_generations.finish``), never as a price."""
    from app.services import generation_scope, post_generation_receipts

    monkeypatch.setattr(post_generation_receipts, "saved_any", lambda _id: False)
    monkeypatch.setattr(post_generation_receipts, "made", lambda _id: {})
    state = {"_noop": noop, "_turn_charges": {"search:1": {"part": "web_search"}}}
    make_env(monkeypatch, pre_state={}, post_state=state, script=[ev()])
    with generation_scope.bound(uuid.uuid4()):
        result = await run_agent(SID, UID, "hi")
    assert (result["billable"], result["parts"]) == (False, {"web_search": 1})


async def test_run_agent_returns_safe_defaults_when_the_final_state_vanishes(monkeypatch):
    """A session deleted mid-run must not 500 the task or leak the in-progress stores."""
    in_progress.add_in_progress_post(SID, {"id": "p1"})
    make_env(monkeypatch, pre_state={}, post_state=None, script=[ev(text="done")])
    result = await run_agent(SID, UID, "hi")
    assert result["response"] == "done"
    assert (result["enriched"], result["billable"]) == (False, True)
    assert in_progress.get_in_progress_posts(SID) == []


# --- runner and graph caches ------------------------------ #
@pytest.fixture()
def graph_cache(monkeypatch):
    """Stubbed graph builds, Runners and session services; the model rows a dict the
    test changes, read as the real loader reads them (a generation per row set). Every
    build, Runner and service is recorded."""
    import hashlib
    import json
    import time

    from app.agents import model_config
    from app.services import agent_runner_cache

    env = SimpleNamespace(built=[], services=[], rows={"sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": "medium"}}, reads=0, fail=False)

    def _build(consultant_slug=None, consultant_picked=True):
        env.built.append(consultant_slug if consultant_picked else (consultant_slug, "unpicked"))
        return SimpleNamespace(slug=consultant_slug, n=len(env.built))

    def _service():
        env.services.append(object())
        return env.services[-1]

    def _load():
        env.reads += 1
        model_config._loaded_at = time.monotonic()
        if env.fail:
            return  # the real loader logs and keeps the rows it had
        configs = {k: dict(v) for k, v in env.rows.items()}
        model_config._model_configs = configs
        model_config._configs_generation = hashlib.sha1(json.dumps(configs, sort_keys=True).encode()).hexdigest()
        model_config._configs_loaded = True

    monkeypatch.setattr("app.agents.graph.build_root_workflow", _build)
    monkeypatch.setattr(agent_runner_cache, "Runner", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(agent_runner_cache, "get_session_service", _service)
    monkeypatch.setattr(model_config, "_load_configs_from_db", _load)
    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    monkeypatch.setattr(model_config, "_configs_generation", None)
    agent_runner.reset_graphs()
    yield env
    agent_runner.reset_graphs()


def _ttl_passes():
    """The rows are re-read, as a turn's ``refresh_model_configs`` does past the TTL."""
    from app.agents import model_config

    model_config._loaded_at = -1e9
    model_config._ensure_configs()


def test_get_runner_keeps_one_runner_per_consultant_slug(graph_cache):
    """Bug #6, fixed: the cached Runner kept the FIRST session's consultant model, so
    an in-process caller with several sessions ran a sonnet
    scenario on another scenario's chatgpt. Each slug has its own Runner and graph."""
    grok = agent_runner.get_runner(consultant_slug="grok")
    opus = agent_runner.get_runner(consultant_slug="opus")
    assert opus is not grok and opus.agent.slug == "opus" and grok.agent.slug == "grok"
    assert agent_runner.get_runner(consultant_slug="grok") is grok
    assert graph_cache.built == ["grok", "opus"]


def test_a_picked_and_a_default_consultant_model_get_their_own_graph(graph_cache):
    """The same slug picked and left at the composer's default build two
    consultants (Claude twin vs Luna twin once the keys are spent)."""
    picked = agent_runner.get_runner(consultant_slug="sonnet", consultant_picked=True)
    default = agent_runner.get_runner(consultant_slug="sonnet", consultant_picked=False)
    assert picked is not default
    assert graph_cache.built == ["sonnet", ("sonnet", "unpicked")]


def test_a_later_turn_keeps_the_runner_and_graph_while_the_rows_are_unchanged(graph_cache):
    """The turn worker runs one loop and one session service for its life, so a
    Runner outlives its turn; the rows re-read past the TTL change nothing."""
    first = agent_runner.get_runner(consultant_slug="sonnet")
    _ttl_passes()
    assert agent_runner.get_runner(consultant_slug="sonnet") is first
    assert graph_cache.built == ["sonnet"] and len(graph_cache.services) == 1
    assert graph_cache.reads == 2


def test_a_disabled_model_leaves_the_cached_runner_within_the_ttl(graph_cache):
    """An admin disabling or changing a row reaches the next turn after the TTL: every
    Runner and graph built from the old rows is dropped."""
    before = agent_runner.get_runner(consultant_slug="sonnet")
    grok = agent_runner.get_runner(consultant_slug="grok")

    graph_cache.rows["sonnet"]["api_name"] = "claude-sonnet-5.7"
    assert agent_runner.get_runner(consultant_slug="sonnet") is before  # not re-read yet
    _ttl_passes()
    after = agent_runner.get_runner(consultant_slug="sonnet")
    assert after is not before and after.agent is not before.agent
    assert graph_cache.built == ["sonnet", "grok", "sonnet"]

    graph_cache.rows.pop("sonnet")  # disabled: the enabled set no longer has it
    _ttl_passes()
    assert agent_runner.get_runner(consultant_slug="grok") is not grok
    assert graph_cache.built == ["sonnet", "grok", "sonnet", "grok"]


def test_unreadable_model_rows_build_a_graph_that_is_not_kept(graph_cache):
    """A cold cache that cannot be read builds as before (the fallback models) and keeps
    nothing; a failed re-read later keeps the rows, Runner and graph it had."""
    graph_cache.fail = True
    cold = agent_runner.get_runner(consultant_slug="sonnet").agent
    graph_cache.fail = False
    agent_runner.reset_runner()
    kept = agent_runner.get_runner(consultant_slug="sonnet")
    assert kept.agent is not cold
    graph_cache.fail = True
    _ttl_passes()
    assert agent_runner.get_runner(consultant_slug="sonnet") is kept
    assert graph_cache.built == ["sonnet", "sonnet"]


async def test_the_post_run_merge_writes_through_this_runs_busy_flag(monkeypatch):
    """The merge is the flag's owner finishing its turn, not a competing writer.

    The flag is held across the merge on purpose — an inline config or post edit
    landing mid-merge would otherwise be overwritten by the run's pre-merge
    snapshot of `posts`. But that only works if the run's OWN writes bypass the
    queue. Without the bypass the merge queued itself: `posts` was never written,
    three finished drafts stayed staged in `_pending_post:*`, and the next turn's
    edit failed with "post <uuid> not found" against an id the user never saw.
    """
    post_state = {"posts": [], "_pending_post:a": a_post("pa")}
    env = make_env(monkeypatch, pre_state={}, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")

    merge = deltas(env)[-1]
    assert [p["id"] for p in merge["posts"]] == ["pa"]
    assert merge in env.direct, "the merge write must bypass this run's own busy queue"


# --- the model that answered ------------------------------ #
@pytest.fixture()
def catalogue(monkeypatch):
    """The enabled rows `model_config` holds: Sonnet (Claude), ChatGPT, GPT-6 Luna."""
    from app.agents import model_config

    rows = {
        "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": "medium", "name": "Claude Sonnet 5.6"},
        "chatgpt": {"provider": "openai", "api_name": "gpt-6.2-sol", "reasoning_effort": "medium", "name": "ChatGPT 6.2"},
        "luna": {"provider": "openai", "api_name": "gpt-6-luna", "reasoning_effort": "medium", "name": "GPT-6 Luna"},
    }
    monkeypatch.setattr(model_config, "_model_configs", rows)
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    return rows


def routed(author: str, route: str) -> Event:
    event = ev(author)
    event.custom_metadata = {"llm_route": route}
    return event


SONNET = {"slug": "sonnet", "name": "Claude Sonnet 5.6"}


@pytest.mark.parametrize("author", ["writer_sonnet"])
async def test_a_turn_answered_on_the_luna_twin_names_luna(monkeypatch, catalogue, author):
    """Unpicked Sonnet started with the keys looking fine, they refused mid-turn and
    the twin answered: the session (the chip) now names GPT-6 Luna."""
    env = make_env(monkeypatch, pre_state={"models": SONNET}, script=[
        routed(author, "anthropic/claude-sonnet-5-6"),
        routed(author, "openrouter/openai/gpt-6-luna"),
    ])
    await run_agent(SID, UID, "hi")
    assert {"slug": "luna", "name": "GPT-6 Luna", "picked": False} in [d.get("models") for d in env.direct]


async def test_the_same_model_through_openrouter_changes_nothing(monkeypatch, catalogue):
    """A picked Sonnet runs as Claude via OpenRouter once the keys are spent: same model."""
    env = make_env(monkeypatch, pre_state={"models": {**SONNET, "picked": True}}, script=[
        routed("consultant", "openrouter/anthropic/claude-sonnet-5.6"),
    ])
    await run_agent(SID, UID, "hi")
    assert all("models" not in d for d in deltas(env))


async def test_a_failover_backup_is_named(monkeypatch, catalogue):
    env = make_env(monkeypatch, pre_state={"models": {**SONNET, "picked": True}}, script=[
        routed("writer_sonnet", "openrouter/openai/gpt-6.2-sol"),
    ])
    await run_agent(SID, UID, "hi")
    assert {"slug": "chatgpt", "name": "ChatGPT 6.2", "picked": False} in [d.get("models") for d in env.direct]


@pytest.mark.parametrize("author", ["intent_router", "studio_reply", "writer_chatgpt", "consultant"])
async def test_system_agents_routes_are_not_the_chat_model(monkeypatch, catalogue, author):
    """Routers, planners and studio_reply run system models by design; the consultant
    runs on the chat's agent model, not the session's (constants.CHAT_AGENT_MODEL)."""
    env = make_env(monkeypatch, pre_state={"models": SONNET}, script=[
        routed(author, "openrouter/openai/gpt-6-luna"),
    ])
    await run_agent(SID, UID, "hi")
    assert all("models" not in d for d in deltas(env))


async def test_an_unmappable_route_keeps_the_session_model(monkeypatch, catalogue, caplog):
    env = make_env(monkeypatch, pre_state={"models": SONNET}, script=[
        routed("writer_sonnet", "openrouter/x-ai/grok-9"),
    ])
    await run_agent(SID, UID, "hi")
    assert all("models" not in d for d in deltas(env))
    assert "maps to no enabled model" in caplog.text


async def test_run_agent_records_what_the_turn_changed_for_undo(monkeypatch):
    """"undo" takes back the last change — the merge records the posts the turn added
    and the history entry holding each edited post's text from before (tools/post_undo)."""
    pre_state = {"posts": [a_post("p1")], "archived_posts": []}
    post_state = {
        "posts": [a_post("p1")],
        "archived_posts": [],
        "_pending_update:u1": {"post_id": "p1", "content": "new"},
        "_pending_post:t1": a_post("t1"),
    }
    env = make_env(monkeypatch, pre_state=pre_state, post_state=post_state, script=[ev()])
    await run_agent(SID, UID, "hi")
    delta = deltas(env)[-1]
    version = delta["archived_posts"][0]
    assert version["original_post_id"] == "p1" and "per_connection_settings" in version
    assert delta["_last_change"] == {"added": ["t1"], "edited": [{"post_id": "p1", "version_id": version["id"]}],
                                     "removed": []}


@pytest.mark.parametrize('saved_task', [None, 'old', 'current'])
async def test_off_merge_retains_only_matching_billing_without_new_checkpoint_reads(monkeypatch, saved_task):
    from app.services.llm import local_ai
    from app.services import turn_subscription

    monkeypatch.setattr(local_ai, 'provider', lambda: None)
    state = {'_turn': {'task_id': 'current'}, 'models': {'slug': 'sonnet'}}
    facts = {'task_id': saved_task, 'model_slug': 'codex-subscription', 'chat_provider': 'codex',
             'calls': {'opaque': 1}}
    if saved_task is not None:
        state[turn_subscription.BILLING_KEY] = facts
    reads = []
    def checkpoint(*args):
        reads.append(args)
        if saved_task != 'current':
            raise AssertionError('off-mode new work must not read a subscription checkpoint')
        return None
    monkeypatch.setattr(turn_subscription, 'read_checkpoint', checkpoint)
    env = make_env(monkeypatch, pre_state=state, script=[ev(text='done')])
    await run_agent(SID, UID, 'hi')
    saved = [delta[turn_subscription.BILLING_KEY] for delta in deltas(env)
             if turn_subscription.BILLING_KEY in delta]
    assert saved == ([facts] if saved_task == 'current' else [])
    assert bool(reads) == (saved_task == 'current')
