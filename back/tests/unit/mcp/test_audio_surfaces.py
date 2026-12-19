"""Audio files on the MCP, /api/v1 and chat surfaces (task T2): the
platform rules' audio fields, the upload card's count, the account media line, the
types each surface takes, and how the chat names a library or post audio file."""

from __future__ import annotations

from types import SimpleNamespace
from typing import get_args

import pytest

from app.services.media_types import ALLOWED_AUDIO_TYPES, ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES


def _row(media_type: str, mime: str):
    return SimpleNamespace(media_type=media_type, mime_type=mime, file_size=1000)


AUDIO = _row("audio", "audio/mpeg")
IMAGE = _row("image", "image/png")


def test_platform_rules_name_the_audio_rule_of_each_network():
    from app.mcp.platform_rules_ops import rules

    mastodon, telegram, x = (rules(name)["media"] for name in ("mastodon", "telegram", "x"))

    assert (mastodon["max_audios"], mastodon["max_audio_bytes"]) == (1, 50 * 1024 * 1024)
    assert mastodon["audio_types"] == sorted(ALLOWED_AUDIO_TYPES)
    assert telegram["max_audios"] == 1
    assert telegram["audio_types"] == ["audio/m4a", "audio/mp3", "audio/mp4", "audio/mpeg", "audio/x-m4a"]
    assert (x["max_audios"], x["audio_types"], x["max_audio_bytes"]) == (0, [], None)
    assert "audio_mimes" not in x


def test_the_upload_card_counts_an_audio_file_as_alone():
    from app.mcp.upload_card_ops import remaining

    assert remaining("mastodon", [AUDIO]) == 0
    assert remaining("telegram", [AUDIO]) == 0  # Telegram mixes photos and videos, never audio
    assert remaining("mastodon", [AUDIO, IMAGE]) == 0
    assert remaining("mastodon", []) == 4 and remaining("mastodon", [IMAGE]) == 3


def test_an_accounts_media_line_says_its_audio_rule():
    from app.mcp.networks import media_summary

    assert media_summary("mastodon").endswith("; or 1 audio file alone up to 50 MB")
    assert media_summary("telegram").endswith("; or 1 audio file alone (MP3 or M4A) up to 50 MB")
    assert "audio" not in media_summary("x")


def test_every_surface_takes_the_audio_types():
    from app.api.routes.v1.media import _EXTENSIONS, MimeType
    from app.mcp.tools_media_library import MediaType, Sources
    from app.services.media_library import SOURCES

    every = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES | ALLOWED_AUDIO_TYPES
    assert set(get_args(MimeType)) == every == set(_EXTENSIONS)
    assert "audio" in get_args(get_args(MediaType)[0])
    assert set(get_args(get_args(get_args(Sources)[0])[0])) == set(SOURCES)


@pytest.mark.parametrize(("seconds", "said"), [(42.4, "0:42"), (61, "1:01"), (3725, "1:02:05"), (None, ""), ("x", "")])
def test_an_audio_length_reads_as_minutes_and_seconds(seconds, said):
    from app.agents.graph.pipeline.post_library import length

    assert length(seconds) == said


def test_the_chat_library_block_lists_audio_with_its_length():
    from app.agents.graph.pipeline import post_library

    state = {post_library.LIBRARY_KEY: [
        {"id": "a", "type": "audio", "date": "2026-12-03", "name": "Intro take.mp3", "prompt": "", "seconds": 42.0},
        {"id": "b", "type": "audio", "date": "2026-12-02", "name": "unread.wav", "prompt": ""},
        {"id": "c", "type": "image", "date": "2026-12-01", "name": "cat.png", "prompt": ""},
    ]}

    block = post_library.library_block(state)

    assert 'L1: audio, "Intro take.mp3", 0:42, 2026-12-03' in block
    assert 'L2: audio, "unread.wav", 2026-12-02' in block
    assert 'L3: image, 2026-12-01, "cat.png"' in block
    assert post_library._kind("audio", "audio/mpeg") == "audio"
    assert post_library.kind_line(state[post_library.LIBRARY_KEY][0]) == "audio, 0:42"


def test_a_posts_audio_is_named_audio_never_an_image():
    from app.agents.graph.pipeline import post_media

    assert post_media._kind("audio", "audio/mpeg") == "audio"
    assert post_media._label({"type": "audio"}, {}, set()) == "audio, uploaded to the post"


def test_the_chat_lists_a_library_audio_with_its_length():
    from app.agents.graph.agent_v2.tools import _library

    body = {"items": [{"id": "a", "type": "audio", "file_name": "Intro.mp3", "duration_seconds": 75.2,
                       "created_at": "2026-12-03T10:00:00Z"}]}

    assert _library(body)["files"][0]["is"] == "audio, Intro.mp3, 1:15"
