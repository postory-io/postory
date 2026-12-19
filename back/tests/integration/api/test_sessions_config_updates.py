"""`POST /api/sessions/{id}/messages` — what a turn writes into session state, and when.

Two defects, both from reported cases:

* **F1** — every config field was applied only `if data.<field> is not None`, and
  the frontend spelled every empty value `undefined`, which JSON drops. So the
  drawer's Clear buttons for post type / length / languages and the picker's
  "Accounts" entry were pure UI: the pill disappeared from the composer while the
  session kept the old value and the agent went on receiving
  `Languages: Spanish` / `Char limit: 280` / `@handle`. The fix is a tri-state
  read of `model_fields_set` — absent leaves it, an explicit null (`[]` for
  languages) clears it.
* **F3** — `update_session_state` ran *before* `check_credit_limit` and
  `try_acquire_user_task`, so a turn refused with 429 or 409 still reconfigured
  the session permanently and named it after a message that never ran.

The ADK double from `tests/factories/adk_sessions.py` stores the state these
routes write; `fake_redis` runs the real concurrency Lua.
"""

from __future__ import annotations

import pytest

from tests.factories import make_bluesky_connection
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories.skills import make_skills

pytestmark = pytest.mark.integration



@pytest.fixture()
def user(db):
    """A FUNDED account, overriding the empty-ledger default.

    Post-sunset the plan allowance is 0, so an unfunded account is refused on
    the credit gate before the assistant is ever reached — every test here
    would 429 instead of exercising the thing it is about.
    """
    from tests.factories import make_user
    from tests.factories.credits import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user)
    return user

@pytest.fixture()
def dispatched(monkeypatch):
    """Record the queued turns instead of pushing them to Redis."""
    from tests.support.turns import record_turns

    return record_turns(monkeypatch)


def _configured_state(**overrides):
    """A session the user has already configured — the only interesting starting point."""
    state = make_session_state(
        post_type={"slug": "thread", "name": "Thread", "description": "up to 280 symbols"},
        char_limit=280,
        language=[{"slug": "es", "name": "Spanish"}],
        session_name="an older name",
    )
    state.update(overrides)
    return state


def _send(client, headers, sid, **body):
    payload = {"message": "write a post"}
    payload.update(body)
    return client.post(f"/api/sessions/{sid}/messages", json=payload, headers=headers)


# --------------------------------------------------------------------------- #
# F1 — absent means "unchanged", null means "clear"
# --------------------------------------------------------------------------- #
def test_omitted_config_keys_leave_the_session_alone(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """The first message after creation sends only `message`; the config the
    create call seeded has to survive it."""
    sid = fake_adk.seed(user.id, state=_configured_state())

    assert _send(client, as_user, sid).status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert state["post_type"]["slug"] == "thread"
    assert state["char_limit"] == 280
    assert state["language"] == [{"slug": "es", "name": "Spanish"}]


def test_explicit_nulls_clear_post_type_char_limit_and_languages(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """F1. The three Clear buttons in the drawer, on the wire."""
    sid = fake_adk.seed(user.id, state=_configured_state())

    resp = _send(client, as_user, sid, post_type=None, char_limit=None, languages=[])

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["post_type"] is None
    assert state["char_limit"] is None
    assert state["language"] == []
    # The response the composer re-syncs from has to agree, or the pill comes
    # back. An empty list reads out as null (`get_dropdown_list_from_state`),
    # which the frontend maps back to [].
    body = resp.json()["session"]
    assert body["post_type"] is None
    assert body["char_limit"] is None
    assert body["languages"] is None


@pytest.mark.parametrize("sent, stored", [
    ({"slug": "one_liner", "name": "Mine", "description": "up to 900 symbols"}, "One-Liner"),
    ({"slug": "hot_take", "name": "Hot Take"}, None),
])
def test_a_sent_post_format_is_its_card_and_a_removed_one_is_none(
    client, fake_adk, user, as_user, fake_redis, dispatched, sent, stored
):
    """The sent name and description are never kept; a removed format clears, aliases too."""
    sid = fake_adk.seed(user.id, state=_configured_state(post_format={"slug": "listicle", "name": "Listicle"}))

    resp = _send(client, as_user, sid, post_type=sent)

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert (state["post_type"] or {}).get("name") == stored
    assert "900" not in str(state["post_type"])
    body = resp.json()["session"]["post_type"]
    assert (body or {}).get("name") == stored


def test_clearing_the_post_type_also_drops_its_legacy_aliases(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """`get_dropdown_from_state` and `get_post_type_display` both fall back
    post_type -> post_format -> size, so an old session's alias would resurrect
    exactly what the user just cleared."""
    sid = fake_adk.seed(
        user.id,
        state=_configured_state(post_format={"slug": "story", "name": "Story"}),
    )

    resp = _send(client, as_user, sid, post_type=None)

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["post_type"] is None
    assert state["post_format"] is None
    assert resp.json()["session"]["post_type"] is None


def test_a_null_social_connection_unbinds_the_account_and_its_settings(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    """F1. The picker's "Accounts" entry. `_social_connection_data` carries the
    bio, writer instructions and voice-matching flag into every prompt, so
    leaving it behind means the writer keeps impersonating the account the user
    just unselected."""
    conn = make_bluesky_connection(db, user)
    sid = fake_adk.seed(
        user.id,
        state=_configured_state(
            social_connection_id=str(conn.id),
            social_connection_platform="bluesky",
            social_connection_username="someone",
            _social_connection_data={"bio": "old bio", "writer_instructions": "be terse"},
        ),
    )

    resp = _send(client, as_user, sid, social_connection_id=None)

    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["social_connection_id"] is None
    assert state["social_connection_platform"] is None
    assert state["social_connection_username"] is None
    assert state["_social_connection_data"] is None


def test_an_out_of_band_char_limit_is_rejected_before_it_reaches_state(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """F6. 0 reads as "not set" in the config display and as an absolute
    0-character target in the writer, which burns the whole retry loop."""
    sid = fake_adk.seed(user.id, state=_configured_state())

    assert _send(client, as_user, sid, char_limit=0).status_code == 422
    assert fake_adk.raw_state(user.id, sid)["char_limit"] == 280
    assert dispatched == []


# --------------------------------------------------------------------------- #
# F3 — nothing is persisted until both gates have passed
# --------------------------------------------------------------------------- #
def test_a_credit_refusal_leaves_the_session_exactly_as_it_was(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """F3. 429 out of credits. The turn never ran, so the model switch, the new
    post type and the rename that came with it must not stick."""
    from app.services.plan_limits import LimitExceeded
    from app.services.sessions import chat as chat_service

    def refuse(db, current_user):
        raise LimitExceeded(
            code="credits_exhausted", metric="credits", current=100, limit=100, plan="free"
        )

    monkeypatch.setattr(chat_service, "check_chat_credits", refuse)
    state = _configured_state()
    del state["session_name"]
    sid = fake_adk.seed(user.id, state=state)

    resp = _send(
        client, as_user, sid, post_type={"slug": "story", "name": "Story"}, char_limit=None
    )

    assert resp.status_code == 429, resp.text
    stored = fake_adk.raw_state(user.id, sid)
    assert stored["post_type"]["slug"] == "thread"
    assert stored["char_limit"] == 280
    assert "session_name" not in stored
    assert dispatched == []
    # The one thing a refusal records: why, for the page's "out of credits".
    assert stored["_unsent_reason"] == "plan_limit"
    assert stored["_unsent_message"] == "write a post"  # a reload still shows it
    assert "_turn" not in stored


def test_a_refused_first_message_comes_back_whole_with_its_skill_slug(
    client, db, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """The refusal kept the text with its `/slug` cut, so "Put it in the
    message box" brought the words back without the chip and the next send applied no skill."""
    from app.agents.shared.turn_skills import CREATE_SKILLS_KEY
    from app.services import skills as skills_service
    from app.services.plan_limits import LimitExceeded
    from app.services.sessions import chat as chat_service

    def refuse(db, current_user):
        raise LimitExceeded(code="credits_exhausted", metric="credits", current=100, limit=100, plan="free")

    monkeypatch.setattr(chat_service, "check_chat_credits", refuse)
    skills_service.list_user_skills(db, user.id)
    (hook,) = make_skills(db, user.id, "hook-first")
    sid = fake_adk.seed(user.id, state={**_configured_state(), CREATE_SKILLS_KEY: [str(hook.id)],
                                        "_unsent_message": "/hook-first snow"})
    typed = "/hook-first " + "one short X post about snow, " * 8

    assert _send(client, as_user, sid, message=typed, skill_ids=[str(hook.id)]).status_code == 429
    assert fake_adk.raw_state(user.id, sid)["_unsent_message"] == typed
    body = client.get(f"/api/sessions/{sid}", headers=as_user).json()
    assert (body["unsent_message"], body["unsent_reason"]) == (typed, "plan_limit")


def test_a_dispatched_turn_records_its_message_and_clears_a_past_refusal(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """A run stopped before ADK's runner wrote the message gets it back from
    this record; a turn that passed the gates is no longer a refused message."""
    sid = fake_adk.seed(user.id, state={**_configured_state(), "_unsent_reason": "plan_limit",
                                        "_unsent_message": "write a post"})

    assert _send(client, as_user, sid).status_code == 200
    stored = fake_adk.raw_state(user.id, sid)
    assert stored["_turn"]["message"] == dispatched[0]["args"][2]
    assert stored["_turn"]["started_at"] > 0
    assert stored["_unsent_reason"] is None and stored["_unsent_message"] is None


def test_a_concurrency_refusal_leaves_the_session_exactly_as_it_was(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """F3. 409 from the atomic slot acquire — the other refusal path."""
    from app.services.sessions import chat as chat_service

    monkeypatch.setattr(chat_service, "acquire_user_task_reason", lambda *a, **kw: -5)
    state = _configured_state()
    del state["session_name"]
    sid = fake_adk.seed(user.id, state=state)

    resp = _send(client, as_user, sid, languages=[], char_limit=1000)

    assert resp.status_code == 409, resp.text
    stored = fake_adk.raw_state(user.id, sid)
    assert stored["language"] == [{"slug": "es", "name": "Spanish"}]
    assert stored["char_limit"] == 280
    assert "session_name" not in stored
    assert dispatched == []


@pytest.mark.parametrize(
    ("reason", "detail"),
    [
        (-1, "already generating"),
        (-2, "Saving your last change"),
        (-3, "already generating"),
        (-4, "already generating"),
        (-5, "concurrent chats reached"),
    ],
)
def test_atomic_slot_refusal_reports_its_actual_reason(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch, reason, detail,
):
    from app.services.sessions import chat as chat_service

    sid = fake_adk.seed(user.id, state=_configured_state())
    monkeypatch.setattr(chat_service, "acquire_user_task_reason", lambda *_args: reason)

    response = _send(client, as_user, sid)

    assert response.status_code == 409
    assert detail in response.json()["detail"]
    assert dispatched == []


def test_the_slot_is_released_when_persisting_the_turn_fails(
    client, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """The state write now happens after the acquire, so a failure there would
    otherwise strand the slot until the Redis TTL lapses and leave the chat
    reporting "already generating" for ten minutes."""
    from app.services.sessions import chat as chat_service

    async def boom(*a, **kw):
        raise RuntimeError("adk down")

    monkeypatch.setattr(chat_service, "update_session_state", boom)
    sid = fake_adk.seed(user.id, state=_configured_state())

    # `client` is built with raise_server_exceptions=False, so this surfaces as
    # the 500 a real caller would get.
    assert _send(client, as_user, sid).status_code == 500

    assert fake_redis.smembers(f"task:user:{user.id}") == set()
    assert dispatched == []


def test_the_dispatched_model_is_the_one_picked_on_this_turn(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """F2, and load-bearing for F3: state is no longer written before the task is
    dispatched, so a model slug read off the pre-loaded session would always be
    the previous turn's — and that slug is what `agent_requests.model` records."""
    sid = fake_adk.seed(user.id, state=_configured_state())

    resp = _send(client, as_user, sid, model={"slug": "grok", "name": "Grok 4.5"})

    assert resp.status_code == 200, resp.text
    assert dispatched[0]["args"][3] == "grok"


def test_a_one_off_model_runs_its_turn_and_the_chat_keeps_its_own(
    client, fake_adk, user, as_user, fake_redis, dispatched
):
    """"Recreate with Grok" left the chat on Grok; the next turn ran on Grok."""
    own = {"slug": "chatgpt", "name": "ChatGPT", "picked": True}
    sid = fake_adk.seed(user.id, state=_configured_state(models=own))

    resp = _send(client, as_user, sid, model={"slug": "grok", "name": "Grok 4.5", "picked": True},
                 model_once=True, intent="recreate")

    assert resp.status_code == 200, resp.text
    assert dispatched[0]["args"][3] == "grok"
    stored = fake_adk.raw_state(user.id, sid)
    assert stored["models"]["slug"] == "grok" and stored["_models_before_one_off"] == own
    # The chat reports its own model meanwhile (the composer chip).
    assert resp.json()["session"]["model"]["slug"] == "chatgpt"

    # The next turn on the chat's model clears the one-off.
    fake_redis.flushall()
    assert _send(client, as_user, sid, model={"slug": "chatgpt", "name": "ChatGPT", "picked": True}).status_code == 200
    stored = fake_adk.raw_state(user.id, sid)
    assert stored["models"]["slug"] == "chatgpt" and stored["_models_before_one_off"] is None
