"""`/api/sessions` — the model slug the client picks, and whose connection it may name.

Two request-body values on this router are trusted straight through:

* **M37** — `model.slug` reaches `model_config._get_config`, which runs *any* row of
  `ai_models`, including one an admin switched off (`is_disabled`). The pricier Opus
  tier is exactly such a row, so an authenticated user could bill the account for a
  model the product no longer offers. The route now pins the slug to the enabled set.
* **L62** — `PUT /{sid}/posts/{pid}` looked a connection's *platform* up (the
  X/Threads-only guard on multi-part posts) before it checked who owns that
  connection, so a peer's id answered 400-vs-404 depending on their platform.

Auth mirrors the other route tests here: `user`/`as_user` drive real HTTP through
`client`, `second_user` is the peer tenant, and the ADK double from
`tests/factories/adk_sessions.py` stores the session state these routes write.
"""

from __future__ import annotations

import pytest

from app.models.reference import AIModel
from tests.factories import make_bluesky_connection
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

#: The slug the route falls back to while Claude can serve
#: (`chat_default.default_chat_model_slug`; Gemini Helium while none is).
DEFAULT_SLUG = "sonnet"


@pytest.fixture(autouse=True)
def _anthropic_available(monkeypatch):
    """The tests run with no Anthropic key; these pin the default while Claude can serve."""
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)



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


def _disable(db, slug: str) -> None:
    """Switch a model off the way the admin panel does, for this test only."""
    db.query(AIModel).filter(AIModel.slug == slug).update({"is_disabled": True})
    db.flush()


def _name_of(db, slug: str) -> str:
    return db.query(AIModel.name).filter(AIModel.slug == slug).scalar()


def _create(client, headers, **body):
    payload = {"message": "hello there"}
    payload.update(body)
    return client.post("/api/sessions", json=payload, headers=headers)


# --------------------------------------------------------------------------- #
# POST /api/sessions
# --------------------------------------------------------------------------- #
def test_create_session_keeps_an_enabled_model(client, db, fake_adk, user, as_user):
    """The normal path: a model the FE actually offers is stored verbatim."""
    resp = _create(client, as_user, model={"slug": "grok", "name": "Grok 4.5"})

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    # No `picked` from the client: stored as not picked.
    assert state["models"] == {"slug": "grok", "name": "Grok 4.5", "picked": False}


def test_create_session_stores_a_picker_choice_as_picked(client, db, fake_adk, user, as_user):
    """A model the user chose in the picker is stored `picked: True`,
    so the chat keeps it rather than reading it as the account default."""
    resp = _create(client, as_user, model={"slug": "grok", "name": "Grok 4.5", "picked": True})

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["models"] == {"slug": "grok", "name": "Grok 4.5", "picked": True}


def test_create_session_coerces_a_disabled_model_to_the_default(
    client, db, fake_adk, user, as_user
):
    """`opus` is a real, runnable row — being disabled is the only thing that
    stops it. Naming it in the body must not buy an Opus run."""
    _disable(db, "opus")

    resp = _create(client, as_user, model={"slug": "opus", "name": "Claude Opus 4.6"})

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["models"]["slug"] == DEFAULT_SLUG
    # The name is echoed back to the FE dropdown, so it has to follow the slug.
    assert state["models"]["name"] == _name_of(db, DEFAULT_SLUG)


def test_create_session_coerces_an_unknown_model_slug(client, db, fake_adk, user, as_user):
    """A slug with no `ai_models` row at all takes the same fallback."""
    resp = _create(client, as_user, model={"slug": "gpt-9-ultra", "name": "Made up"})

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["models"]["slug"] == DEFAULT_SLUG


def test_create_session_still_accepts_a_legacy_versioned_slug(
    client, db, fake_adk, user, as_user
):
    """Old clients hold versioned slugs in localStorage (`slug_compat._SLUG_MAP`).
    Those must normalize to their enabled family slug, not fall back — otherwise
    the pinning would silently move those users off the model they picked."""
    resp = _create(client, as_user, model={"slug": "grok-4-5", "name": "Grok 4.5"})

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["models"]["slug"] == "grok"


# --------------------------------------------------------------------------- #
# POST /api/sessions/{id}/messages (the second call site)
# --------------------------------------------------------------------------- #
def test_send_message_keeps_an_enabled_model(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages",
        json={"message": "write a post", "model": {"slug": "grok", "name": "Grok 4.5"}},
        headers=as_user,
    )

    assert resp.status_code == 200, resp.text
    assert fake_adk.raw_state(user.id, sid)["models"] == {
        "slug": "grok",
        "name": "Grok 4.5",
        "picked": False,
    }


def test_send_message_coerces_a_disabled_model_to_the_default(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    """M37, second call site. The session state written here is what the graph reads
    to pick the writer, so an unpinned slug here spends on the disabled model."""
    _disable(db, "opus")
    sid = fake_adk.seed(user.id, state=make_session_state())

    resp = client.post(
        f"/api/sessions/{sid}/messages",
        json={"message": "write a post", "model": {"slug": "opus", "name": "Claude Opus 4.6"}},
        headers=as_user,
    )

    assert resp.status_code == 200, resp.text
    stored = fake_adk.raw_state(user.id, sid)["models"]
    assert stored["slug"] == DEFAULT_SLUG
    assert stored["name"] == _name_of(db, DEFAULT_SLUG)


def test_send_message_turns_an_unpicked_sonnet_to_helium_while_no_key_is_left(
    client, db, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """With the keys spent the composer's default Sonnet runs as Gemini
    Helium (the `gemini-helium` row), and the session names it; a pick stays."""
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: False)
    sid = fake_adk.seed(user.id, state=make_session_state())
    sonnet = {"slug": "sonnet", "name": _name_of(db, "sonnet")}

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "write a post", "model": sonnet}, headers=as_user,
    )
    assert resp.status_code == 200, resp.text
    assert fake_adk.raw_state(user.id, sid)["models"] == {
        "slug": "gemini-helium", "name": _name_of(db, "gemini-helium"), "picked": False,
    }


def test_send_message_keeps_a_picked_sonnet_while_no_key_is_left(
    client, db, fake_adk, user, as_user, fake_redis, dispatched, monkeypatch
):
    """A picked Claude stays Claude (via OpenRouter)."""
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: False)
    sid = fake_adk.seed(user.id, state=make_session_state())
    picked = {"slug": "sonnet", "name": _name_of(db, "sonnet"), "picked": True}

    resp = client.post(
        f"/api/sessions/{sid}/messages", json={"message": "write a post", "model": picked}, headers=as_user,
    )
    assert resp.status_code == 200, resp.text
    assert fake_adk.raw_state(user.id, sid)["models"] == picked


# --------------------------------------------------------------------------- #
# The retired `assistant` surface (the Account Assistant moved to another product)
# --------------------------------------------------------------------------- #
def test_the_retired_assistant_surface_cannot_be_created(client, as_user):
    resp = _create(client, as_user, surface="assistant")

    assert resp.status_code == 422, resp.text


def test_a_legacy_assistant_session_takes_no_new_turn(
    client, db, fake_adk, user, as_user, fake_redis, dispatched
):
    """A chat opened on the retired Account Assistant surface stays readable but
    takes no new turn: a 404 (never a 500), nothing queued, nothing billed."""
    sid = fake_adk.seed(user.id, state=make_session_state(surface="assistant"))

    resp = client.post(f"/api/sessions/{sid}/messages", json={"message": "hello"}, headers=as_user)

    assert resp.status_code == 404, resp.text
    assert dispatched == []
    assert client.get(f"/api/sessions/{sid}", headers=as_user).status_code == 200


# --------------------------------------------------------------------------- #
# PUT /api/sessions/{id}/posts/{pid}
# --------------------------------------------------------------------------- #
def test_update_post_does_not_disclose_a_peer_connections_platform(
    client, db, fake_adk, user, as_user, second_user, fake_redis
):
    """Multi-part posts are X/Threads-only, and that guard read the platform of
    whatever connection id the body named. A peer's Bluesky id therefore came back as
    a 400 naming the platform, while a peer's X id fell through to the ownership 404 —
    an oracle for another tenant's account type. Ownership is checked first now."""
    theirs = make_bluesky_connection(db, second_user)
    post = make_session_post(post="one")
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[post]))

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={
            "social_connection_id": str(theirs.id),
            "parts": [{"content": "one"}, {"content": "two"}],
        },
        headers=as_user,
    )

    assert resp.status_code in (403, 404)
    body = resp.text.lower()
    assert "bluesky" not in body
    assert "thread" not in body, "the threads guard ran on a connection the caller does not own"
    # And nothing of the request landed on the post.
    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["social_connection_id"] is None
    assert stored["post"] == "one"
