"""A batch's creates put on their posts only the photos they name.

The batch was create youtube photos [1] (the video) with its cover photo 2 (set_settings photo), create
bluesky, create threads, none naming photos: Studio put the video on the Bluesky post and the video and the
cover on the Threads post — a create naming no photo took every attachment of the message. Pinned here
through ``run_create`` and today's ``attach_create_photos``: only the batch's one create naming none takes
the message's photos, and a cover is never a post's media (a create's or an edit's).
"""

from __future__ import annotations

import pytest
from google.adk.events import Event

from app.agents.graph.agent_v2 import adapters
from app.agents.graph.agent_v2.actions import CreateAction, EditAction
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
from app.agents.graph.pipeline import post_photos
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit

VIDEO = {"id": "v1", "n": 1, "r2_key": "k1", "mime": "video/mp4", "url": "https://cdn/1.mp4"}
COVER = {"id": "c2", "n": 2, "r2_key": "k2", "mime": "image/jpeg", "url": "https://cdn/2.jpg"}
YOUTUBE = {"kind": "create", "brief": "the video", "photos": [1], "networks": ["youtube"]}
BLUESKY = {"kind": "create", "brief": "a text post", "networks": ["bluesky"]}
THREADS = {"kind": "create", "brief": "a text post", "networks": ["threads"]}
COVER_OP = {"kind": "schedule", "op": "set_settings", "targets": ["$1"],
            "settings": [{"key": "thumbnail_media_id", "value": "", "photo": 2, "value_quote": "this cover",
                          "network": "youtube"}]}


def _ctx(actions: list[dict]) -> FakeCtx:
    state = {"posts": [], "_session_id": "s1", "_user_id": "u1", "_turn_message": "m",
             "chat_photos": [VIDEO, COVER], "_turn_meta": {"photos": ["v1", "c2"]},
             BATCH_KEY: {"turn": "inv1", "actions": actions}}
    return FakeCtx(state, invocation_id="inv1")


@pytest.fixture
def attached(monkeypatch):
    """The photos each create put on its post: today's create nodes stubbed down to ``attach_create_photos``."""
    jobs: list[list[int]] = []

    def fake_attach(user_id, state, todo, replace):
        jobs.extend([n for n, _id in photos] for _post, photos in todo)
        return []

    async def dispatch(ctx, plan):
        yield Event(output=plan)

    async def place(ctx, plan):
        await post_photos.attach_create_photos(ctx.state, [{"id": "p1"}], plan)
        yield Event(output={})

    monkeypatch.setattr(post_photos, "_attach", fake_attach)
    monkeypatch.setattr("app.agents.graph.pipeline.dispatch.create_dispatch_node", dispatch)
    monkeypatch.setattr("app.agents.graph.pipeline.create_place.create_place_node", place)
    monkeypatch.setattr("app.agents.graph.pipeline.image_draw.draw_node", lambda c, i: i)
    monkeypatch.setattr("app.agents.graph.finalize.create_finalize_node", lambda c, i: None)
    return jobs


async def _create(ctx: FakeCtx, raw: dict) -> None:
    async for _item in adapters.run_create(ctx, CreateAction.model_validate(raw)):
        pass


async def test_a_create_beside_another_takes_only_the_photos_it_names(attached):
    ctx = _ctx([YOUTUBE, COVER_OP, BLUESKY, THREADS])
    for raw in (YOUTUBE, BLUESKY, THREADS):
        await _create(ctx, raw)
    assert attached == [[1]]  # the video on the YouTube post alone; Bluesky and Threads get nothing
    assert ctx.state.get(post_photos.TURN_PHOTOS_KEY) is None  # the next action reads the turn afresh


async def test_the_batchs_one_create_still_takes_the_messages_photos_but_never_the_cover(attached):
    ctx = _ctx([{**YOUTUBE, "photos": []}, COVER_OP])
    await _create(ctx, {**YOUTUBE, "photos": []})
    assert attached == [[1]]


async def test_a_cover_named_on_a_create_or_an_edit_stays_off_the_post(attached, monkeypatch):
    ctx = _ctx([{**YOUTUBE, "photos": [1, 2]}, COVER_OP])
    await _create(ctx, {**YOUTUBE, "photos": [1, 2]})
    assert attached == [[1]]

    from app.agents.graph.agent_v2 import edit_adapters

    monkeypatch.setattr("app.agents.graph.pipeline.post_media.stashed", lambda state: {})
    monkeypatch.setattr("app.agents.graph.pipeline.post_library.stashed", lambda state: [])
    ctx.state["posts"] = [{"id": "p1"}]
    edit = EditAction.model_validate({"kind": "edit", "targets": ["1"], "photos": [2]})
    fields = edit_adapters.media_fields(ctx.state, edit, "p1")
    assert fields["photos_add"] == [] and fields["photo_to_post"] is False
