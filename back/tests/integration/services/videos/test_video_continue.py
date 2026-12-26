"""(a 30 s ad as 15 s parts that read as one video): ``continue_video``
carries a clip on from its end. On Seedance the clip goes in as reference video 1, the prompt opens with the fixed
extend line and the body asks ``ratio: adaptive`` with no ``aspect_ratio`` (else the job fails, real call 12-09); on
Grok the clip's last frame is the start frame. The shape is the clip's; no model named: the clip's own model.
The provider and the prompt writer are stubbed (``test_video_skills_references``'s fixtures). No model call."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.video_generation import VideoGeneration
from app.services.videos import inputs, pipeline, prompt_writer
from app.services.videos.models import VIDEO_MODELS
from tests.integration.services.videos.test_video_skills_references import (  # noqa: F401  (fixtures)
    SEEDANCE, GROK, _ask, _funded, _video, provider, queue, r2,
)

pytestmark = pytest.mark.integration


@pytest.fixture()
def continues(monkeypatch, provider):
    """The writer told the clip continues an earlier one (``prompt_writer._continues_block``)."""
    seen = []

    def write(words, post_text=None, frames=(), **kw):
        seen.append(kw.get("continues", False))
        provider["writer"].append({"words": words, "references": kw.get("references", 0)})
        return prompt_writer.Written("She lifts the cup.", None)

    monkeypatch.setattr(prompt_writer, "write", write)
    return seen


def _clip(db, r2, user, seconds=5.0, width=480, height=854):
    clip = _video(db, r2, user, seconds)
    clip.width, clip.height = width, height
    db.commit()
    return clip


def _ref(clip) -> dict:
    return {"kind": "library", "id": str(clip.id)}


def test_a_seedance_continuation_extends_the_clip_as_reference_video_one(db, queue, provider, r2, continues):
    user = _funded(db)
    clip = _clip(db, r2, user)
    row, created = _ask(db, user, model=SEEDANCE.id, aspect="16:9", duration_s=4, continue_video=_ref(clip))
    assert created
    # The clip's shape, never the asked one; the clip first among the references, priced by its length.
    assert row.aspect == "9:16" and row.continue_ref == {**_ref(clip), "seconds": 5.0}
    assert [r["id"] for r in row.reference_videos] == [str(clip.id)]
    assert pipeline.run_submit(db, row.id) == "running"
    body = provider["submits"][0]
    assert "aspect_ratio" not in body and body["provider"]["options"]["byteplus"]["ratio"] == "adaptive"
    assert body["prompt"].startswith(SEEDANCE.continue_lead)
    assert [r["type"] for r in body["input_references"]] == ["video_url"]
    # The writer counts the user's own references only: the continued clip is not one it describes.
    assert provider["writer"][0]["references"] == 0 and continues == [True]


def test_no_resolution_named_takes_the_clips_own(db, queue, provider, r2):
    """QA of: a 480p clip's continuation quoted 720p by default — two sizes no copy-join takes."""
    user = _funded(db)
    clip = _clip(db, r2, user)
    # Two of the model's sizes are asked below, so one of them is never its default, whichever that is.
    happywan = VIDEO_MODELS["alibaba/happywan"]
    assert {"480p", "720p"} <= set(happywan.resolutions)
    row, _ = _ask(db, user, model=happywan.id, duration_s=4, resolution=None, continue_video=_ref(clip))
    assert row.resolution == "480p"
    other = _funded(db)
    clip720 = _clip(db, r2, other, width=720, height=1280)
    row, _ = _ask(db, other, model=happywan.id, duration_s=4, resolution=None, continue_video=_ref(clip720))
    assert row.resolution == "720p"
    third = _funded(db)
    row, _ = _ask(db, third, model=happywan.id, duration_s=4, resolution="480p",
                  continue_video=_ref(_clip(db, r2, third, width=720, height=1280)))
    assert row.resolution == "480p"  # a resolution they named stays


def _voice(db, r2, user, seconds=5.0):
    from app.models.media_asset import MediaAsset
    from app.services import r2_storage

    asset_id = uuid.uuid4()
    key = f"{user.id}/library/{asset_id}.mp3"
    r2.put_object(Bucket=r2_storage.settings.r2_bucket_name, Key=key, Body=b"voice")
    asset = MediaAsset(id=asset_id, user_id=user.id, r2_key=key, public_url=f"http://media/{key}", media_type="audio",
                       mime_type="audio/mpeg", file_size=5, file_name="v.mp3", status="uploaded",
                       duration_seconds=seconds)
    db.add(asset)
    db.commit()
    return asset


def _made_with_voice(db, r2, user, clip, voice):
    """Part 1: the generation that made ``clip``, its voice sample among its reference audios."""
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(_clip(db, r2, user)))
    row.status, row.asset_id = "succeeded", clip.id
    row.reference_audios = [{"kind": "library", "id": str(voice.id), "seconds": 5.0}]
    db.commit()


def test_a_seedance_continuation_keeps_the_voice_its_clip_was_made_with(db, queue, provider, r2):
    """A voice used in part 1 goes into the next parts too, so the voice stays the same."""
    user = _funded(db, credits=1000)
    clip, voice = _clip(db, r2, user), _voice(db, r2, user)
    _made_with_voice(db, r2, user, clip, voice)
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(clip))
    assert [a["id"] for a in row.reference_audios] == [str(voice.id)]
    # A voice given for this part replaces it; one deleted since leaves the part without it.
    other = _voice(db, r2, user)
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(clip),
                  reference_audios=[{"kind": "library", "id": str(other.id)}])
    assert [a["id"] for a in row.reference_audios] == [str(other.id)]
    db.delete(voice)
    db.commit()
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(clip))
    assert not row.reference_audios


def test_an_edits_laid_over_track_is_no_voice_to_carry(db, queue, provider, r2):
    """An edit stores its music or voice-over among reference_audios: never sent on as a voice."""
    user = _funded(db)
    clip, music = _clip(db, r2, user), _voice(db, r2, user)
    _made_with_voice(db, r2, user, clip, music)
    made = db.query(VideoGeneration).filter(VideoGeneration.asset_id == clip.id).one()
    made.model = "postory/edit"
    db.commit()
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(clip))
    assert not row.reference_audios


def test_a_grok_continuation_starts_on_the_clips_last_frame(db, queue, provider, r2, monkeypatch, continues):
    user = _funded(db)
    clip = _clip(db, r2, user, width=854, height=480)
    grabbed = []
    monkeypatch.setattr(pipeline, "last_frame", lambda db_, uid, c, aspect: grabbed.append((c.id, aspect)) or "data:x")
    row, _ = _ask(db, user, model=GROK.id, duration_s=1, continue_video=_ref(clip))
    assert row.aspect == "16:9" and row.reference_videos in (None, [])
    assert pipeline.run_submit(db, row.id) == "running"
    body = provider["submits"][0]
    assert [f["frame_type"] for f in body["frame_images"]] == ["first_frame"] and grabbed == [(clip.id, "16:9")]
    assert body["aspect_ratio"] == "16:9" and not body["prompt"].startswith(SEEDANCE.continue_lead) and continues == [True]


def test_the_writer_is_told_a_continuation_says_only_what_happens_next():
    told = prompt_writer.payload("she lifts the cup", None, (), continues=True)
    assert "continues an earlier clip" in told and "never a new setting" in told
    assert "continues an earlier clip" not in prompt_writer.payload("she lifts the cup", None, ())


def test_no_model_named_takes_the_clips_own(db, queue, provider, r2):
    user = _funded(db)
    clip = _clip(db, r2, user)
    first, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, reference_videos=[_ref(clip)])
    db.query(VideoGeneration).filter(VideoGeneration.id == first.id).update(
        {"status": "succeeded", "stored_asset_id": clip.id})
    db.commit()
    row, _ = _ask(db, user, model=None, duration_s=4, resolution="720p", continue_video=_ref(clip))
    assert row.model == SEEDANCE.id
    # The same library clip put on a draft (a new media id) is its library file's too.
    from app.models.post_media import PostMedia
    from tests.factories import make_post

    post = make_post(db, user)
    media = PostMedia(id=uuid.uuid4(), user_id=user.id, post_id=post.id, asset_id=clip.id, r2_key=clip.r2_key,
                      public_url=clip.public_url, media_type="video", mime_type="video/mp4", file_size=4,
                      file_name="clip.mp4", status="uploaded", width=480, height=854, duration_seconds=5.0)
    db.add(media)
    db.commit()
    row, _ = _ask(db, user, model=None, duration_s=4, resolution="720p",
                  continue_video={"kind": "post_media", "id": str(media.id)})
    assert row.model == SEEDANCE.id


def test_a_clip_of_a_retired_model_goes_on_with_its_stand_in_and_its_voice(db, queue, provider, r2):
    """Seedance 2.5 left the list for 2.6: its clip went on with the default model, its voice lost."""
    user = _funded(db, credits=1000)
    clip, voice = _clip(db, r2, user, width=720, height=1280), _voice(db, r2, user)
    _made_with_voice(db, r2, user, clip, voice)
    db.query(VideoGeneration).filter(VideoGeneration.asset_id == clip.id).one().model = "bytedance/seedance-2.5"
    db.commit()
    row, _ = _ask(db, user, model=None, duration_s=4, resolution="720p", continue_video=_ref(clip))
    assert row.model == "bytedance/seedance-2.6"
    assert [a["id"] for a in row.reference_audios] == [str(voice.id)]


def test_the_continuation_refusals(db, queue, provider, r2):
    user = _funded(db)
    clip, long_ = _clip(db, r2, user), _clip(db, r2, user, seconds=20.0)

    def refused(**over):
        with pytest.raises(HTTPException) as exc:
            _ask(db, user, **{"model": SEEDANCE.id, "duration_s": 4, "continue_video": _ref(clip), **over})
        return exc.value.detail["code"] if isinstance(exc.value.detail, dict) else exc.value.detail

    # On Grok it starts on the clip's last frame: no start frame of the user's beside it.
    assert refused(model=GROK.id, duration_s=1, start_ref={"kind": "library", "id": str(clip.id)}) in (
        "continue_with_start_frame", "frame_with_references")


def test_last_frame_is_taken_at_the_clips_end(db, r2, monkeypatch):
    user = _funded(db)
    clip = _clip(db, r2, user, seconds=6.5)
    from types import SimpleNamespace

    from app.services import video_frames
    from app.services.videos import frames
    from app.services.videos.references import VideoRef

    seen = {}
    monkeypatch.setattr(video_frames, "grab", lambda url, at: seen.setdefault("at", at) and SimpleNamespace(data=b"png"))
    monkeypatch.setattr(frames, "prepare_frame", lambda data, aspect: "data:image/png;base64,AA")

    assert inputs.last_frame(db, user.id, VideoRef("library", clip.id), "9:16").startswith("data:")
    assert seen["at"] == 6.5


def test_every_model_says_how_it_continues():
    from app.services.videos.models import continues_by, nearest_aspect

    for model in VIDEO_MODELS.values():
        how = continues_by(model)
        if model.subscription:
            assert how is None
        elif model.takes_reference_video:
            assert how == "reference"
    assert nearest_aspect(SEEDANCE, 480, 854) == "9:16" and nearest_aspect(SEEDANCE, 1920, 1080) == "16:9"
    assert nearest_aspect(SEEDANCE, None, 854) is None


def test_a_square_clip_keeps_its_resolution():
    """A 480p square Seedance clip is 640×640 and a 720p one 960×960; the short side alone
    read them as 720p and 1080p — a dearer continuation, unjoinable by copy."""
    from app.services.videos.models import nearest_resolution

    happywan, main = VIDEO_MODELS["alibaba/happywan"], VIDEO_MODELS["bytedance/seedance-2.6"]
    assert nearest_resolution(happywan, 640, 640) == "480p" and nearest_resolution(main, 960, 960) == "720p"
    assert nearest_resolution(main, 1080, 1080) == "1080p" and nearest_resolution(main, 640, 640) == "720p"
    assert nearest_resolution(happywan, 480, 854) == "480p" and nearest_resolution(main, 1280, 720) == "720p"
    assert nearest_resolution(GROK, 400, 736) == "480p"


def test_a_clip_past_15_s_is_continued_from_its_last_15_s(db, queue, provider, r2, continues, monkeypatch):
    """"…" — a 20 s clip goes to
    Seedance as its last 15 s, priced as 15 s of reference; a 15 s part stored 15.07 s goes whole."""
    from app.services.videos import references

    user, other = _funded(db), _funded(db)
    long_, fifteen = _clip(db, r2, user, seconds=20.0), _clip(db, r2, other, seconds=15.072)
    cuts = []
    monkeypatch.setattr(references, "_tail", lambda uid, url, start, seconds: cuts.append((start, seconds))
                        or "https://cut.test/tail.mp4")
    row, _ = _ask(db, user, model=SEEDANCE.id, duration_s=4, continue_video=_ref(long_))
    assert row.reference_videos == [{**_ref(long_), "seconds": 15.0, "start": 5.0}]
    whole, _ = _ask(db, other, model=SEEDANCE.id, duration_s=4, continue_video=_ref(fifteen))
    assert row.price_credits <= whole.price_credits  # 15 s of reference (15.07 s bills a 16th second)
    assert whole.reference_videos == [{**_ref(fifteen), "seconds": 15.072}]
    assert pipeline.run_submit(db, row.id) == "running"
    assert cuts == [(5.0, 15.0)]
    assert provider["submits"][-1]["input_references"][0]["video_url"]["url"] == "https://cut.test/tail.mp4"


def test_happywan_continues_a_voiced_clip_alone_so_it_extends(db, queue, provider, r2, continues):
    """A sample beside the clip makes HappyWan's request a plain reference one, which started the scene over (two real
    clips of two): a continuation carries part 1's sample to Seedance, never to a model with its own task."""
    happywan, user = VIDEO_MODELS["alibaba/happywan"], _funded(db)
    clip = _clip(db, r2, user)
    _made_with_voice(db, r2, user, clip, _voice(db, r2, user))
    db.query(VideoGeneration).filter(VideoGeneration.asset_id == clip.id).one().model = happywan.id
    db.commit()
    row, _ = _ask(db, user, model=happywan.id, duration_s=4, continue_video=_ref(clip))
    assert not row.reference_audios
    assert pipeline.run_submit(db, row.id) == "running"
    body = provider["submits"][-1]
    assert body["task"] == "extend" and [r["type"] for r in body["input_references"]] == ["video_url"]


def test_the_line_before_a_continuation_says_which_way_time_goes():
    """Told to keep the clip's framing and camera, Seedance 2.5 walked a moving person back to the clip's first frame:
    the line says forward, from the last frame on, and never asks for the clip's own framing."""
    for model in (SEEDANCE, VIDEO_MODELS["alibaba/happywan"]):
        assert "forward in time" in model.continue_lead and "never rewind" in model.continue_lead
        assert "same people, place and light" in model.continue_lead and "light, framing" not in model.continue_lead
