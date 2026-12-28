"""The v2 agent knows every network's setting keys with no post to read yet (a new YouTube video's
"public, made for kids" left unset — the keys came only from ``get_post_setup``, which needs a post), and a
Pinterest board given by its name on a post made in the same call is its board's id."""

from __future__ import annotations

import pytest

from app.agents.graph.agent_v2.prompt import chat_agent_instruction, media_limits_line, network_settings_block
from app.agents.graph.pipeline.schedule_settings_ops import SettingsOps, settings_line
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY

pytestmark = pytest.mark.unit


def _state(*platforms: str) -> dict:
    return {CONNECTED_ACCOUNTS_KEY: [{"id": f"c{n}", "platform": p, "username": "me"}
                                     for n, p in enumerate(platforms)]}


def test_the_block_lists_each_connected_networks_keys_once_and_skips_networks_with_none():
    block = network_settings_block(_state("youtube", "x", "linkedin", "x"))
    assert block.startswith("## Network settings")
    assert "privacy_status (public" in block and "made_for_kids (true|false" in block
    assert "reply_settings (" in block and block.count("- x:") == 1
    assert block.count("- linkedin:") == 1 and "thumbnail_media_id" in block  # its one setting: a video's cover
    assert network_settings_block(_state()) == ""


def test_a_kind_of_post_with_no_caption_says_so_to_the_agent_and_in_the_reply():
    """A Story was written a caption and set, and nobody said that a Story shows none."""
    block = network_settings_block(_state("instagram", "snapchat", "tiktok"))
    lines = {line.split(":")[0]: line for line in block.splitlines()}
    assert "story: shows no caption" in lines["- instagram"]
    assert "story, saved_story: shows no caption" in lines["- snapchat"]
    assert "shows no caption" not in lines["- tiktok"]

    def said(platform, value, key="post_type"):
        return settings_line(_state(platform), {"op": "set_settings", "code": "setting_set", "board_n": 1,
                                                "connection_ids": ["c0"],
                                                "params": {"key": key, "network": platform, "value": value}}, False)

    assert said("instagram", "story").endswith(
        " A Story shows no caption: only the photo or video goes out there, not the post's text.")
    assert "A Saved Story shows no caption" in said("snapchat", "saved_story")
    assert "shows no caption" not in said("instagram", "reel") + said("snapchat", "spotlight")


def test_the_per_turn_instruction_carries_the_block_with_an_empty_board(monkeypatch):
    monkeypatch.setattr("app.agents.model_config.model_configs_snapshot", lambda: {})  # the model list: no DB here

    class _Ctx:
        state = {**_state("youtube"), "posts": []}

    assert "privacy_status" in chat_agent_instruction(_Ctx())


class _Ops:
    _choice_named = SettingsOps._choice_named

    def _choices(self, cid):
        return [{"value": "111", "label": "Recipes"}, {"value": "222", "label": "Travel  Ideas"},
                {"value": "333", "label": "Same"}, {"value": "444", "label": "same"}]


def test_a_pinterest_choice_named_by_its_name_is_its_id():
    ops = _Ops()
    assert ops._choice_named("c", "222") == "222"
    assert ops._choice_named("c", "recipes") == "111"
    assert ops._choice_named("c", "Travel Ideas") == "222"
    assert ops._choice_named("c", "Same") == "Same"  # two boards of that name: left for the board check
    assert ops._choice_named("c", "Nope") == "Nope"


def test_a_discord_channel_is_picked_by_its_name_with_or_without_the_hash():
    class _Server(_Ops):
        def _choices(self, cid):
            return [{"value": "11", "label": "#general"}, {"value": "12", "label": "#news"}]

    ops = _Server()
    assert [ops._choice_named("c", v) for v in ("12", "news", "#General")] == ["12", "12", "11"]


async def test_the_create_line_says_nothing_in_a_batch_of_several_actions_its_end_does():
    """By the end-of-batch line: the create's posts are recorded, not said."""
    from app.agents.graph.pipeline import blocker_line

    state = {"_user_id": "u", "_pending_post:p1": {"id": "p1"}}
    blocker_line.start_record(state)
    assert await blocker_line.create_line(state) == ""
    assert blocker_line.take_record(state) == {"changed": ["p1"], "answered": []}


# -- a title over the network's limit ------------------------------------------------------------- #
def _title_errors(value: str, *platforms: str, **extra) -> list[dict]:
    import json

    from app.agents.graph.agent_v2.actions import ScheduleAction, Setting
    from app.agents.graph.agent_v2.validate import check_schedule

    said = "зроби такий титул"
    state = {**_state(*(platforms or ("youtube", "x"))), "_turn_message": said, "posts": [{"id": "p1", "post": "a"}]}
    action = ScheduleAction(kind="schedule", op="set_settings", targets=["1"], settings=[Setting(
        **{"key": "title", "value": json.dumps(value), "value_quote": said, "network": "youtube", **extra})])
    return check_schedule(state, 1, action, [action])


def test_a_title_over_the_networks_limit_goes_back_to_the_agent_with_it():
    long = "x" * 101
    for extra in ({}, {"shortened": True}, {"network": ""}, {"network": "", "accounts": ["c0"], "accounts_quote": "зроби"}):
        [over] = _title_errors(long, **extra)
        assert (over["code"], over["network"], over["limit"], over["length"]) == ("title_too_long", "YouTube", 100, 101)
    assert [e["code"] for e in _title_errors(long, "pinterest", network="")] == ["title_too_long"]
    assert _title_errors("x" * 100) == [] and _title_errors("x" * 100, shortened=True) == []
    assert _title_errors(long, key="reply_control", network="threads") == []
    assert _title_errors(long, network="x") == []


def test_the_agents_shortened_flag_reaches_the_op():
    from app.agents.graph.agent_v2.actions import ScheduleAction, Setting
    from app.agents.graph.agent_v2.calendar_adapters import Targets, schedule_ops

    action = ScheduleAction(kind="schedule", op="set_settings", targets=["1"], settings=[
        Setting(key="title", value='"A"', value_quote="A", network="youtube", shortened=True),
        Setting(key="title", value='"B"', value_quote="B", network="youtube")])
    [op] = schedule_ops(action, Targets(board=["p1"], calendar=[]))
    assert [c.get("shortened") for c in op["settings"]] == [True, None]


def test_the_turn_says_what_media_each_connected_network_takes():
    line = media_limits_line(_state("x", "linkedin", "x"))
    assert line.count("X: up to 20 images, 1 GIF or 1 video per part (text).") == 1
    assert "LinkedIn" in line and "Bluesky" not in line
    assert media_limits_line(_state()) == ""
