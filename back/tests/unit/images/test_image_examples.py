"""Example photos at the image service: a reference with ``"role": "example"`` is
stored with it after the bases, never sets "match", is priced as a photo, reaches the provider
as the last photos with their count, and comes back on the chat's image card.
``generate.call_provider`` is patched and R2 is a dict; no network, no model."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.services.images import chat_turn, generate, jobs
from tests.factories import make_post
from tests.unit.images.test_image_photos_and_chat import (  # noqa: F401  (fixture imports)
    GPT, _chat_photo, _code, _ref, _request, _user, photos,
)
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _example(row):
    return {**_ref(row), "role": "example"}


def test_examples_are_stored_after_the_bases_priced_as_photos_and_sent_last(db, photos, store, monkeypatch):
    seen: list[dict] = []

    def fake(prompt, model, aspect, *, images=(), **kw):
        seen.append({"aspect": aspect, "images": len(images), **kw})
        return generate.ProviderImage(data=encoded("PNG", (64, 80)), cost_usd=Decimal("0.04"))

    monkeypatch.setattr(generate, "call_provider", fake)
    user = _user(db)
    post = make_post(db, user)
    style, base = _chat_photo(db, user, photos, size=(1600, 900)), _chat_photo(db, user, photos, size=(300, 400))

    row, _ = _request(db, user, post, model_id=GPT.id, aspect="match", references=[_example(style), _ref(base)])

    assert row.references == [_ref(base), _example(style)]
    assert row.aspect == "3:4"  # the base's shape, never the example's
    assert row.price_credits == GPT.price_credits_with_photos
    assert jobs.run_generation(db, row.id) == "succeeded"
    assert (seen[0]["images"], seen[0]["examples"]) == (2, 1)


def test_match_needs_a_base_and_a_base_named_as_an_example_too_stays_a_base(db, photos, store):
    user = _user(db)
    post = make_post(db, user)
    style = _chat_photo(db, user, photos)
    with pytest.raises(HTTPException) as exc:
        _request(db, user, post, aspect="match", references=[_example(style)])
    assert _code(exc) == "unknown_aspect"

    row, _ = _request(db, user, post, references=[_example(style), _ref(style)])
    assert row.references == [_ref(style)]


def test_the_chat_turn_keeps_the_role_to_the_row_and_the_card(db, photos, store):
    user = _user(db)
    style, base = _chat_photo(db, user, photos), _chat_photo(db, user, photos)

    refs, made = chat_turn._as_chat_photos(db, user, {}, [_ref(base), _example(style)])
    assert (refs, made) == ([_ref(base), _example(style)], [])

    row, _ = _request(db, user, target="chat", session_id="sess-1", references=refs)
    card = chat_turn._references(db, row, {})
    assert [(r["id"], r["role"]) for r in card] == [(str(base.id), None), (str(style.id), "example")]
