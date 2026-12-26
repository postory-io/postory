"""§22 3.2d — GET /api/references: the unauthenticated dropdown feed with a 24 h
process-local cache.

The cache is the interesting part: it is keyed on one string, has no wired
invalidator, and returns stale rows for up to a day. These tests pin the response
contract (so a Pydantic/cachetools bump can't move it silently) and that the cache is
real (a deletion between two reads is invisible).
"""

from __future__ import annotations

import pytest

from app.models import AIModel, Language, Mode, SocialMediaPlatform
from app.services import reference as reference_service
from tests.support.assertions import assert_status


@pytest.fixture(autouse=True)
def _clear_reference_cache():
    """The module-global TTLCache leaks across tests and files; pop it either side."""
    reference_service._cache.pop(reference_service.CACHE_KEY, None)
    yield
    reference_service._cache.pop(reference_service.CACHE_KEY, None)


def _seed_reference_rows(db):
    """One row in every reference table (post_types are the format cards, no table), with the extra-field columns populated so the
    response contract for `admin_only` / `api_name` / `is_disabled` is exercised."""
    uid = __import__("uuid").uuid4().hex[:8]
    model = AIModel(
        slug=f"m-{uid}", name="Test Model", description="d", version="v1",
        is_disabled=False, provider="test-provider", api_name="test/model", order=0,
    )
    mode = Mode(slug=f"mode-{uid}", name="Test Mode", description="d", order=0, admin_only=True)
    platform = SocialMediaPlatform(slug=f"pl-{uid}", name="Test Platform", description="d", order=0)
    lang = Language(slug=f"lang-{uid}", name="Testish", order=0)
    db.add_all([model, mode, platform, lang])
    db.flush()
    return {"model": model, "mode": mode, "platform": platform, "language": lang}


def test_references_are_public_and_validate_against_the_schema(client, db):
    """Unauthenticated 200 with all five keys — a 200 is proof the body validated
    against AllReferencesResponse, since it is the route's response_model."""
    seeded = _seed_reference_rows(db)

    resp = client.get("/api/references")

    assert_status(resp, 200)
    body = resp.json()
    for key in ("ai_models", "modes", "post_types", "social_media_platforms", "translations"):
        assert key in body
    slugs = {m["slug"] for m in body["ai_models"]}
    assert seeded["model"].slug in slugs
    # The post format cards (the post_types table is dropped).
    assert [(t["id"], t["slug"], t["order"]) for t in body["post_types"]] == [
        (4, "one_liner", 1), (5, "thread", 2), (6, "listicle", 3)]


def test_references_cache_hides_a_deletion_between_two_reads(client, db):
    """Delete a row between the two calls and the body is byte-identical — the
    24 h cache served the second read from memory, never touching the DB."""
    seeded = _seed_reference_rows(db)

    first = client.get("/api/references")
    assert_status(first, 200)

    db.delete(seeded["language"])
    db.flush()

    second = client.get("/api/references")
    assert_status(second, 200)

    assert first.json() == second.json()
    assert any(l["slug"] == seeded["language"].slug for l in second.json()["translations"])


def test_admin_only_mode_and_api_name_model_are_returned_to_anonymous(client, db):
    """The current contract exposes `admin_only` and the api-name-bearing model
    to an unauthenticated caller. If that is ever meant to be gated, this is the test
    that goes red."""
    seeded = _seed_reference_rows(db)

    body = client.get("/api/references").json()

    mode = next(m for m in body["modes"] if m["slug"] == seeded["mode"].slug)
    assert mode["admin_only"] is True
    model_slugs = {m["slug"] for m in body["ai_models"]}
    assert seeded["model"].slug in model_slugs


def test_the_default_model_is_read_live_not_from_the_cache(client, db, monkeypatch):
    """Sonnet while an Anthropic key is left, Gemini 4 Hydrogen while none is —
    read on each request, so a key spent (or topped up) moves it within the 24 h cache."""
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)
    first = client.get("/api/references")
    monkeypatch.setattr(direct_routes, "claude_available", lambda: False)
    second = client.get("/api/references")

    assert_status(first, 200)
    assert first.json()["default_model_slug"] == "sonnet"
    assert second.json()["default_model_slug"] == "gemini-hydrogen"
    assert {m["slug"]: m["is_disabled"] for m in second.json()["ai_models"]}["gemini-hydrogen"] is False
    assert first.json()["ai_models"] == second.json()["ai_models"]
