"""(qa minor): the lines for media taken off a post name audio as an audio file, a mix as files."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import post_photos


@pytest.mark.parametrize("kinds, said", [
    (["audio"], "the audio file"), (["audio", "audio"], "the audio files"), (["image"], "the image"),
    (["video", "video"], "the videos"), (["image", "audio"], "the files"), (["image", "video"], "the files"),
])
def test_taking_media_off_names_what_it_is(monkeypatch, kinds, said):
    from app.agents.graph.pipeline import edit_image, edit_planner_recovery, post_media

    post = {"id": "p1", "post": "Hi"}
    media = [{"id": f"m{i}", "type": kind} for i, kind in enumerate(kinds, start=1)]
    monkeypatch.setattr(edit_planner_recovery, "position_not_found", lambda state, plan: None)
    monkeypatch.setattr(edit_image, "image_target", lambda state, plan, generated: post)
    monkeypatch.setattr(post_media, "media_of", lambda state, post_id, n: media[n - 1])
    monkeypatch.setattr(post_photos, "_remove", lambda *args: None)
    plan = SimpleNamespace(media_remove=list(range(1, len(kinds) + 1)))
    lines = asyncio.run(post_photos.edit_remove_media({"_user_id": "u", "posts": [post]}, plan))
    assert lines == [f"Took {said} off post 1. It's still in your media library."]


def test_a_replace_names_the_earlier_audio_too():
    outcome = SimpleNamespace(made=None, removed=True, removed_media=["audio", "image"], added=[], already=[],
                              notes=[], video_numbers=set())
    lines = post_photos.receipt_lines([{"id": "p1"}], [("p1", outcome, "")])
    assert lines == ["Took the earlier photo and audio file off post 1."]
