"""The agent remakes a chat video ("redo Video 2 at night") and a post video's Edit
keeps its swap.

* ``from_video``: the video action starts from chat Video N — its model, settings, frames and the
  user's own skills; the pill's settings stand aside; on a model that takes a reference video, the clip itself
  is the reference (``chat_video``), and Seedance's offer is still checked before it starts.
* ``video_defaults.replace_post_id`` / ``replace_media_id`` (a post video's Edit): the new clip goes on that post
  and takes the place of its video, as the card's Regenerate did.

The provider and the prompt writer are stubbed (``test_video_chat``'s fixtures). No model call.
"""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.video_adapters import check_video
from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
from app.models.video_generation import VideoGeneration
from app.services.chat_attachments import registry
from tests.factories import make_post, make_post_media
from tests.factories.adk_sessions import make_session_post
from tests.factories.skills import make_skills
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    GROK, Chat, chat, fake_adk, fake_redis, provider, queue, r2,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    PILL, PRESS_GENERATE, SEEDANCE, WRITTEN, asked, dispatched, no_skill_router, offers, photo, rows, run, turn_state,
)

pytestmark = pytest.mark.integration


def made_video(client, db, user, as_user, chat: Chat, sid: str):
    """Video 2 of the chat: made by the agent from Photo 1 with the user's /slug skill, Grok 1 s 1:1 480p."""
    start = photo(db, user)
    asked(client, sid, as_user, photos=[start])
    state = turn_state(chat, sid)
    assert run(state, prompt="a cup of coffee", quote="create a 1 second video").ok
    [row] = rows(db, user)
    chat.submit(row)
    row = chat.finish(row)
    assert row.chat_attachment_id is not None
    noir, pick = make_skills(db, user.id, "noir", "router-pick")
    row.skills = [{"id": str(noir.id), "slug": "noir", "name": "Noir"},
                  {"id": str(pick.id), "slug": "router-pick", "name": "Pick", "auto": True}]
    db.commit()
    return row, start


def next_turn(client, chat: Chat, sid, as_user, row, message, pill):
    """The next message's agent turn, Video 2 listed in the chat (the first turn's end frees the chat)."""
    from app.services.task_redis import clear_task_keys

    clear_task_keys(str(row.user_id), sid)
    asked(client, sid, as_user, message=message, pill=pill)
    state = turn_state(chat, sid, message)
    entries = state.setdefault(registry.REGISTRY_KEY, [])
    if not any(str(e.get("id")) == str(row.chat_attachment_id) for e in entries):
        entries.append({"id": str(row.chat_attachment_id), "n": 2, "mime": "video/mp4", "ai_video": True})
    return state


def test_redo_video_n_starts_from_its_inputs_and_not_the_pill(client, db, user, as_user, chat: Chat, dispatched):
    sid = chat.seed()
    first, start = made_video(client, db, user, as_user, chat, sid)
    other_pill = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 6, "resolution": "720p"}
    words = "redo Video 2 at night"
    state = next_turn(client, chat, sid, as_user, first, words, other_pill)

    action = VideoAction(kind="video", quote="redo Video 2 at night", prompt="a cup of coffee at night", from_video=2)
    assert [e for e in check_video(state, 1, action, [action]) if e["field"] == "from_video"] == []
    result = run(state, prompt="a cup of coffee at night", quote="redo Video 2 at night", from_video=2)
    assert result.ok is True, result.text
    redo = next(r for r in rows(db, user) if r.id != first.id)
    # Video 2's model, settings and start photo — not the pill's; the user's own skill, never the router's pick.
    assert (redo.model, redo.duration_s, redo.aspect, redo.resolution) == (GROK.id, 1, "1:1", "480p")
    assert redo.start_ref == {"kind": "chat_photo", "id": start}
    assert redo.prompt == "/noir a cup of coffee at night"
    assert [s["slug"] for s in redo.skills or [] if not s.get("auto")] == ["noir"]
    assert redo.reference_videos in (None, [])  # Grok follows no reference video, and nothing is said of one
    assert "reference" not in result.text


def test_redo_video_n_on_seedance_keeps_its_start_photo_says_the_clip_is_no_reference_and_is_offered_to_check(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """Seedance drops references beside a frame, so Video 2 (made from a start photo) is redone from
    that photo and not followed as a reference — said; before, the card carried both and the clip was ignored."""
    sid = chat.seed()
    first, start = made_video(client, db, user, as_user, chat, sid)
    words = "make Video 2 slower with seedance-2.6"
    state = next_turn(client, chat, sid, as_user, first, words, PILL)
    result = run(state, prompt="a cup of coffee, slow motion", quote="make Video 2 slower", from_video=2,
                 model="seedance-2.6", model_quote="seedance-2.6")
    assert result.ok is True and result.text.endswith(PRESS_GENERATE), result.text
    assert "doesn't follow Video 2 as a reference" in result.text
    [card] = [c for c in offers(state) if c["video"]["model"] == SEEDANCE]
    v = card["video"]
    assert v["confirm"] is True and v["sent_prompt"] == WRITTEN
    assert v["start_frame"]["id"] == start and not v["reference_videos"]
    assert len(rows(db, user)) == 1  # nothing started


def test_video_ns_gone_photo_is_said_and_left_out_and_this_messages_photo_wins(
    client, db, user, as_user, chat: Chat, dispatched,
):
    from app.models.chat_attachment import ChatAttachment

    sid = chat.seed()
    first, start = made_video(client, db, user, as_user, chat, sid)
    db.get(ChatAttachment, uuid.UUID(start)).status = "deleted"
    db.commit()
    state = next_turn(client, chat, sid, as_user, first, "redo Video 2 at night", None)
    result = run(state, prompt="a cup of coffee at night", quote="redo Video 2 at night", from_video=2)
    assert result.ok is True and "A photo Video 2 was made from is gone, so it isn't used." in result.text
    redo = next(r for r in rows(db, user) if r.id != first.id)
    assert redo.start_ref is None and redo.model == GROK.id

    # A photo this message sends is the start, not Video 2's.
    fresh = photo(db, user)
    from app.services.task_redis import clear_task_keys

    clear_task_keys(str(user.id), sid)
    asked(client, sid, as_user, message="redo Video 2 from this photo", pill=None, photos=[fresh])
    state = turn_state(chat, sid, "redo Video 2 from this photo")
    state[registry.REGISTRY_KEY].append({"id": str(first.chat_attachment_id), "n": 2, "mime": "video/mp4"})
    assert run(state, prompt="a cup of coffee", quote="redo Video 2 from this photo", from_video=2).ok
    [last] = [r for r in rows(db, user) if r.id not in (first.id, redo.id)]
    assert last.start_ref == {"kind": "chat_photo", "id": fresh}


def test_a_video_number_the_chat_lacks_is_refused_before_anything(client, db, user, as_user, chat: Chat, dispatched):
    sid = chat.seed()
    asked(client, sid, as_user)
    state = turn_state(chat, sid)
    action = VideoAction(kind="video", quote="create a 1 second video", prompt="x", from_video=7)
    [err] = [e for e in check_video(state, 1, action, [action]) if e["field"] == "from_video"]
    assert err["code"] == "no_such_video" and err["video"] == 7


def test_a_post_videos_edit_puts_the_new_clip_in_its_place(client, db, user, as_user, chat: Chat, dispatched):
    draft = make_post(db, user)
    old = make_post_media(db, draft, media_type="video", file_size=3_000_000)
    db.commit()
    sid = chat.seed([make_session_post(id="p1", db_post_id=str(draft.id))])
    pill = {**PILL, "replace_post_id": "p1", "replace_media_id": str(old.id)}
    words = "create a 1 second video"
    asked(client, sid, as_user, message=words, pill=pill)
    state = turn_state(chat, sid, words)
    assert state[TURN_VIDEO_DEFAULTS_KEY]["replace_media_id"] == str(old.id)

    result = run(state, prompt="a cup of coffee", quote="create a 1 second video")
    assert result.ok is True, result.text
    [row] = rows(db, user)
    assert (row.target, row.post_id, row.replace_media_id) == ("post", draft.id, old.id)
    [card] = offers(state)
    assert card["session_post_id"] == "p1" and card["video"]["replace_media_id"] == str(old.id)


def test_a_confirm_first_model_offers_the_new_clip_in_the_old_ones_place(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """X takes one video: the offer was refused as a second one, so the post's video could not be changed."""
    draft = make_post(db, user)
    old = make_post_media(db, draft, media_type="video", file_size=3_000_000)
    db.commit()
    sid = chat.seed([make_session_post(id="p1", db_post_id=str(draft.id), content_platform="x")])
    pill = {**PILL, "replace_post_id": "p1", "replace_media_id": str(old.id)}
    words = "create a 1 second video, let me check it first"
    asked(client, sid, as_user, message=words, pill=pill)
    state = turn_state(chat, sid, words)

    result = run(state, prompt="a cup of coffee", quote="create a 1 second video", check_first=True)

    assert result.ok is True, result.text
    [card] = offers(state)
    assert card["video"]["confirm"] is True and card["video"]["replace_media_id"] == str(old.id)
    assert rows(db, user) == []


@pytest.mark.parametrize("on_post", [0, 1, 2])
def test_a_posts_video_replaced_in_words_takes_its_place(client, db, user, as_user, chat: Chat, dispatched, on_post):
    """No Edit pill: the action's ``replace`` finds the post's one video; with several nothing is started."""
    draft = make_post(db, user)
    old = [make_post_media(db, draft, media_type="video", file_size=3_000_000) for _ in range(on_post)]
    db.commit()
    sid = chat.seed([make_session_post(id="p1", db_post_id=str(draft.id), content_platform="threads")])
    words = "replace the post's video with a cup of coffee"
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)

    result = run(state, prompt="a cup of coffee", target="1", replace=True)

    if on_post == 2:
        assert (result.ok, result.code, rows(db, user)) == (False, "which_video", [])
        return
    assert result.ok is True, result.text
    [row] = rows(db, user)
    assert (row.target, row.post_id, row.replace_media_id) == ("post", draft.id, old[0].id if old else None)


def test_a_post_videos_edit_whose_video_left_the_post_says_so_and_starts_nothing(
    client, db, user, as_user, chat: Chat, dispatched,
):
    draft = make_post(db, user)
    db.commit()
    sid = chat.seed([make_session_post(id="p1", db_post_id=str(draft.id))])
    asked(client, sid, as_user, pill={**PILL, "replace_post_id": "p1", "replace_media_id": str(uuid.uuid4())})
    state = turn_state(chat, sid)
    result = run(state, prompt="a cup of coffee", quote="create a 1 second video")
    assert result.text.endswith("The video this was to replace is no longer on that post, so no video was started.")
    assert rows(db, user) == []


def test_a_replace_for_a_post_no_longer_on_the_board_goes_to_the_chat(
    client, db, user, as_user, chat: Chat, dispatched,
):
    sid = chat.seed()
    pill = {**PILL, "replace_post_id": "gone", "replace_media_id": str(uuid.uuid4())}
    asked(client, sid, as_user, pill=pill)
    state = turn_state(chat, sid)
    assert run(state, prompt="a cup of coffee", quote="create a 1 second video").ok
    [row] = rows(db, user)
    assert (row.target, row.replace_media_id) == ("chat", None)
    assert isinstance(row, VideoGeneration)


def _uploaded(db, row) -> None:
    """Video 2 as an uploaded clip: the chat file stays, no generation made it (its inputs carry no model)."""
    db.delete(row)
    db.commit()


def test_an_uploaded_video_remade_on_a_model_that_follows_none_starts_nothing(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """"remake Video 1" of an uploaded clip on Veo/Grok was a paid video with nothing of the
    clip; it is refused, the model that follows it offered."""
    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)
    state = next_turn(client, chat, sid, as_user, first, "remake Video 2 at night", PILL)
    _uploaded(db, first)
    result = run(state, prompt="the clip at night", quote="remake Video 2 at night", from_video=2)
    assert result.ok is False and result.code == "reference_video_not_supported", result.text
    assert "Video 2" in result.text
    assert rows(db, user) == []  # nothing started, nothing charged


def test_an_uploaded_video_remade_takes_the_pills_settings_and_follows_the_clip(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """An uploaded clip has no settings of its own — the pill's length and resolution, not the model's
    defaults, with the clip itself to follow."""
    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)
    pill = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 6, "resolution": "720p"}
    state = next_turn(client, chat, sid, as_user, first, "remake Video 2 at night", pill)
    clip = str(first.chat_attachment_id)
    _uploaded(db, first)
    result = run(state, prompt="the clip at night", quote="remake Video 2 at night", from_video=2)
    assert result.ok is True, result.text
    [card] = [c for c in offers(state) if c["video"]["model"] == SEEDANCE]
    v = card["video"]
    assert (v["model"], v["duration_s"], v["resolution"], v["aspect"]) == (SEEDANCE, 6, "720p", "9:16")
    assert [r["id"] for r in v["reference_videos"]] == [clip]


def test_a_video_sent_with_the_ask_is_what_it_follows_with_no_words_naming_it(
    client, db, user, as_user, chat: Chat, dispatched,
):
    """A chat video's Edit on Seedance sends the clip and its words, no "Remake Video N" — the clip
    this message sends is the reference video it follows, never a frame."""
    from app.services.task_redis import clear_task_keys

    sid = chat.seed()
    first, _ = made_video(client, db, user, as_user, chat, sid)
    clip = str(first.chat_attachment_id)
    clear_task_keys(str(first.user_id), sid)
    pill = {"model": SEEDANCE, "aspect": "9:16", "duration_s": 6, "resolution": "720p"}
    asked(client, sid, as_user, message="a cup of coffee at night", pill=pill, photos=[clip])
    state = turn_state(chat, sid, "a cup of coffee at night")
    result = run(state, prompt="a cup of coffee at night", quote="a cup of coffee at night")
    assert result.ok is True, result.text
    [card] = [c for c in offers(state) if c["video"]["model"] == SEEDANCE]
    v = card["video"]
    assert [r["id"] for r in v["reference_videos"]] == [clip] and v["start_frame"] is None
