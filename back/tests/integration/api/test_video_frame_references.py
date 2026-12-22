"""(measured 12-03 on Seedance 2.0 Fast and 2.5 Flash): with a start or end frame, Seedance drops
``input_references`` unsaid — a reference photo's logo is not drawn, a reference video is not billed. So a frame
and references the user gave never go together, on every surface: the web start (``POST /api/videos/generate``)
refuses ``frame_with_references`` before any row or charge; the chat agent starts nothing paid and offers the
ways out; Video N's own references give way to its frame, said; a ``@slug`` item's videos beside a frame are
left out, said. ``generate`` and the prompt writer are stubbed (``test_video_chat``'s fixtures). No model call.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.element import Element
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    Chat, chat, fake_adk, fake_redis, provider, queue, r2, read,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    CONFIRM, PRESS_GENERATE, asked, dispatched, no_skill_router, offers, photo, rows, run, turn_state,
)
from tests.integration.services.videos.test_video_skills_references import _video

pytestmark = pytest.mark.integration

FAST = "bytedance/seedance-2.5-draft"  # the Seedance that makes 480p
MAIN = "bytedance/seedance-2.6"
PILL = {"model": FAST, "aspect": "9:16", "duration_s": 4, "resolution": "480p"}
WORDS = "a cat surfs, the logo on the board"


def test_the_web_start_refuses_a_frame_with_reference_photos_or_videos(client, db, user, as_user, chat: Chat, r2):
    sid = chat.seed()
    start, logo = photo(db, user, session_id=sid), photo(db, user, session_id=sid)
    clip = _video(db, r2, user, seconds=3.0)
    base = {"model": FAST, "prompt": WORDS, "aspect": "9:16", "duration_s": 4, "resolution": "480p",
            "target": "chat", "session_id": sid}
    for extra in ({"start_frame": {"kind": "chat_photo", "id": start},
                   "reference_photos": [{"kind": "chat_photo", "id": logo}]},
                  {"end_frame": {"kind": "chat_photo", "id": start},
                   "reference_videos": [{"kind": "library", "id": str(clip.id)}]}):
        refused = client.post("/api/videos/generate", headers=as_user,
                              json={**base, **extra, "idempotency_key": str(uuid.uuid4())})
        assert refused.status_code == 422 and refused.json()["detail"] == {"code": "frame_with_references"}, \
            refused.text
    assert rows(db, user) == []
    # Either alone starts.
    alone = client.post("/api/videos/generate", headers=as_user, json={
        **base, "reference_photos": [{"kind": "chat_photo", "id": logo}], "idempotency_key": str(uuid.uuid4())})
    assert alone.status_code == 202, alone.text


def test_the_agent_starts_nothing_for_a_start_photo_and_a_logo_and_offers_both_ways(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    start, logo = photo(db, user), photo(db, user)
    asked(client, sid, as_user, message=WORDS, pill=PILL, photos=[start, logo])
    state = turn_state(chat, sid, WORDS)
    result = run(state, prompt=WORDS, quote="a cat surfs", start_photo=1, reference_photos=[2])
    assert (result.ok, result.code) == (False, "frame_with_references")
    assert result.text == (
        "A video can't start on Photo 1 and also put Photo 2 into the scene: the frame wins and Photo 2 would be "
        "left out. I can make the scene with Photo 2 in it and no start photo, or first draw a start frame with it "
        "in it and bring that to life. Pick one below.")
    assert rows(db, user) == [] and chat.queue["submit"] == []
    [card] = offers(state)  # its two buttons; nothing started
    assert card["video"]["generation"]["error_code"] == "frame_with_references"
    assert card["video"]["start_frame"]["id"] == start and [p["id"] for p in card["video"]["reference_photos"]] == [logo]

    # No frame named: every photo goes into the scene on Seedance (was: the other photo
    # the frame and the same refusal) — its card to check, nothing started.
    result = run(state, prompt=WORDS, quote="a cat surfs", reference_photos=[2])
    assert (result.ok, result.text) == (True, CONFIRM)
    offered = offers(state)[-1]["video"]
    assert offered["model"] == FAST and offered.get("start_frame") is None
    assert sorted(p["id"] for p in offered["reference_photos"]) == sorted([start, logo])
    assert rows(db, user) == [] and chat.queue["submit"] == []
    # The logo alone: the card to check, no frame.
    alone = chat.seed()
    asked(client, alone, as_user, message=WORDS, pill=PILL, photos=[photo(db, user)])
    state = turn_state(chat, alone, WORDS)
    assert run(state, prompt=WORDS, quote="a cat surfs", reference_photos=[1]).text == CONFIRM


def test_the_pills_reference_video_and_a_start_photo_start_nothing_and_offer_both_ways(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    clip = _video(db, r2, user, seconds=3.0)
    sid = chat.seed()
    asked(client, sid, as_user, message="make it like this", photos=[photo(db, user)],
          pill={**PILL, "reference_videos": [{"kind": "library", "id": str(clip.id)}]})
    state = turn_state(chat, sid, "make it like this")
    result = run(state, prompt="a cat surfs", quote="make it like this")
    assert (result.ok, result.code) == (False, "frame_with_references")
    assert result.text == (
        "A video can't start on Photo 1 and also follow a reference video: the frame wins and the reference would "
        "be left out. I can make it follow the reference video with no start photo, or start on Photo 1 without "
        "the reference. Which would you like?")
    assert rows(db, user) == [] and offers(state) == []


def test_a_slug_items_video_beside_the_agents_frame_is_left_out_and_said(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    clip = _video(db, r2, user, seconds=3.0)
    db.add(Element(user_id=user.id, name="Promo", slug="promo", text="", asset_ids=[str(clip.id)], order=0))
    db.commit()
    sid = chat.seed()
    asked(client, sid, as_user, message="bring it to life in our look", pill=PILL, photos=[photo(db, user)])
    state = turn_state(chat, sid, "bring it to life in our look")
    result = run(state, prompt="the cup steams @promo", quote="bring it to life")
    assert result.ok is True, result.text
    assert result.text.startswith("It starts on a photo, so @promo's videos are left out")
    [card] = offers(state)
    assert card["video"]["start_frame"] is not None and card["video"]["reference_videos"] == []


# ─── a remake of Video N (``from_video``): this ask's reference is judged before Video N's inputs are inherited ──
def _remake_turn(client, chat: Chat, sid, as_user, row, message, pill, photos=()):
    from app.services.chat_attachments import registry
    from app.services.task_redis import clear_task_keys

    clear_task_keys(str(row.user_id), sid)
    asked(client, sid, as_user, message=message, pill=pill, photos=list(photos))
    state = turn_state(chat, sid, message)
    entries = state.setdefault(registry.REGISTRY_KEY, [])
    if not any(str(e.get("id")) == str(row.chat_attachment_id) for e in entries):
        entries.append({"id": str(row.chat_attachment_id), "n": 2, "mime": "video/mp4", "ai_video": True})
    return state


def test_a_remake_with_the_pills_reference_and_a_new_start_photo_is_refused_with_both_ways(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    """Video 2 in the chat, the pill's reference video and a new photo to start on. The remake took Video
    2's settings, dropped the pill's reference unsaid and offered a card with none ("starts on Video 2's photo")."""
    from tests.integration.api.test_video_edit_agent import made_video

    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)
    clip = _video(db, r2, user, seconds=3.0)
    words = "make a new one that follows the reference video and starts on this photo"
    state = _remake_turn(client, chat, sid, as_user, first, words,
                         {**PILL, "reference_videos": [{"kind": "library", "id": str(clip.id)}]},
                         photos=[photo(db, user)])
    result = run(state, prompt="a cup of coffee", quote=words, from_video=2, model="seedance-2.6",
                 model_quote="Seedance 2.6")
    assert (result.ok, result.code) == (False, "frame_with_references"), result.text
    assert "also follow a reference video" in result.text and "Which would you like?" in result.text
    assert "Video 2's photo" not in result.text
    assert [c for c in offers(state) if c["video"].get("confirm")] == [] and len(rows(db, user)) == 1


def test_a_remake_with_the_pills_reference_follows_it_and_video_ns_start_photo_gives_way(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    from tests.integration.api.test_video_edit_agent import made_video

    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)  # Video 2 was made from a start photo
    clip = _video(db, r2, user, seconds=3.0)
    words = "redo Video 2 following the reference video"
    state = _remake_turn(client, chat, sid, as_user, first, words,
                         {**PILL, "reference_videos": [{"kind": "library", "id": str(clip.id)}]})
    result = run(state, prompt="a cup of coffee", quote=words, from_video=2, model="seedance-2.6",
                 model_quote="Seedance 2.6")
    assert result.ok is True, result.text
    assert "Video 2's start photo is left out: a video that follows a reference video doesn't start on one." \
        in result.text
    [card] = [c for c in offers(state) if c["video"].get("confirm")]  # Video 2's own card is the other one
    assert card["video"]["start_frame"] is None
    assert [r["id"] for r in card["video"]["reference_videos"]] == [str(clip.id)]  # the pill's, not Video 2's clip


def test_a_grok_videos_remake_with_the_pills_seedance_reference_and_a_new_photo_starts_nothing(
    client, db, user, as_user, chat: Chat, dispatched, r2,
):
    """Round 2: Video 2 made on Grok, the pill Seedance (then 2.0 Fast) with a reference video, a photo to start
    on, no model in the words. The remake took Video 2's Grok, left the reference out and started at once (14
    credits, no Generate). The pill's reference comes with the pill's model: the pair is refused, nothing paid."""
    from tests.integration.api.test_video_edit_agent import made_video

    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)  # Grok, 1 s, 1:1
    clip = _video(db, r2, user, seconds=3.0)
    words = "make a new one that follows the reference video and starts on this photo"
    pill = {**PILL, "reference_videos": [{"kind": "library", "id": str(clip.id)}]}
    state = _remake_turn(client, chat, sid, as_user, first, words, pill, photos=[photo(db, user)])
    result = run(state, prompt="a cup of coffee", quote=words, from_video=2)
    assert (result.ok, result.code) == (False, "frame_with_references"), result.text
    assert "also follow a reference video" in result.text
    assert [c for c in offers(state) if c["video"].get("confirm")] == []
    assert len(rows(db, user)) == 1 and len(chat.queue["submit"]) == 1  # only Video 2's own

    # No new photo: the card to check on the pill's model, following the pill's reference; nothing started.
    state = _remake_turn(client, chat, sid, as_user, first, "redo Video 2 following the reference video", pill)
    result = run(state, prompt="a cup of coffee", quote="redo Video 2 following the reference video", from_video=2)
    assert result.ok is True and result.text.endswith(PRESS_GENERATE), result.text
    [card] = [c for c in offers(state) if c["video"].get("confirm")]
    assert card["video"]["model"] == FAST and card["video"]["start_frame"] is None
    assert [r["id"] for r in card["video"]["reference_videos"]] == [str(clip.id)]
    assert len(rows(db, user)) == 1

    # Words naming a model still win: Grok leaves the reference out, said.
    state = _remake_turn(client, chat, sid, as_user, first, "redo Video 2 on grok", pill)
    result = run(state, prompt="a cup of coffee", quote="redo Video 2 on grok", from_video=2,
                 model="grok-imagine-lite", model_quote="grok")
    assert "doesn't follow a reference video, so I left it out" in result.text, result.text


def test_a_seedance_videos_remake_with_no_pill_pick_stays_on_seedance_and_starts_nothing(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """A pill the user never set sends no model (``videoDefaults``): the server's default (HappyWan since
    12-13) never moves Video N's remake off its own model — here Seedance 2.6."""
    from tests.integration.api.test_video_edit_agent import made_video

    sid = chat.seed()
    first, start = made_video(client, db, user, as_user, chat, sid)
    first.model, first.duration_s, first.aspect = MAIN, 4, "9:16"
    db.commit()
    state = _remake_turn(client, chat, sid, as_user, first, "redo Video 2 at night", None)
    result = run(state, prompt="a cup of coffee at night", quote="redo Video 2 at night", from_video=2)
    assert result.ok is True and result.text.endswith(PRESS_GENERATE), result.text
    [card] = [c for c in offers(state) if c["video"].get("confirm")]
    assert card["video"]["model"] == MAIN and card["video"]["start_frame"]["id"] == start
    assert len(rows(db, user)) == 1
