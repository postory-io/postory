"""The 24-hour process-local reference cache (`app.services.reference`).

`get_all_references` fronts four reference tables and the post format cards with a single-key `TTLCache`. The cache is a
module global, so these tests clear it around every case (there is no shared fixture for it),
seed their own rows, and assert relatively — never on absolute table totals, since migrations
may already seed reference data. The load-bearing properties are: the shape of the returned
dict (per-entry keys the API response depends on), ordering by `order`, that a second call
issues zero SQL, and that `invalidate_cache` actually re-opens the query path.
"""

from __future__ import annotations

import uuid

import pytest

from app.models import AIModel, Language, Mode, SocialMediaPlatform
from app.services import reference
from app.services.post_formats import POST_FORMATS
from tests.support.assertions import assert_no_extra_queries, count_queries

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _clear_reference_cache():
    """The cache is a module global; isolate every test from siblings and integration runs."""
    reference._cache.clear()
    yield
    reference._cache.clear()


def _seed_one_of_each(db) -> dict[str, str]:
    """Insert one row into each reference table with a high, unique `order` (post_types are the cards).

    Returns the unique slugs so tests can locate their own rows in the cached result.
    """
    tag = uuid.uuid4().hex[:8]
    slugs = {
        "ai_models": f"ai-{tag}",
        "modes": f"mode-{tag}",
        "social_media_platforms": f"smp-{tag}",
        "translations": f"lang-{tag}",
    }
    db.add(
        AIModel(
            slug=slugs["ai_models"], name="Ref Model", order=9001,
            provider="openrouter", api_name="ref/model", is_disabled=True,
        )
    )
    db.add(Mode(slug=slugs["modes"], name="Ref Mode", order=9001, admin_only=True))
    db.add(
        SocialMediaPlatform(
            slug=slugs["social_media_platforms"], name="Ref Platform", order=9001
        )
    )
    db.add(Language(slug=slugs["translations"], name="Ref Lang", order=9001))
    db.flush()
    return slugs


def test_returns_all_five_keys_with_typed_entries_ordered(db):
    slugs = _seed_one_of_each(db)
    result = reference.get_all_references(db)

    assert set(result) == {
        "ai_models", "modes", "post_types", "social_media_platforms", "translations",
    }
    # Each list is globally ordered by its `order` column.
    for key in result:
        orders = [row["order"] for row in result[key]]
        assert orders == sorted(orders), key

    ai = next(r for r in result["ai_models"] if r["slug"] == slugs["ai_models"])
    assert ai["provider"] == "openrouter"
    assert ai["api_name"] == "ref/model"
    assert ai["is_disabled"] is True

    mode = next(r for r in result["modes"] if r["slug"] == slugs["modes"])
    assert mode["admin_only"] is True

    # post_types are the format cards, in the menu's order — no table behind them.
    assert result["post_types"] == [
        {"id": c.id, "name": c.name, "slug": c.slug, "description": c.description, "order": n}
        for n, c in enumerate(POST_FORMATS, 1)
    ]


def test_second_call_is_served_from_cache_without_querying(db):
    _seed_one_of_each(db)
    first = reference.get_all_references(db)  # populates the cache

    with assert_no_extra_queries(db, max_queries=0):
        second = reference.get_all_references(db)

    # Same object handed back — proof it was not re-fetched.
    assert second is first


def test_invalidate_cache_forces_a_re_query(db):
    _seed_one_of_each(db)
    reference.get_all_references(db)  # populate

    reference.invalidate_cache()

    with count_queries(db) as queries:
        reference.get_all_references(db)
    assert queries.count > 0


def test_cache_is_single_key_with_24h_ttl():
    # A maxsize change would silently break the single-key ("all_references") design.
    assert reference._cache.maxsize == 1
    assert reference._cache.ttl == 86400


def test_cached_dict_is_shared_and_mutations_leak(db):
    _seed_one_of_each(db)
    first = reference.get_all_references(db)
    first["_sentinel"] = "mutated by a caller"

    second = reference.get_all_references(db)

    # Documents that callers MUST NOT mutate the returned dict: the same object is
    # served, so a mutation is visible on every later read.
    assert second is first
    assert second.get("_sentinel") == "mutated by a caller"
