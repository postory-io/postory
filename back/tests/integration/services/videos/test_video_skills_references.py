"""(S7 + S8): an AI video's skills and its reference videos.

A video skill reaches a clip by ``/slug`` in its words, by the request's ids and, on a
chat's video, by the router (``videos.skills.pick``); its instructions go to the prompt
writer; the row keeps those applied. An image skill never reaches a video, a video skill
never a chat turn's catalog. S8: an element may hold a library video (kept from
cleanup); ``@slug`` brings it to a Seedance clip as a reference; the refusals; the price
with the reference's seconds; ``request_body``'s ``input_references``; a storage URL that is
not HTTPS fails the row before anything is submitted. ``generate`` and the prompt writer are
stubbed; R2 is moto. No model call.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.agents.shared.turn_skills import APPLIED_KINDS, IMAGE_KINDS, user_entries
from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.models.skill import Skill
from app.models.video_generation import VideoGeneration
from app.services import r2_storage
from app.services.skills import catalog, resolve_skills
from app.services.videos import generate, jobs, pipeline, prompt_writer
from app.services.videos import skills as video_skills
from app.services.videos.generate import JobStatus
from app.services.videos.models import VIDEO_MODELS, catalogue, price_credits
from tests.factories import auth_headers, make_credit_purchase, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

GROK = VIDEO_MODELS["x-ai/grok-imagine-video-1.5-lite"]
SEEDANCE = VIDEO_MODELS["bytedance/seedance-2.6-flash"]


@pytest.fixture()
def queue(monkeypatch):
    q = {"submit": [], "poll": []}
    monkeypatch.setattr(jobs, "enqueue_submit", lambda gid, **kw: q["submit"].append((str(gid), kw)))
    monkeypatch.setattr(jobs, "enqueue_poll", lambda gid, countdown: q["poll"].append(str(gid)))
    return q


@pytest.fixture()
def provider(monkeypatch):
    state = {"submits": [], "writer": [], "picks": [], "pick": video_skills.Picked([], None)}

    def submit(body):
        state["submits"].append(body)
        return "job-1"

    def write(words, post_text=None, frames=(), *, skills=(), references=0, **_):
        state["writer"].append({"words": words, "skills": [s.get("slug") for s in skills],
                                "instructions": [s.get("instructions") for s in skills], "references": references})
        return prompt_writer.Written("A slow zoom on a cat.", Decimal("0.001"))

    def pick(words, skills, room):
        state["picks"].append({"words": words, "catalog": [s["slug"] for s in skills], "room": room})
        return state["pick"]

    monkeypatch.setattr(generate, "submit", submit)
    monkeypatch.setattr(generate, "status", lambda job_id: JobStatus("in_progress", None, None, None))
    monkeypatch.setattr(prompt_writer, "write", write)
    monkeypatch.setattr(video_skills, "pick", pick)
    return state


def _funded(db, credits=200):
    user = make_user(db)
    make_credit_purchase(db, user, credits=credits)
    return user


def _skill(db, user, slug, kind, *, enabled=True, always=False):
    row = Skill(id=uuid.uuid4(), user_id=user.id, name=slug.replace("-", " ").capitalize(), slug=slug, kind=kind,
                description=f"Use for {slug}.", instructions=f"Do {slug}.", always=always, is_default=False,
                enabled=enabled, order=0)
    db.add(row)
    db.commit()
    return row


def _video(db, r2, user, seconds=5.0, *, media_type="video") -> MediaAsset:
    asset_id = uuid4()
    ext, mime = ("mp4", "video/mp4") if media_type == "video" else ("jpg", "image/jpeg")
    key = f"{user.id}/library/{asset_id}.{ext}"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"clip")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}",
                       media_type=media_type, mime_type=mime, file_size=4, file_name=f"c.{ext}", status="uploaded",
                       duration_seconds=seconds if media_type == "video" else None)
    db.add(asset)
    db.commit()
    return asset


def _ask(db, user, **over):
    args = dict(model=GROK.id, prompt="a cat on a desk", aspect="1:1", duration_s=1,
                resolution="720p" if "seedance" in str(over.get("model")) else "480p",
                idempotency_key=uuid.uuid4())
    args.update(over)
    return jobs.request_generation(db, user, **args)


def _flash(db, user, **over):
    return _ask(db, user, **{"model": SEEDANCE.id, "aspect": "9:16", "duration_s": 4, **over})


def _code(exc: HTTPException) -> str:
    return exc.detail["code"] if isinstance(exc.detail, dict) else getattr(exc, "code", None)


def _https(monkeypatch):
    urls = []

    def presign(key, expires_in=3600):
        urls.append((key, expires_in))
        return f"https://r2.example/{key}?sig=1"

    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", presign)
    return urls


# --------------------------------------------------------------------------- skills


def test_a_typed_video_skill_reaches_the_writer_and_the_row_an_image_skill_never(db, queue, provider):
    user = _funded(db)
    _skill(db, user, "slow-zoom", "video")
    _skill(db, user, "hook-first", "general")
    _skill(db, user, "quote-card", "image")
    row, created = _ask(db, user, prompt="/slow-zoom /hook-first /quote-card a cat on a desk")
    assert created
    assert [s["slug"] for s in row.skills] == ["slow-zoom", "hook-first"]
    assert pipeline.run_submit(db, row.id) == "running"
    call = provider["writer"][0]
    assert call["skills"] == ["slow-zoom", "hook-first"]
    assert call["instructions"] == ["Do slow-zoom.", "Do hook-first."]
    # The slugs of the skills applied leave the words; the image skill's stays as typed text.
    assert "/slow-zoom" not in call["words"] and "/hook-first" not in call["words"] and "a cat on a desk" in call["words"]
    db.expire_all()
    done = db.get(VideoGeneration, row.id)
    assert done.sent_prompt == "A slow zoom on a cat." and provider["submits"][0]["prompt"] == done.sent_prompt
    assert [(s["slug"], s["auto"]) for s in done.skills] == [("slow-zoom", False), ("hook-first", False)]
    # A dialog's clip is no chat's: the router is never asked.
    assert provider["picks"] == [] and queue["submit"][0][1] == {}


def test_the_requests_own_ids_apply_and_a_wrong_kind_or_turned_off_one_is_dropped(db, queue, provider):
    user = _funded(db)
    video, image = _skill(db, user, "slow-zoom", "video"), _skill(db, user, "quote-card", "image")
    off = _skill(db, user, "old-look", "video", enabled=False)
    row, _ = _ask(db, user, prompt="a cat", skill_ids=[video.id, image.id, off.id])
    assert [s["id"] for s in row.skills] == [str(video.id)]


def test_a_picked_clip_asks_the_router_over_general_and_video_skills_only(db, queue, provider):
    """The pick reads every skill of these kinds that is on, but an ``always`` one, which joins every clip."""
    user = _funded(db)
    _skill(db, user, "slow-zoom", "video")
    _skill(db, user, "cinematic", "video")
    _skill(db, user, "quote-card", "image")
    _skill(db, user, "no-auto", "video", always=True)
    _skill(db, user, "old-look", "video", enabled=False)
    _skill(db, user, "brand-tone", "general")
    row, _ = _ask(db, user, prompt="/slow-zoom a cat", auto_skills=True)
    assert queue["submit"][0][1] == {"auto_skills": True}
    provider["pick"] = video_skills.Picked(["cinematic"], Decimal("0.0004"), {})
    assert pipeline.run_submit(db, row.id, auto_skills=True) == "running"
    catalog = provider["picks"][0]["catalog"]
    assert "cinematic" in catalog and "quote-card" not in catalog and "no-auto" not in catalog
    assert "old-look" not in catalog and "brand-tone" in catalog  # the user's own general one that is on, too
    # Never a default general one (a post text's recipe or format)
    assert not {"post-from-link", "viral-post", "post-from-thoughts", "fix-format"} & set(catalog)
    assert "slow-zoom" not in catalog  # already applied
    assert provider["writer"][0]["skills"] == ["slow-zoom", "no-auto", "cinematic"]  # the always one joins
    db.expire_all()
    done = db.get(VideoGeneration, row.id)
    assert [(s["slug"], s["auto"]) for s in done.skills] == [
        ("slow-zoom", False), ("no-auto", True), ("cinematic", True)]
    assert done.provider_cost_usd == Decimal("0.0014")  # the writer's and the router's


def test_a_skill_deleted_before_the_submit_applies_no_more(db, queue, provider):
    user = _funded(db)
    skill = _skill(db, user, "slow-zoom", "video")
    row, _ = _ask(db, user, prompt="/slow-zoom a cat")
    db.delete(skill)
    db.commit()
    assert pipeline.run_submit(db, row.id) == "running"
    assert provider["writer"][0]["skills"] == []
    db.expire_all()
    assert db.get(VideoGeneration, row.id).skills is None


def test_image_work_never_sees_a_video_skill_and_a_chat_turn_does(db):
    """A chat turn applies video skills (its video offer takes them); image work never does."""
    user = make_user(db)
    video, general = _skill(db, user, "slow-zoom", "video"), _skill(db, user, "hook-first", "general")
    chat = {c["slug"] for c in catalog(db, user.id, kinds=APPLIED_KINDS)}
    pictures = {c["slug"] for c in catalog(db, user.id, kinds=IMAGE_KINDS)}
    assert {"hook-first", "slow-zoom"} <= chat
    assert "hook-first" in pictures and "slow-zoom" not in pictures
    rows = resolve_skills(db, user.id, [video.id, general.id])
    assert [e["slug"] for e in user_entries(db, user.id, rows)] == ["slow-zoom", "hook-first"]
    assert [e["slug"] for e in user_entries(db, user.id, rows, kinds=IMAGE_KINDS)] == ["hook-first"]


def test_the_generation_answers_its_skills_and_references(client, db, queue, provider, r2):
    user = _funded(db)
    _skill(db, user, "slow-zoom", "video")
    clip = _video(db, r2, user, 3.2)
    resp = client.post("/api/videos/generate", headers=auth_headers(user), json={
        "model": SEEDANCE.id, "prompt": "/slow-zoom a cat", "aspect": "9:16", "duration_s": 4, "resolution": "720p",
        "idempotency_key": str(uuid.uuid4()), "reference_videos": [{"kind": "library", "id": str(clip.id)}],
    })
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert [s["slug"] for s in body["skills"]] == ["slow-zoom"]
    assert body["reference_videos"] == [{"kind": "library", "id": str(clip.id), "seconds": 3.2}]
    assert body["price_credits"] == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                                  reference_seconds=4)
    again = client.get(f"/api/videos/generations/{body['id']}", headers=auth_headers(user)).json()
    assert again["skills"] == body["skills"] and again["reference_videos"] == body["reference_videos"]


def test_the_window_picks_only_when_no_skill_is_named(client, db, queue, provider):
    """The Generate video window's clip with no skill named lets the router pick, as a chat's."""
    user = _funded(db)
    _skill(db, user, "slow-zoom", "video")
    for prompt in ("a cat", "/slow-zoom a cat"):
        resp = client.post("/api/videos/generate", headers=auth_headers(user), json={
            "model": SEEDANCE.id, "prompt": prompt, "aspect": "9:16", "duration_s": 4, "resolution": "720p",
            "idempotency_key": str(uuid.uuid4())})
        assert resp.status_code == 202, resp.text
    assert [kw for _gid, kw in queue["submit"]] == [{"auto_skills": True}, {}]


# --------------------------------------------------------------------------- elements videos


def test_a_element_holds_a_video_kept_from_cleanup(client, db, r2):
    user = make_user(db)
    clip = _video(db, r2, user)
    made = client.post("/api/elements", headers=auth_headers(user),
                       json={"name": "Promo", "slug": "promo", "category": "other", "asset_ids": [str(clip.id)]})
    assert made.status_code == 201, made.text
    assert made.json()["images"][0] | {"url": None} == {
        "asset_id": str(clip.id), "url": None, "width": None, "height": None, "alt_text": None, "available": True,
        "media_type": "video", "duration_seconds": 5.0, "file_name": "c.mp4"}
    refused = client.delete(f"/api/media-library/{clip.id}", headers=auth_headers(user))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "asset_in_use"


def test_a_element_slug_brings_its_video_to_a_seedance_clip_only(db, queue, provider, r2):
    user = _funded(db)
    clip, photo = _video(db, r2, user, 5.0), _video(db, r2, user, media_type="image")
    db.add(Element(user_id=user.id, name="Promo", slug="promo", text="Our promo look",
                     asset_ids=[str(clip.id), str(photo.id)], order=0))
    db.commit()
    row, _ = _flash(db, user, prompt="@promo a cat")
    assert row.reference_videos == [{"kind": "library", "id": str(clip.id), "seconds": 5.0}]
    assert row.price_credits == price_credits(SEEDANCE, resolution="720p", aspect="9:16", seconds=4, sound=True,
                                              reference_seconds=5)
    # A model that takes none ignores an item's video (the words still bring its text).
    grok, _ = _ask(db, user, prompt="@promo a cat")
    assert grok.reference_videos is None


def test_a_element_video_explicit_too_counts_once(db, queue, provider, r2):
    user = _funded(db)
    clip = _video(db, r2, user, 5.0)
    db.add(Element(user_id=user.id, name="Promo", slug="promo", text="", asset_ids=[str(clip.id)], order=0))
    db.commit()
    row, _ = _flash(db, user, prompt="@promo a cat", reference_videos=[{"kind": "library", "id": str(clip.id)}])
    assert len(row.reference_videos) == 1


# --------------------------------------------------------------------------- refusals and price


def test_the_reference_refusals(db, queue, provider, r2):
    user = _funded(db)
    short, long_ = _video(db, r2, user, 4.0), _video(db, r2, user, 12.0)
    photo = _video(db, r2, user, media_type="image")
    other = _video(db, r2, make_user(db), 2.0)

    def refused(**over):
        with pytest.raises(HTTPException) as exc:
            over.setdefault("model", SEEDANCE.id)
            _flash(db, user, **over)
        db.rollback()
        return _code(exc.value)

    ref = lambda a: {"kind": "library", "id": str(a.id)}  # noqa: E731
    assert refused(model=GROK.id, aspect="1:1", duration_s=1, reference_videos=[ref(short)]) == "reference_not_supported"
    assert refused(reference_videos=[ref(short)] * 1 + [ref(_video(db, r2, user, 1.0)) for _ in range(3)]) \
        == "too_many_references"
    assert refused(reference_videos=[ref(short), ref(long_)]) == "reference_too_long"
    assert refused(reference_videos=[ref(photo)]) == "reference_not_video"
    assert refused(reference_videos=[ref(other)]) == "reference_unavailable"
    assert refused(reference_videos=[{"kind": "library", "id": "nope"}]) == "reference_unavailable"
    assert db.query(VideoGeneration).filter(VideoGeneration.user_id == user.id).count() == 0


# --------------------------------------------------------------------------- the submit


def test_request_body_carries_the_references_and_a_model_without_them_refuses():
    body = generate.request_body(SEEDANCE, prompt="p", aspect="9:16", seconds=4, resolution="720p", sound=True,
                                 references=["https://r2.example/a.mp4"])
    assert body["input_references"] == [{"type": "video_url", "video_url": {"url": "https://r2.example/a.mp4"}}]
    assert "input_references" not in generate.request_body(SEEDANCE, prompt="p", aspect="9:16", seconds=4,
                                                           resolution="720p", sound=True)
    with pytest.raises(ValueError):
        generate.request_body(GROK, prompt="p", aspect="1:1", seconds=1, resolution="480p", sound=True,
                              references=["https://r2.example/a.mp4"])


def test_the_submit_sends_a_presigned_https_url(db, queue, provider, r2, monkeypatch):
    user = _funded(db)
    clip = _video(db, r2, user, 5.0)
    urls = _https(monkeypatch)
    row, _ = _flash(db, user, reference_videos=[{"kind": "library", "id": str(clip.id)}])
    assert pipeline.run_submit(db, row.id) == "running"
    assert urls == [(clip.r2_key, 7200)]
    assert provider["submits"][0]["input_references"] == [
        {"type": "video_url", "video_url": {"url": f"https://r2.example/{clip.r2_key}?sig=1"}}]
    assert provider["writer"][0]["references"] == 1


def test_storage_without_https_sends_the_clip_through_fals_storage(db, queue, provider, r2, monkeypatch):
    """A local stack's MinIO answers http://, out of the provider's reach: the clip goes on fal's storage."""
    from app.services.videos import fal

    user = _funded(db)
    clip = _video(db, r2, user, 5.0)
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key, expires_in=3600: f"http://minio/{key}")
    monkeypatch.setattr(r2_storage, "download_fileobj", lambda key, fh: fh.write(b"clip"))
    put = []
    monkeypatch.setattr(fal, "upload", lambda path, mime="video/mp4": put.append(mime) or "https://fal.example/c.mp4")
    row, _ = _flash(db, user, reference_videos=[{"kind": "library", "id": str(clip.id)}])
    assert pipeline.run_submit(db, row.id) == "running"
    assert len(put) == 1
    assert provider["submits"][0]["input_references"] == [
        {"type": "video_url", "video_url": {"url": "https://fal.example/c.mp4"}}]


def test_a_reference_deleted_before_the_submit_fails_the_row(db, queue, provider, r2, monkeypatch):
    user = _funded(db)
    clip = _video(db, r2, user, 5.0)
    _https(monkeypatch)
    row, _ = _flash(db, user, reference_videos=[{"kind": "library", "id": str(clip.id)}])
    db.get(MediaAsset, clip.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    assert pipeline.run_submit(db, row.id) == "failed"
    db.expire_all()
    assert db.get(VideoGeneration, row.id).error_code == "reference_unavailable" and provider["submits"] == []
