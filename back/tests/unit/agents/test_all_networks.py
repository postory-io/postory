"""Posts "for all my socials" are split by what each network needs — text
networks share one post, picture networks get their own caption post, video-only ones none — and a generation's
accounts and count follow that split. No model."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.actions import Batch
from app.agents.graph.agent_v2.validate import check_media_groups
from app.agents.graph.pipeline import lean_length
from app.agents.graph.pipeline.network_groups import PICTURE, TEXT, VIDEO, by_group, group_of, is_pin
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_limits import TURN_ALSO_KEY
from tests.unit.agents.test_generation_turn import _bound, _create, _turn

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("platform, group", [
    ("x", TEXT), ("linkedin", TEXT), ("facebook", TEXT), ("bluesky", TEXT), ("telegram", TEXT),
    ("instagram", PICTURE), ("tiktok", PICTURE), ("pinterest", PICTURE), ("youtube", VIDEO),
])
def test_each_network_has_its_kind_from_its_post_types(platform, group):
    assert group_of(platform) == group


def test_the_pin_is_a_picture_network_apart_and_groups_keep_order():
    assert is_pin("pinterest") and not is_pin("instagram")
    assert by_group(["x", "instagram", "youtube", "linkedin", "x"]) == {
        TEXT: ["x", "linkedin"], PICTURE: ["instagram"], VIDEO: ["youtube"]}


def _codes(*actions, state=None):
    batch = Batch.model_validate({"actions": list(actions)})
    return [e["code"] for n, a in enumerate(batch.actions, 1) if a.kind == "create"
            for e in check_media_groups(state or {}, n, a, batch.actions)]


def test_text_and_picture_networks_with_no_media_are_refused_one_post():
    assert _codes(_create(networks=["x", "instagram"])) == ["split_by_media"]
    assert _codes(_create(networks=["x", "linkedin", "youtube"])) == ["video_network_needs_video"]
    assert _codes(_create(networks=["x", "threads"]), _create(networks=["instagram", "tiktok"])) == []


def test_media_planned_keeps_one_post_and_one_named_network_stands():
    assert _codes(_create(networks=["x", "instagram"], image={"prompts": []})) == []
    assert _codes(_create(networks=["x", "instagram"], slides=5, slide_media="draw")) == []
    assert _codes(_create(networks=["x", "instagram"]), {"kind": "image", "targets": ["$1"], "prompt": "a cup"}) == []
    assert _codes(_create(networks=["x", "instagram"], slides=5, slide_media="text")) == ["split_by_media"]
    assert _codes(_create(networks=["youtube"])) == []  # a description for their own video
    assert _codes(_create(networks=["x", "instagram"], replaces=["1"])) == []
    # A picture does not make a YouTube post: only a video does.
    assert _codes(_create(networks=["x", "youtube"], image={"prompts": []})) == ["video_network_needs_video"]
    assert _codes(_create(networks=["x", "youtube"]), {"kind": "video", "target": "$1", "prompt": "a cup"}) == []


def test_write_for_accounts_count_when_no_network_is_named():
    from app.services.sessions.accounts import CONTEXTS_KEY, IDS_KEY

    state = {"social_connection_id": "a1", "social_connection_platform": "x", IDS_KEY: ["a1", "a2"],
             CONTEXTS_KEY: {"a2": {"platform": "instagram"}}}
    assert _codes(_create(), state=state) == ["split_by_media"]


ACCOUNTS = [{"id": "c-x", "platform": "x"}, {"id": "c-li", "platform": "linkedin"},
            {"id": "c-ig", "platform": "instagram"}, {"id": "c-pin", "platform": "pinterest"}]


def test_a_generations_accounts_keep_each_creates_networks_among_them():
    state = _turn("posts for all my socials", connection_ids=[a["id"] for a in ACCOUNTS],
                  state={CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    actions, errors, _w = _bound(state, _create(networks=["x", "linkedin"]), _create(networks=["instagram"]),
                                 _create(networks=["pinterest", "threads"]))
    assert errors == []
    assert [a.networks for a in actions] == [["x", "linkedin"], ["instagram"], ["pinterest"]]


def test_a_generations_count_binds_each_kind_of_network():
    state = _turn("posts for all my socials", count=1, connection_ids=[a["id"] for a in ACCOUNTS],
                  state={CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    actions, errors, _w = _bound(state, _create(networks=["x", "linkedin"]), _create(networks=["instagram"]),
                                 _create(networks=["pinterest"]))
    assert errors == [] and [a.count for a in actions] == [1, 1, 1]
    state = _turn("3 posts for all my socials", count=3, connection_ids=[a["id"] for a in ACCOUNTS],
                  state={CONNECTED_ACCOUNTS_KEY: ACCOUNTS})
    actions, errors, _w = _bound(state, _create(networks=["x"]), _create(networks=["instagram"]))
    assert errors == [] and [a.count for a in actions] == [3, 3]


def test_one_shared_text_fits_the_shortest_network():
    from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY

    assert lean_length._shared_cap({TURN_ALSO_KEY: ["threads", "bluesky"]}, "linkedin") == (300, "Bluesky")
    assert lean_length._shared_cap({TURN_ALSO_KEY: ["x"]}, "linkedin")[0] == 280
    paid = {TURN_ALSO_KEY: ["x"], TURN_DESTINATION_ACCOUNT_KEY: {"also": [{"platform": "x", "text_limit": 25000}]}}
    assert lean_length._shared_cap(paid, "linkedin") is None
    assert lean_length._shared_cap({TURN_ALSO_KEY: []}, "linkedin") is None
