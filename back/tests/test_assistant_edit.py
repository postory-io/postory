"""`POST /api/assistant/edit` — the second money path.

The post assistant is the only feature that spends credits *outside* the chat task,
and it meters itself in a separate table on purpose: an ``assistant_requests`` row costs
``CREDIT_COST_POST_ASSISTANT`` and must never be counted as a chat generation.
Everything here is written against that separation, against the "one metered request no
matter what" contract of the one-call cut-to-N, and against the tenant
boundary on the bio it injects into the prompt.

Only the OpenRouter client is faked. The route, the schema validation, the credit gate
and both request tables are real.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.plans import CREDIT_COST_CHAT, CREDIT_COST_POST_ASSISTANT
from app.services.llm import OpenRouterError
from tests.factories import auth_headers, make_user, make_x_connection
from tests.factories.credits import make_credit_purchase
from tests.support.concurrency import RACE_MARKS
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration

URL = "/api/assistant/edit"
MODEL = "claude-haiku-5-5"

#: The race below seeds usage against a grant sized so that exactly one edit's
#: worth of ledger headroom remains. Derived from the cost registry, never
#: restated: a stale literal doesn't fail loudly — it silently starts the race
#: already over the cap and asserts against [429, 429].
RACE_SEED_CHATS = 10
RACE_FUND = RACE_SEED_CHATS * CREDIT_COST_CHAT + 2 * CREDIT_COST_POST_ASSISTANT

ASSISTANT_TARGETS = ("app.services.post_format.get_llm_client",)



@pytest.fixture()
def user(db):
    """A FUNDED account, overriding the empty-ledger default.

    Post-sunset the plan allowance is 0, so an unfunded account is refused on
    the credit gate before the assistant is ever reached — every test here
    would 429 instead of exercising the thing it is about. The out-of-credits
    wall is tested below with a bare account.
    """
    user = make_user(db)
    make_credit_purchase(db, user)
    return user

@pytest.fixture()
def llm(monkeypatch):
    """The fake OpenRouter client the route will get, unscripted."""
    return install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(), targets=ASSISTANT_TARGETS
    )


def _body(**overrides) -> dict:
    payload = {"post_text": "i has a typo", "instruction": "fix grammar"}
    payload.update(overrides)
    return payload


def _assistant_rows(db, user) -> list[AssistantRequest]:
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


# --------------------------------------------------------------------------- #
# happy path, gate, LLM failure
# --------------------------------------------------------------------------- #
def test_edit_returns_the_rewrite_and_meters_it_separately_from_chat(db, user, as_user, client, llm):
    """One edit = one ``assistant_requests`` row and ZERO ``agent_requests`` rows.

    The two tables are what keep the cheaper assistant edit from being counted
    as a full chat generation; a row landing in the wrong one is a silent
    overcharge.
    """
    llm.queue({"reply": "Fixed", "new_post_text": "clean"})

    response = client.post(URL, json=_body(), headers=as_user)

    assert response.status_code == 200
    assert response.json() == {"reply": "Fixed", "new_post_text": "clean", "new_parts": None, "part_sources": [], "part_limit": None, "parts_over_limit": [], "needs_chat": False}

    rows = _assistant_rows(db, user)
    assert len(rows) == 1
    assert rows[0].status == "success"
    assert rows[0].model == MODEL
    assert db.query(AgentRequest).filter(AgentRequest.user_id == user.id).count() == 0


def test_llm_failure_returns_502_and_records_a_truncated_failed_row(db, user, as_user, client, monkeypatch):
    """A provider outage must be visible in the meter but not billed.

    ``status="failed"`` keeps it out of ``count_assistant_this_period``; the 500-char
    truncation is what stops a multi-kilobyte provider payload from being written into
    every row of the metering table.
    """
    long_error = "upstream exploded: " + ("x" * 2000)
    install_fake_openrouter(
        monkeypatch,
        FakeOpenRouterClient(raises=OpenRouterError(long_error)),
        targets=ASSISTANT_TARGETS,
    )

    response = client.post(URL, json=_body(), headers=as_user)

    assert response.status_code == 502
    assert response.json()["detail"] == "The assistant is unavailable right now. Please try again."

    rows = _assistant_rows(db, user)
    assert len(rows) == 1
    assert rows[0].status == "failed"
    assert len(rows[0].error_message) == 500


def test_a_local_subscriptions_refusal_returns_its_own_line_and_bills_nothing(db, user, as_user, client, monkeypatch):
    """On a local Claude or Codex subscription, a refusal (its limit, logged out, the
    bridge down) is the subscription's own line in a 503, never the generic outage; nothing billed."""
    from app.services.llm.local_ai import SubscriptionError

    install_fake_openrouter(
        monkeypatch,
        FakeOpenRouterClient(raises=SubscriptionError("codex", "unavailable", detail="ConnectError")),
        targets=ASSISTANT_TARGETS,
    )

    response = client.post(URL, json=_body(), headers=as_user)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "The local AI service isn't running. Start it with `docker compose -f local_ai/compose.yml up -d`, "
                  "then send again.",
        "code": "local_subscription_refused", "provider": "codex", "state": "unavailable",
    }
    assert [row.status for row in _assistant_rows(db, user)] == ["failed"]


# --------------------------------------------------------------------------- #
# bio injection and its tenant boundary
# --------------------------------------------------------------------------- #
def test_own_connection_bio_is_injected_as_author_context(db, user, as_user, client, llm):
    """The selected account's bio is what makes an edit sound like the author."""
    connection = make_x_connection(db, user, bio="Founder of a tiny bootstrapped SaaS.")
    llm.queue({"reply": "ok", "new_post_text": "done"})

    response = client.post(
        URL, json=_body(social_connection_id=str(connection.id)), headers=as_user
    )

    assert response.status_code == 200
    assert "Founder of a tiny bootstrapped SaaS." in llm.last_prompt


def test_another_users_connection_never_leaks_its_bio_into_the_prompt(
    db, user, as_user, second_user, client, llm
):
    """A guessed connection id must not turn the assistant into a bio oracle.

    The route filters by ``user_id`` and silently ignores a miss, so the request still
    succeeds — the assertion that matters is that B's bio is nowhere in the prompt.
    """
    foreign = make_x_connection(db, second_user, bio="SECRET-COMPETITOR-POSITIONING")
    llm.queue({"reply": "ok", "new_post_text": "done"})

    response = client.post(
        URL, json=_body(social_connection_id=str(foreign.id)), headers=as_user
    )

    assert response.status_code == 200
    assert "SECRET-COMPETITOR-POSITIONING" not in llm.last_prompt


# --------------------------------------------------------------------------- #
# "Cut to N": one call, three versions, the fitting one picked in code
# --------------------------------------------------------------------------- #
def _cut(*candidates: str, reply: str = "Cut") -> dict:
    return {"reply": reply, "candidates": list(candidates)}


def test_cut_to_n_is_one_call_and_picks_the_longest_version_that_fits(db, user, as_user, client, llm):
    """One call (a one-shot action) and one billed request; of the versions
    the model wrote, the longest within the cap wins — it keeps the most of the post."""
    llm.queue(_cut("A" * 120, "B" * 95, "C" * 60))

    response = client.post(URL, json=_body(target_char_limit=100), headers=as_user)

    assert response.status_code == 200
    assert response.json() == {"reply": "Cut", "new_post_text": "B" * 95, "new_parts": None, "part_sources": [], "part_limit": None, "parts_over_limit": [], "needs_chat": False}
    assert llm.call_count == 1
    assert llm.calls[0].schema["required"] == ["reply", "candidates"]
    rows = _assistant_rows(db, user)
    assert len(rows) == 1 and rows[0].status == "success"


def test_cut_to_n_with_no_version_under_the_cap_returns_the_shortest(db, user, as_user, client, llm):
    """Nothing fits → the shortest version, still in one call; an over-long result is
    returned, not an error — the composer shows the count and the user can cut again."""
    llm.queue(_cut("A" * 250, "B" * 150, "C" * 200))

    response = client.post(URL, json=_body(target_char_limit=100), headers=as_user)

    assert response.status_code == 200
    assert response.json()["new_post_text"] == "B" * 150
    assert llm.call_count == 1
    assert len(_assistant_rows(db, user)) == 1


def test_cut_prompt_states_the_length_and_the_cap_and_asks_for_versions(db, user, as_user, client, llm):
    """The cut prompt carries the post's length and the cap, and asks for versions
    without counting; the instruction stays the last block."""
    llm.queue(_cut("A" * 250))

    response = client.post(URL, json=_body(post_text="x" * 400, target_char_limit=280), headers=as_user)

    assert response.status_code == 200
    prompt = llm.last_prompt
    assert "the post is 400 characters now" in prompt
    assert "must fit in 280 characters" in prompt
    assert "3 complete versions" in prompt and "do not count" in prompt
    assert prompt.rstrip().endswith("User instruction: fix grammar")


@pytest.mark.parametrize("payload", [_cut(), _cut("", "   "), {"reply": "x", "candidates": "A"}])
def test_a_cut_with_no_usable_version_leaves_the_post_unchanged(db, user, as_user, client, llm, payload):
    """No version (or a schema miss) never overwrites the post; the request is still
    served and billed once."""
    llm.queue(payload)

    response = client.post(URL, json=_body(target_char_limit=100), headers=as_user)

    assert response.status_code == 200
    assert response.json()["new_post_text"] is None
    assert llm.call_count == 1


def test_without_a_target_limit_an_over_long_result_is_never_cut(db, user, as_user, client, llm):
    """Only the "Cut to N" action asks for versions; a plain rewrite that happens to
    be long is returned as written, in the plain schema."""
    llm.queue({"reply": "Rewritten", "new_post_text": "A" * 5000})

    response = client.post(URL, json=_body(), headers=as_user)

    assert response.status_code == 200
    assert response.json()["new_post_text"] == "A" * 5000
    assert llm.call_count == 1
    assert llm.calls[0].schema["required"] == ["instruction_language", "reply", "reply_language", "reply_length", "reply_limit", "new_post_text", "needs_chat"]


# --------------------------------------------------------------------------- #
# the model returning the post as it was is "unchanged", never an edit
# --------------------------------------------------------------------------- #
async def _edit_and_settle(db, user, monkeypatch, answer, **req):
    from fastapi import BackgroundTasks

    from app.models.assistant_edit_log import AssistantEditLog
    from app.schemas.assistant import AssistantEditRequest
    from app.services import assistant_edit as service

    install_fake_openrouter(monkeypatch, FakeOpenRouterClient(answer), targets=ASSISTANT_TARGETS)
    background = BackgroundTasks()
    response = await service.assistant_edit(AssistantEditRequest(**req), user, db, background)
    await background()
    db.expire_all()
    log = db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id).one()
    return response, log


async def test_a_no_op_edit_returns_null_and_logs_unchanged(db, user, monkeypatch):
    """The model claims edits but hands back the post byte-for-byte (outer whitespace
    aside): no change reaches the client and the log says ``unchanged``."""
    response, log = await _edit_and_settle(
        db, user, monkeypatch,
        {"reply": "Fixed capitalisation and wording.", "new_post_text": "i has a typo\n"},
        post_text="i has a typo", instruction="I have a typo", instruction_typed=True,
    )

    assert response.new_post_text is None
    assert response.reply == "Fixed capitalisation and wording."
    assert (log.outcome, log.post_after) == ("unchanged", None)
    # A typed instruction's reply is what was asked for: charged.
    assert [r.status for r in _assistant_rows(db, user)] == ["success"]


async def test_a_request_for_the_chat_is_flagged_and_free(db, user, monkeypatch):
    """The model's ``needs_chat`` on a typed request: the composer offers the chat, nothing is charged for it."""
    response, log = await _edit_and_settle(
        db, user, monkeypatch,
        {"reply": "The chat can make that video.", "new_post_text": None, "needs_chat": True},
        post_text="Our spring sale", instruction="make a video for this", instruction_typed=True,
    )

    assert response.needs_chat and response.new_post_text is None
    assert log.outcome == "needs_chat"
    assert [r.status for r in _assistant_rows(db, user)] == ["free"]


async def test_a_cut_whose_picked_version_is_the_post_returns_null(db, user, monkeypatch):
    """The Cut schema: a picked version equal to the post is no edit either."""
    response, log = await _edit_and_settle(
        db, user, monkeypatch, _cut("x" * 300, "x" * 150),
        post_text="x" * 150, instruction="cut", target_char_limit=100,
    )

    assert response.new_post_text is None
    assert log.outcome == "unchanged"
    # A one-tap Cut that changed nothing gave nothing: free.
    assert [r.status for r in _assistant_rows(db, user)] == ["free"]


# --------------------------------------------------------------------------- #
# schema and auth
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "payload,why",
    [
        ({"instruction": ""}, "empty instruction"),
        ({"post_text": "x" * 30_000}, "post over the 25k publisher ceiling"),
        (
            {"history": [{"role": "user", "content": "hi"}] * 41},
            "history past the 40-turn cap",
        ),
        ({"target_char_limit": 0}, "zero character target"),
    ],
)
def test_schema_rejects_out_of_range_input(client, as_user, llm, payload, why):
    """Each bound exists for a concrete reason (prompt size, token cost, a
    division-by-zero-shaped cut target); a dropped constraint must fail here."""
    response = client.post(URL, json=_body(**payload), headers=as_user)

    assert response.status_code == 422, why
    assert llm.called is False


def test_anonymous_request_is_rejected(raw_client):
    """The endpoint spends money; it must never be reachable without a token."""
    assert raw_client.post(URL, json=_body()).status_code == 401


# --------------------------------------------------------------------------- #
# the read-then-write credit gate under real concurrency
# --------------------------------------------------------------------------- #
def _race_marked(fn):
    """Apply the §93.5 harness contract (`RACE_MARKS`) to a single test."""
    for mark in RACE_MARKS:
        fn = mark(fn)
    return fn


@pytest.mark.parametrize("model_fails", [False, True])
def test_account_context_read_transaction_ends_before_model_call(
    client, db, user, monkeypatch, model_fails,
):
    """A slow model never pins the caller's account-read transaction."""
    connection = make_x_connection(db, user)
    observed = []

    class ProbeClient:
        async def complete(self, *_args, **_kwargs):
            observed.append(db.in_transaction())
            if model_fails:
                raise OpenRouterError("provider unavailable")
            return {"reply": "Done", "new_post_text": "edited"}

    monkeypatch.setattr("app.services.post_format.get_llm_client", lambda: ProbeClient())
    response = client.post(
        URL, headers=auth_headers(user),
        json={**_body(), "social_connection_id": str(connection.id)},
    )

    assert response.status_code == (502 if model_fails else 200)
    assert observed == [False]
    row = db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).one()
    assert row.status == ("failed" if model_fails else "success")


# --------------------------------------------------------------------------- #
# the user's wait ends at the model's answer
# --------------------------------------------------------------------------- #
async def test_success_settles_the_credit_and_writes_the_log_after_the_response(db, user, monkeypatch):
    """The served edit returns while its reservation is still ``pending`` (it already
    counts) and no edit log is written; the background task, after the response,
    settles it to ``success`` and writes the log."""
    from fastapi import BackgroundTasks

    from app.models.assistant_edit_log import AssistantEditLog
    from app.schemas.assistant import AssistantEditRequest
    from app.services import assistant_edit as service

    fake = install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient({"reply": "Fixed", "new_post_text": "clean"}),
        targets=ASSISTANT_TARGETS,
    )
    settled: list = []
    from app.services import plan_limits
    real_settle = plan_limits.settle_extra_credits_for_user_id
    monkeypatch.setattr(
        plan_limits, "settle_extra_credits_for_user_id",
        lambda s, uid: (settled.append(uid), real_settle(s, uid)),
    )
    background = BackgroundTasks()

    response = await service.assistant_edit(
        AssistantEditRequest(post_text="i has a typo", instruction="fix grammar"), user, db, background,
    )

    assert response.new_post_text == "clean"
    assert fake.call_count == 1
    assert [r.status for r in _assistant_rows(db, user)] == ["pending"]
    assert db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id).count() == 0
    assert settled == []

    await background()

    db.expire_all()
    assert [r.status for r in _assistant_rows(db, user)] == ["success"]
    assert settled == [user.id]
    log = db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id).one()
    assert log.outcome == "changed"


@pytest.mark.parametrize("cut", [False, True])
def test_stage_timings_ride_on_the_llm_call_event(db, user, as_user, client, monkeypatch, cut):
    """``edit_gate_ms``, ``edit_context_ms``, ``edit_call_index``, ``edit_client_ms``
    and, on the first call, ``edit_pre_model_ms`` reach the existing ``llm_call`` event."""
    from app.services.llm import openrouter

    events: list[dict] = []
    monkeypatch.setattr(
        openrouter, "analytics_capture",
        lambda **kw: events.append(kw) if kw["event"] == "llm_call" else None,
    )
    answers = iter([_cut("A" * 150, "B" * 50)] if cut else [{"reply": "1", "new_post_text": "A"}])

    class TrackingClient:
        async def complete(self, *_args, purpose, model, **_kw):
            openrouter.track_llm_call(
                purpose=purpose, model=model, provider="anthropic", key_id="k2",
                prompt_tokens=1, completion_tokens=1, latency_ms=1,
            )
            return next(answers)

    monkeypatch.setattr("app.services.post_format.get_llm_client", lambda: TrackingClient())
    body = _body(target_char_limit=100) if cut else _body()
    response = client.post(URL, json=body, headers=as_user)

    assert response.status_code == 200
    props = [e["properties"] for e in events]
    assert [p["edit_call_index"] for p in props] == [1]  # a cut is one call too
    for p in props:
        assert p["purpose"] == "post_assistant"
        assert isinstance(p["edit_gate_ms"], int) and p["edit_gate_ms"] >= 0
        assert isinstance(p["edit_context_ms"], int) and p["edit_context_ms"] >= 0
        assert isinstance(p["edit_client_ms"], int) and p["edit_client_ms"] >= 0
    assert isinstance(props[0]["edit_pre_model_ms"], int)
    assert props[0]["edit_pre_model_ms"] >= props[0]["edit_gate_ms"]
    assert all(e["distinct_id"] == str(user.id) for e in events)
