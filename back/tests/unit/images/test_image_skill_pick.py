"""A picture asked with no skill named picks the user's fitting skills, as a chat turn does —
the Generate image window and an AI app's or the API's ``generate_image`` — from a catalog without the default
general skills (a post text's recipes and format), so a user with none of their own calls no model but for the
image defaults. ``generate.call_provider`` and the pick are patched; no network, no model."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.models.image_generation import ImageGeneration
from app.models.skill import Skill
from app.services.images import generate, jobs
from app.services.images import skills as image_skills
from app.services.images.models import IMAGE_MODELS
from app.services.videos import skills as video_skills
from tests.factories import auth_headers, make_credit_purchase, make_post, make_user
from tests.unit.mcp._media_support import encoded, store  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


@pytest.fixture()
def drawn(monkeypatch):
    state = {"prompts": []}

    def fake(prompt, model, aspect, **kw):
        state["prompts"].append(prompt)
        return generate.ProviderImage(data=encoded("PNG", (64, 64)), cost_usd=Decimal("0.0391"))

    monkeypatch.setattr(generate, "call_provider", fake)
    monkeypatch.setattr("app.services.images.prompt_writer.write", lambda *a, **k: None)
    return state


@pytest.fixture()
def picks(monkeypatch):
    state = {"calls": [], "answer": video_skills.Picked([], None, {})}

    def pick(words, skills, room, **kw):
        state["calls"].append({"words": words, "catalog": [s["slug"] for s in skills], **kw})
        return state["answer"]

    monkeypatch.setattr(video_skills, "pick", pick)
    return state


def _user(db):
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    return user


def _skill(db, user, slug, kind):
    row = Skill(id=uuid.uuid4(), user_id=user.id, name=slug.replace("-", " ").capitalize(), slug=slug, kind=kind,
                description=f"Use for {slug}.", instructions=f"Draw in {slug}.", is_default=False, order=0)
    db.add(row)
    db.commit()
    return row


def _window(client, user, post, monkeypatch, **over):
    enqueued: list[tuple] = []
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: enqueued.append((gid, kw)))
    body = {"post_id": str(post.id), "prompt": "a lime in flat pastel", "model": NANO.id, "aspect": "1:1",
            "idempotency_key": str(uuid.uuid4()), **over}
    started = client.post("/api/images/generate", headers=auth_headers(user), json=body)
    assert started.status_code == 202, started.text
    [(gid, kw)] = enqueued
    return uuid.UUID(gid), kw


def test_the_window_with_no_skill_picks_and_the_picked_skill_reaches_the_image_model(client, db, monkeypatch, drawn,
                                                                                     picks, store):
    user = _user(db)
    pastel = _skill(db, user, "flat-pastel", "image")
    _skill(db, user, "only-clips", "video")
    gid, kw = _window(client, user, make_post(db, user), monkeypatch)
    assert kw["auto_skills"] is True
    picks["answer"] = video_skills.Picked(["flat-pastel"], Decimal("0.0004"), {})

    assert jobs.run_generation(db, gid, **kw) == "succeeded"

    [call] = picks["calls"]
    assert call["words"] == "a lime in flat pastel" and call["asked"] == "image"
    assert call["purpose"] == image_skills.PICK_PURPOSE
    # The user's own and the image defaults; never a video one, nor a default post recipe or format.
    assert "flat-pastel" in call["catalog"] and "create-character" in call["catalog"]
    assert not {"only-clips", "post-from-link", "viral-post", "post-from-thoughts", "fix-format",
                "writing-style"} & set(call["catalog"])
    [sent] = drawn["prompts"]
    assert "Draw in flat-pastel." in sent
    db.expire_all()
    assert "Draw in flat-pastel." in db.get(ImageGeneration, gid).sent_prompt
    assert db.get(Skill, pastel.id).last_used_at is not None


def test_a_named_skill_is_never_added_to(client, db, monkeypatch, drawn, picks, store):
    user = _user(db)
    pastel = _skill(db, user, "flat-pastel", "image")
    gid, kw = _window(client, user, make_post(db, user), monkeypatch, skill_ids=[str(pastel.id)])
    assert "auto_skills" not in kw and kw["skill_ids"] == [str(pastel.id)]
    assert jobs.run_generation(db, gid, guidance=kw["guidance"], auto_skills=False) == "succeeded"
    assert picks["calls"] == [] and "Draw in flat-pastel." in drawn["prompts"][0]


def test_with_only_post_defaults_in_reach_no_model_is_called(db, picks, monkeypatch):
    """The catalog holds the image defaults and the user's own: with Create character and Create location off, nothing
    fits, no call."""
    user = _user(db)
    from app.services.skills import ensure_seeded

    ensure_seeded(db, user.id)
    db.query(Skill).filter(Skill.user_id == user.id, Skill.slug.in_(["create-character", "create-location"])).update(
        {"enabled": False})
    db.commit()
    chosen = image_skills.choose(db, user.id, "a lime")
    assert chosen == image_skills.Chosen() and picks["calls"] == []


def test_an_ai_apps_image_with_no_skill_asks_the_worker_to_pick(monkeypatch):
    from app.mcp import image_ops

    enqueued: list[dict] = []
    monkeypatch.setattr("app.tasks.images.generate_image.delay", lambda gid, **kw: enqueued.append(kw))
    row = type("Row", (), {"id": uuid.uuid4()})()
    image_ops._enqueue(None, row, {"skill_ids": []}, "", "mcp")
    image_ops._enqueue(None, row, {"skill_ids": ["x"]}, "- A: b", "mcp")
    assert enqueued[0] == {"source": "mcp", "auto_skills": True}
    assert "auto_skills" not in enqueued[1] and enqueued[1]["skill_ids"] == ["x"]
