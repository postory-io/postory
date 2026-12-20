"""§22 3.2f — GET/PUT /api/creator-settings.

PUT is a whole-object replace of the two sections; the per-connection
`writer_preferences_list` is gone (an account's own instructions are its
`writer_instructions`), so an old stored one is neither returned nor kept by the next save.
This pins the default shape, the round trip and tenant isolation.
"""

from __future__ import annotations

import pytest

from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS
from app.services.llm.local_ai_contracts import PROVIDERS
from tests.factories import auth_headers, make_user
from tests.support.assertions import assert_status


def _full_payload(**over):
    prefs = {
        "assistant_preferences": {"content": "assistant voice", "enabled": True},
        "writer_preferences": {"content": "writer voice", "enabled": False},
    }
    prefs.update(over)
    return {"agent_preferences": prefs}


def test_get_returns_default_shape_when_unset(client, db, user):
    """A user with NULL agent_preferences gets the two-section default."""
    resp = client.get("/api/creator-settings", headers=auth_headers(user))

    assert_status(resp, 200)
    prefs = resp.json()["agent_preferences"]
    assert prefs["assistant_preferences"] == {"content": "", "enabled": True}
    assert prefs["writer_preferences"] == {"content": "", "enabled": True}
    assert "writer_preferences_list" not in prefs


def test_put_then_get_round_trips(client, db, user):
    """A full payload survives the store/reload verbatim."""
    hdr = auth_headers(user)
    put = client.put("/api/creator-settings", json=_full_payload(), headers=hdr)
    assert_status(put, 200)

    prefs = client.get("/api/creator-settings", headers=hdr).json()["agent_preferences"]
    assert prefs["assistant_preferences"] == {"content": "assistant voice", "enabled": True}
    assert prefs["writer_preferences"] == {"content": "writer voice", "enabled": False}


def test_an_old_stored_writer_list_is_not_returned_and_the_next_save_drops_it(client, db, user):
    """I63: a per-connection list stored before reads harmlessly — not served,
    and gone after the next PUT."""
    user.agent_preferences = {
        "writer_preferences": {"content": "w", "enabled": True},
        "writer_preferences_list": [{"connection_id": "conn-1", "content": "old", "enabled": True}],
    }
    db.commit()
    hdr = auth_headers(user)
    assert "writer_preferences_list" not in client.get("/api/creator-settings", headers=hdr).json()["agent_preferences"]
    assert_status(client.put("/api/creator-settings", json=_full_payload(), headers=hdr), 200)
    db.refresh(user)
    assert "writer_preferences_list" not in user.agent_preferences


@pytest.mark.parametrize("method", ["get", "put"])
def test_requires_authentication(client, method):
    """Both verbs 401 without a token."""
    fn = getattr(client, method)
    kwargs = {"json": _full_payload()} if method == "put" else {}
    resp = fn("/api/creator-settings", **kwargs)

    assert_status(resp, 401)


def test_settings_are_isolated_per_user(client, db, user, second_user):
    """A PUT by user A never leaks into user B's GET — B still sees its defaults."""
    a_hdr = auth_headers(user)
    b_hdr = auth_headers(second_user)
    assert_status(
        client.put(
            "/api/creator-settings",
            json=_full_payload(assistant_preferences={"content": "A-secret", "enabled": True}),
            headers=a_hdr,
        ),
        200,
    )

    b_prefs = client.get("/api/creator-settings", headers=b_hdr).json()["agent_preferences"]
    assert b_prefs["assistant_preferences"]["content"] == ""


# ─── the instructions cap ─────────────────────────────────────


@pytest.mark.parametrize(
    "over",
    [
        {"assistant_preferences": {"content": "a" * (MAX_INSTRUCTIONS_CHARS + 1), "enabled": True}},
        {"writer_preferences": {"content": "w" * (MAX_INSTRUCTIONS_CHARS + 1), "enabled": True}},
    ],
    ids=["assistant", "writer"],
)
def test_put_over_the_cap_is_a_422_naming_the_field(client, db, user, over):
    """Every instruction goes whole into the writer brief: one over the cap is refused,
    its reason the structured `string_too_long` on the field's own path, nothing stored."""
    hdr = auth_headers(user)
    resp = client.put("/api/creator-settings", json=_full_payload(**over), headers=hdr)

    assert_status(resp, 422)
    [error] = resp.json()["detail"]
    assert error["type"] == "string_too_long"
    assert error["loc"][-1] == "content"
    assert error["ctx"]["max_length"] == MAX_INSTRUCTIONS_CHARS
    prefs = client.get("/api/creator-settings", headers=hdr).json()["agent_preferences"]
    assert prefs["assistant_preferences"]["content"] == ""


def test_put_at_the_cap_is_stored(client, db, user):
    body = "w" * MAX_INSTRUCTIONS_CHARS
    hdr = auth_headers(user)
    resp = client.put(
        "/api/creator-settings",
        json=_full_payload(writer_preferences={"content": body, "enabled": True}),
        headers=hdr,
    )

    assert_status(resp, 200)
    prefs = client.get("/api/creator-settings", headers=hdr).json()["agent_preferences"]
    assert prefs["writer_preferences"]["content"] == body


def test_a_value_stored_before_the_cap_still_loads_and_is_edited_down(client, db, user):
    """The cap is on the write only: a longer value already stored reads back whole, and
    the user's shortened version saves."""
    long = "x" * (MAX_INSTRUCTIONS_CHARS * 3)
    user.agent_preferences = {
        "assistant_preferences": {"content": long, "enabled": True},
        "writer_preferences": {"content": long, "enabled": True},
    }
    db.commit()
    hdr = auth_headers(user)

    got = client.get("/api/creator-settings", headers=hdr)
    assert_status(got, 200)
    prefs = got.json()["agent_preferences"]
    assert prefs["writer_preferences"]["content"] == long

    shortened = _full_payload(
        assistant_preferences={"content": "short", "enabled": True},
        writer_preferences={"content": "x" * MAX_INSTRUCTIONS_CHARS, "enabled": True},
    )
    assert_status(client.put("/api/creator-settings", json=shortened, headers=hdr), 200)


def test_general_subscription_flags_merge_with_latest_preferences_from_storage(db):
    from sqlalchemy import update
    from sqlalchemy.orm.attributes import set_committed_value
    from app.models.user import User
    from app.services.creator_settings import set_section, update_agent_preferences

    user = make_user(db, agent_preferences={"writer_preferences": {"content": "original", "enabled": True}})
    db.commit()
    stale = dict(user.agent_preferences)
    # Another successful save updated the DB after authentication loaded this User object.
    latest = {"writer_preferences": {"content": "original", "enabled": True},
              "local_subscriptions": {"claude": False, "codex": True}}
    db.execute(update(User).where(User.id == user.id).values(agent_preferences=latest),
               execution_options={"synchronize_session": False})
    db.commit()
    set_committed_value(user, "agent_preferences", stale)
    set_section(db, user, "assistant_preferences", {"content": "new assistant", "enabled": True})
    db.refresh(user)
    assert user.agent_preferences["local_subscriptions"] == {"claude": False, "codex": True}
    update_agent_preferences(db, user, {"local_subscriptions": {"claude": True}})
    db.refresh(user)
    assert user.agent_preferences["local_subscriptions"] == {"claude": True, "codex": True}
    assert user.agent_preferences["assistant_preferences"]["content"] == "new assistant"
    assert user.agent_preferences["writer_preferences"]["content"] == "original"


# ─── local subscription flags (one per registry provider) ──────


@pytest.mark.parametrize("provider", list(PROVIDERS))
def test_a_flag_put_alone_keeps_its_siblings_and_the_instructions(client, db, user, provider):
    """A new provider row in local_ai_contracts.PROVIDERS is saved and read here with no other change."""
    hdr = auth_headers(user)
    assert_status(client.put("/api/creator-settings", json=_full_payload(
        local_subscriptions=dict.fromkeys(PROVIDERS, True)), headers=hdr), 200)
    resp = client.put("/api/creator-settings", json={"agent_preferences": {"local_subscriptions": {provider: False}}},
                      headers=hdr)
    assert_status(resp, 200)
    prefs = resp.json()["agent_preferences"]
    assert prefs["local_subscriptions"] == {**dict.fromkeys(PROVIDERS, True), provider: False}
    assert prefs["assistant_preferences"] == {"content": "assistant voice", "enabled": True}


def test_grok_and_gemini_are_saved_independently_and_listed_with_their_capabilities(client, db, user, monkeypatch):
    """Grok (chat, image, video; no search) and Gemini (chat, image) each switch on and off alone."""
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    hdr = auth_headers(user)
    put = lambda flags: client.put("/api/creator-settings",  # noqa: E731
                                   json={"agent_preferences": {"local_subscriptions": flags}}, headers=hdr)

    assert_status(put({"grok": True}), 200)
    assert_status(resp := put({"gemini": True}), 200)
    assert resp.json()["agent_preferences"]["local_subscriptions"] == {
        **dict.fromkeys(PROVIDERS, False), "grok": True, "gemini": True}
    assert_status(resp := put({"grok": False}), 200)
    assert resp.json()["agent_preferences"]["local_subscriptions"] == {
        **dict.fromkeys(PROVIDERS, False), "gemini": True}

    body = client.get("/api/auth/me", headers=hdr).json()
    assert body["local_subscriptions"] == {**dict.fromkeys(PROVIDERS, False), "gemini": True}
    listed = {p["key"]: p for p in body["local_ai_providers"]}
    assert listed["grok"] == {"key": "grok", "name": "Grok", "description": PROVIDERS["grok"].description,
                              "capabilities": ["chat", "image", "video"], "transport": "bridge"}
    assert listed["gemini"] == {"key": "gemini", "name": "Gemini", "description": PROVIDERS["gemini"].description,
                              "capabilities": ["chat", "image"], "transport": "bridge"}


def test_an_unknown_subscription_key_is_a_422_and_nothing_is_stored(client, db, user):
    hdr = auth_headers(user)
    resp = client.put("/api/creator-settings", json={"agent_preferences": {"local_subscriptions": {
        next(iter(PROVIDERS)): True, "not-a-provider": True}}}, headers=hdr)

    assert_status(resp, 422)
    [error] = resp.json()["detail"]
    assert error["type"] == "extra_forbidden" and error["loc"][-1] == "not-a-provider"
    db.refresh(user)
    assert not (user.agent_preferences or {}).get("local_subscriptions")


@pytest.mark.parametrize(("bridge", "ollama"), [(False, False), (True, False), (False, True), (True, True)])
def test_me_lists_the_registry_providers_only_where_local_ai_is_available(client, db, user, monkeypatch, bridge, ollama):
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: bridge)
    monkeypatch.setattr("app.services.llm.local_ai_access.ollama_available", lambda: ollama)
    body = client.get("/api/auth/me", headers=auth_headers(user)).json()

    assert body["local_ai_available"] is (bridge or ollama)
    assert body["local_subscriptions"] == dict.fromkeys(PROVIDERS, False)
    # Each provider is listed where its transport runs: the bridge's in development, Ollama's in the open edition.
    on = {"bridge": bridge, "ollama": ollama}
    assert body["local_ai_providers"] == [
        {"key": key, "name": spec.name, "description": spec.description,
         "capabilities": list(spec.capabilities), "transport": spec.transport}
        for key, spec in PROVIDERS.items() if on[spec.transport]
    ]


def test_the_ai_models_are_kept_one_kind_at_a_time(client, db, user):
    """A pick in the app is the user's everywhere; null gives a kind back; sign-in's user carries them."""
    from app.services.images.models import IMAGE_MODELS
    from app.services.videos.models import VIDEO_MODELS

    hdr, image, video = auth_headers(user), list(IMAGE_MODELS)[-1], list(VIDEO_MODELS)[-1]

    def put(**models):
        return client.put("/api/creator-settings", json=_full_payload(ai_models=models), headers=hdr)

    assert_status(put(image=image), 200)
    assert put(video=video).json()["agent_preferences"]["ai_models"] == {"text": None, "image": image, "video": video}
    assert client.get("/api/auth/me", headers=hdr).json()["ai_models"] == {"text": None, "image": image, "video": video}
    assert put(image=None).json()["agent_preferences"]["ai_models"] == {"text": None, "image": None, "video": video}
    # A save of the instructions alone leaves them; a model that isn't there is refused whole.
    assert_status(client.put("/api/creator-settings", json=_full_payload(), headers=hdr), 200)
    assert_status(put(image="nope", video=None), 422)
    assert_status(put(music="x"), 422)
    db.expire_all()
    assert user.agent_preferences["ai_models"] == {"video": video}
