"""stage-2 tester round 1: undo, a network named after the post, the
no-threads note, the translation line's article.

1. "translate to english" added a copy and "undo that" brought an archived version back as
   a new post: undo now takes back the last change on the same posts (``post_undo``).
2. "and for bluesky too" after an X post was refused though Bluesky was connected: the
   user's one account on that network is added to the post (``network_edit``).
3. "LinkedIn takes no threads…" repeated on every thread turn: said once per chat.
4. "Added a English version": an English.

No test calls a model.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import destination_account
from app.agents.graph.pipeline.manage_undo import run_undo
from app.agents.graph.pipeline.network_edit import (
    ADDED_ACCOUNTS_KEY, NetworkScope, network_scope, take_added_account_notes,
)
from app.agents.graph.pipeline.turn_headline import edit_headline
from app.agents.graph.pipeline.versions import THREAD_NOTE_SAID_KEY, VersionsOutcome, remember_thread_notes
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools.post_undo import LAST_CHANGE_KEY, stage_revert, turn_change, undo_targets


def _post(pid: str, text: str, **extra) -> dict:
    return {"id": pid, "post": text, "parts": None, "is_thread": False, **extra}


# --- 1. undo ---------------------------------------------------------------------------------


def test_a_turn_change_names_added_edited_and_removed_posts():
    start = [_post("a", "one"), _post("b", "two"), _post("c", "three")]
    end = [_post("a", "ONE"), _post("b", "two"), _post("t", "copy")]
    archived = [
        {"id": "old", "original_post_id": "a", "archived_at": "1"},  # from an earlier turn
        {"id": "v1", "original_post_id": "a", "archived_at": "2"},  # this turn's snapshot of a
        {"id": "v2", "original_post_id": "a", "archived_at": "2"},  # a second one: the first wins
        {**_post("c", "three"), "archived_at": "2"},                  # c removed
    ]

    change = turn_change(start, archived[:1], end, archived)

    assert change == {"added": ["t"], "edited": [{"post_id": "a", "version_id": "v1"}], "removed": ["c"]}
    assert turn_change(start, archived, start, archived) is None  # nothing changed: the record stays


def test_undo_takes_back_the_last_change_on_the_same_posts():
    state = {
        "posts": [_post("a", "ONE"), _post("t", "copy")],
        "archived_posts": [{"id": "v1", "post": "one", "parts": None, "original_post_id": "a", "archived_at": "2"},
                           {**_post("c", "three"), "archived_at": "2"}],
        LAST_CHANGE_KEY: {"added": ["t"], "edited": [{"post_id": "a", "version_id": "v1"}], "removed": ["c"]},
    }

    targets = undo_targets(state)

    assert targets["archive"] == ["t"] and targets["restore"] == ["c"]
    assert [(pid, v["id"]) for pid, v in targets["revert"]] == [("a", "v1")]


def test_a_chat_with_no_record_reverts_an_edit_snapshot_in_place_never_as_a_new_post():
    state = {"posts": [_post("a", "ONE")],
             "archived_posts": [{"id": "v1", "post": "one", "original_post_id": "a", "archived_at": "5"},
                                {**_post("gone", "old"), "archived_at": "3"}]}

    targets = undo_targets(state)

    assert [(pid, v["id"]) for pid, v in targets["revert"]] == [("a", "v1")]
    assert targets["restore"] == [] and targets["archive"] == []


def test_a_named_post_goes_back_to_its_newest_version():
    state = {"posts": [_post("a", "three")],
             "archived_posts": [{"id": "v1", "post": "one", "original_post_id": "a"},
                                {"id": "v2", "post": "two", "original_post_id": "a"}]}

    assert [(pid, v["id"]) for pid, v in undo_targets(state, "a")["revert"]] == [("a", "v2")]
    assert undo_targets(state, "missing") == {"archive": [], "revert": [], "restore": []}


def test_a_revert_is_staged_as_an_edit_with_its_parts_and_versions():
    state = {"posts": [_post("a", "new", parts=["new", "two"], is_thread=True)]}
    version = {"id": "v1", "post": "old", "parts": None, "per_connection_settings": {"bs": {"target": True}}}

    assert stage_revert(state, "a", version)
    update = state["_pending_update:a"]
    assert update["content"] == "old" and update["parts"] is None  # back to one post
    assert update["per_connection_settings"] == {"bs": {"target": True}}


def test_undo_says_what_it_took_back_and_offers_what_it_added():
    # The post the last change added is never archived by the undo: it is handed to the archive
    # offer, archived only by its click.
    state = {
        "posts": [_post("a", "Привіт"), _post("t", "Hello", translated_from="a")],
        "archived_posts": [{"id": "v1", "post": "Привіт!", "original_post_id": "a", "archived_at": "2"}],
        LAST_CHANGE_KEY: {"added": ["t"], "edited": [{"post_id": "a", "version_id": "v1"}], "removed": []},
    }

    result = asyncio.run(run_undo(state))

    assert result["success"] and result["line"] == "Undone: post 1 is back to its previous version."
    assert result["to_archive"] == ["t"]
    assert [p["id"] for p in state["posts"]] == ["a", "t"] and state["_pending_update:a"]["content"] == "Привіт!"
    assert asyncio.run(run_undo({"posts": [], "archived_posts": []}))["code"] == "nothing_to_restore"


# --- 2. a network named after the post -------------------------------------------------------

X1, BS = "x-1", "bs-1"


@pytest.fixture
def bluesky_context(monkeypatch):
    monkeypatch.setattr(destination_account, "_load_context",
                        lambda state, account_id: {"platform": "bluesky", "username": "me.bsky.social",
                                                   "text_limit": 300})


def _x_chat(*connected: dict) -> dict:
    return {
        "social_connection_id": X1, "social_connection_platform": "x", "social_connection_ids": [X1],
        "_social_connection_data": {"verified_type": None, "username": "me"},
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"}, *connected],
        "posts": [_post("p1", "Automate invoicing.", social_connection_id=X1)],
        "_user_id": "u1",
    }


def test_and_for_bluesky_too_adds_the_one_connected_bluesky_account(bluesky_context):
    state = _x_chat({"id": BS, "platform": "bluesky", "username": "me.bsky.social"})
    op = SimpleNamespace(network="bluesky", op="rewrite")

    scope = network_scope(state, state["posts"][0], op)

    assert isinstance(scope, NetworkScope)
    assert scope.account_ids == [BS] and scope.post_account_ids == [X1, BS]
    assert take_added_account_notes(state) == [
        "Added your Bluesky account to this post and wrote its Bluesky version."]
    assert state[ADDED_ACCOUNTS_KEY] is None


def test_no_bluesky_account_says_how_to_connect_one():
    state = _x_chat()

    reason = network_scope(state, state["posts"][0], SimpleNamespace(network="bluesky", op="rewrite"))

    assert reason.reason.startswith("you have no Bluesky account connected") and "Channels" in reason.reason


def test_two_bluesky_accounts_ask_which_one():
    state = _x_chat({"id": "b1", "platform": "bluesky", "username": "one"},
                    {"id": "b2", "platform": "bluesky", "username": "two"})

    reason = network_scope(state, state["posts"][0], SimpleNamespace(network="bluesky", op="rewrite"))

    assert reason.reason == "you have 2 Bluesky accounts — say which one this post goes to (@one or @two)."


# --- 3. the no-threads note, once per chat ---------------------------------------------------


def test_the_no_threads_note_is_remembered_per_network():
    state: dict = {}
    remember_thread_notes(state, VersionsOutcome(settings={}, thread_note_said=["linkedin"]))
    remember_thread_notes(state, VersionsOutcome(settings={}, thread_note_said=["linkedin"]))

    assert state[THREAD_NOTE_SAID_KEY] == ["linkedin"]


# --- 4. the translation line's article -------------------------------------------------------


@pytest.mark.parametrize("language,line", [
    ("English", "Added an English version of post 1 as post 2."),
    ("Ukrainian", "Added a Ukrainian version of post 1 as post 2."),
])
def test_the_translation_line_takes_its_article(language, line):
    state = {"posts": [_post("a", "x"), _post("t", "y")]}
    done = [{"kind": "translated", "post_id": "t", "source_id": "a", "language": language}]

    assert edit_headline(state, done) == line
