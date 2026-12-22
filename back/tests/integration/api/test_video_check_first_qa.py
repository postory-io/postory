"""/2 (integrated QA): the agent's ``video`` action honours what the words ask before anything is
paid. ``check_first`` (the model reads "do not start it yet, show an offer"; no code reads the words)
offers the checked card on any model, in the chat or on a board post, nothing started; a plain ask of a cheap model
still starts at once. A resolution or "no sound" the words name beats the Video pill and is
priced so; one the model can't make is said and nothing starts. Stubs as ``test_video_turns``. No model call.
"""

from __future__ import annotations

import pytest

from app.services.videos.models import price_credits
from tests.factories.adk_sessions import make_session_post
from tests.integration.api.test_video_chat import (  # noqa: F401  (fixtures)
    GROK, Chat, chat, fake_adk, fake_redis, provider, queue, r2,
)
from tests.integration.api.test_video_turns import (  # noqa: F401  (fixtures)
    CONFIRM, WRITTEN, asked, dispatched, no_skill_router, offers, rows, run, turn_state,
)

pytestmark = pytest.mark.integration

QA = ("Offer a video for this chat, do not start it yet: Grok Imagine Lite, 480p, 3 seconds, tall 9:16. "
      "A red sphere rolls gently on a white table. Show a Generate offer.")
#: The action the model reads the QA's sentence as.
ASK = dict(prompt="A red sphere rolls gently on a white table.", quote="Offer a video for this chat",
           model="grok-imagine-lite", model_quote="Grok Imagine Lite", resolution="480p", resolution_quote="480p",
           seconds=3, seconds_quote="3 seconds", aspect="9:16", aspect_quote="tall 9:16")
#: The composer pill's own pick, which the words beat.
PILL = {"model": GROK.id, "aspect": "1:1", "duration_s": 6, "resolution": "720p"}


def _price(resolution: str = "480p", seconds: int = 3) -> int:
    return int(price_credits(GROK, resolution=resolution, aspect="9:16", seconds=seconds, sound=True))


def test_asked_to_see_it_first_on_a_board_post_too(client, db, user, as_user, chat: Chat, dispatched):
    words = "a 3 second video for post 1, let me check it before it starts"
    sid = chat.seed([make_session_post(id="p1")])
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)
    result = run(state, prompt="a cup of coffee", quote="a 3 second video for post 1", seconds=3,
                 seconds_quote="3 second", target="1", check_first=True)
    assert result.ok is True and result.text == CONFIRM, result.text
    [card] = offers(state)
    assert card["video"]["confirm"] is True and card["video"]["target"] == "post" and card["session_post_id"] == "p1"
    assert rows(db, user) == [] and chat.queue["submit"] == []


@pytest.mark.parametrize("named, model, line", [
    (dict(resolution="1080p", resolution_quote="1080p"), "seedance-2.5-draft",
     "Seedance 2.5 Draft doesn't make 1080p videos (only 480p), so I didn't start it. Seedance 2.6, "
     "HappyWan or Grok Imagine Lite can make it."),
    (dict(resolution="4k", resolution_quote="4k"), "grok-imagine-lite",
     "Grok Imagine Lite doesn't make 4k videos (only 480p, 720p, 1080p), so I didn't start it."),
])
def test_a_resolution_or_silence_the_model_cant_make_is_said_and_nothing_starts(
    client, db, user, as_user, chat: Chat, dispatched, named, model, line,
):
    words = f"a 4 second video with {model}, 1080p, 4k, no sound"
    sid = chat.seed()
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)
    result = run(state, prompt="a cup of coffee", quote="a 4 second video", model=model, model_quote=model, **named)
    assert result.ok is False and result.code == "video_setting_not_supported" and result.text == line
    assert offers(state) == [] and rows(db, user) == [] and chat.queue["submit"] == []


def test_no_sound_on_a_model_that_makes_it_is_offered_silent(client, db, user, as_user, chat: Chat, dispatched):
    words = "a 4 second video with grok-imagine-lite, no sound, show it to me first"
    sid = chat.seed()
    asked(client, sid, as_user, message=words, pill=PILL)
    state = turn_state(chat, sid, words)
    result = run(state, prompt="a cup of coffee", quote="a 4 second video", model="grok-imagine-lite",
                 model_quote="grok-imagine-lite", sound=False, sound_quote="no sound", check_first=True)
    assert result.ok is True, result.text
    [card] = offers(state)
    assert card["video"]["sound"] is False and rows(db, user) == []


def test_a_resolution_or_sound_is_the_agents_read_of_the_chat():
    """No setting of a video proves its words."""
    from app.agents.graph.agent_v2.actions import VideoAction
    from app.agents.graph.agent_v2.video_adapters import check_video
    from tests.factories.adk_sessions import make_session_state

    s = make_session_state(_turn_message="yes, that one", _turn_video_defaults={"model": "seedance-2.6"})
    a = VideoAction(kind="video", prompt="coffee", resolution="1080p", sound=False)
    assert check_video(s, 1, a, [a]) == []
