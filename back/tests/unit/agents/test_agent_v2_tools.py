"""Agent v2's read tools (graph/agent_v2/tools.py): what each one reads and returns; no model call."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import tools
from app.agents.graph.pipeline import photo_notes
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.shared.constants import TURN_RECORD_KEY

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
X, THREADS = str(uuid.uuid4()), str(uuid.uuid4())
ACCOUNTS = [{"id": X, "platform": "x", "username": "me"}, {"id": THREADS, "platform": "threads", "username": "me.t"}]


def _ctx(**state):
    return SimpleNamespace(state={"_user_id": UID, "_timezone": "Europe/Kyiv", CONNECTED_ACCOUNTS_KEY: ACCOUNTS,
                                  **state}, invocation_id="inv-1")


async def test_find_calendar_posts_reads_find_posts_with_local_days_and_names_the_accounts(monkeypatch):
    seen = {}

    def fake_find(user_id, accounts, statuses, date_from, date_to, words):
        seen.update(accounts=accounts, statuses=statuses, date_from=date_from, date_to=date_to, words=words)
        return [{"post_id": "p1", "preview": "Coffee at dawn", "kind": "scheduled", "status": "pending",
                 "at": "2026-11-30T07:00:00+00:00", "edited_at": "2026-11-28T08:00:00+00:00",
                 "connection_ids": [X, THREADS]}], True

    monkeypatch.setattr(tools, "_find", fake_find)
    out = await tools.find_calendar_posts(_ctx(), query="coffee dawn", status="scheduled",
                                          date_from="2026-11-30", date_to="2026-12-06", account=X)
    assert seen["accounts"] == [X] and seen["statuses"] == ["scheduled"] and seen["words"] == ["coffee", "dawn"]
    assert seen["date_from"].isoformat() == "2026-11-30T00:00:00+02:00"
    assert seen["date_to"].isoformat() == "2026-12-07T00:00:00+02:00"  # the last day inclusive
    assert out["posts"] == [{"ref": "cal:p1", "preview": "Coffee at dawn", "time": "Mon 2026-11-30 09:00",
                             "status": "scheduled", "edited": "Sat 2026-11-28 10:00",
                             "accounts": ["X @me", "Threads @me.t"]}]
    assert out["success"] and out["matched"]


async def test_find_calendar_posts_says_to_search_in_the_other_language_when_nothing_matched(monkeypatch):
    """An English post sought with Ukrainian words matched nothing; the note sends the agent to search again."""
    monkeypatch.setattr(tools, "_find", lambda *a: ([{"post_id": "p1", "preview": "Tea", "kind": "draft"}], False))
    out = await tools.find_calendar_posts(_ctx(), query="кава")
    assert out["matched"] is False and out["note"].startswith(tools.UNMATCHED_NOTE) and tools.DATA_NOTE in out["note"]
    monkeypatch.setattr(tools, "_find", lambda *a: ([{"post_id": "p1", "preview": "Coffee", "kind": "draft"}], True))
    assert (await tools.find_calendar_posts(_ctx(), query="кава coffee"))["note"] == tools.DATA_NOTE


def test_drafts_are_listed_by_when_they_were_last_saved():
    """qa D1: "shorten my latest draft" took an older draft listed first (its date set, the newer one undated)."""
    older = {"post_id": "old", "kind": "draft", "at": "2026-12-05T09:00:00+00:00",
             "edited_at": "2026-11-27T10:00:00+00:00"}
    newer = {"post_id": "new", "kind": "draft", "at": None, "undated": True, "edited_at": "2026-11-28T09:00:00+00:00"}
    queued = {"post_id": "q", "kind": "scheduled", "at": "2026-11-30T07:00:00+00:00", "edited_at": "2026-11-01"}
    assert [i["post_id"] for i in tools.in_order([older, queued, newer])] == ["q", "new", "old"]


@pytest.mark.parametrize("kwargs, error", [
    ({"account": "@nobody"}, "unknown_account"),
    ({"account": "@me"}, "unknown_account"),  # a handle is no id
    ({"account": "x"}, "unknown_account"),
    ({"network": "myspace"}, "unknown_network"),
    ({"network": "bluesky"}, "no_account_on_network"),
    ({"account": THREADS, "network": "x"}, "no_account_on_network"),
    ({"status": "queued"}, "invalid_status"),
    ({"date_from": "30.11.2026"}, "invalid_date"),
    ({"date_from": "2026-12-02", "date_to": "2026-12-01"}, "invalid_date"),
])
async def test_find_calendar_posts_refuses_what_it_cannot_read(monkeypatch, kwargs, error):
    monkeypatch.setattr(tools, "_find", lambda *a: pytest.fail("no read on a refused call"))
    out = await tools.find_calendar_posts(_ctx(), **kwargs)
    assert out["success"] is False and out["error"] == error


def _photo_state():
    entry = {"id": "ph1", "n": 1, "r2_key": "k", "mime": "image/jpeg"}
    return {"_chat_photos": [entry]}, entry


async def test_look_at_photo_keeps_the_note_and_bills_the_turn(monkeypatch):
    async def fake_read(entry, focus):
        return {"summary": "a cup", "details": "white cup", "text": "", "v": 1, "failed": False,
                "focus": {"question": focus, "answer": "It is white"}}

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", fake_read)
    monkeypatch.setattr(photo_notes, "live_entries", lambda state: [{"id": "ph1", "n": 1, "mime": "image/jpeg"}])
    ctx = _ctx(**{TURN_RECORD_KEY: {"task_id": "task-9"}})
    out = await tools.look_at_photo(ctx, 1, "what colour is the cup?")
    assert out["success"] and out["answer"] == "It is white"
    assert ctx.state[photo_notes.NOTES_KEY]["ph1"]["summary"] == "a cup"
    assert ctx.state[photo_notes.PHOTOS_READ_KEY] == {"turn": "task-9"}
    assert photo_notes.photos_read_this_turn(ctx.state)  # the runner bills it as a chat_photos read


async def test_a_failed_look_bills_nothing(monkeypatch):
    async def fail(entry, focus):
        raise TimeoutError("slow")

    monkeypatch.setattr("app.agents.graph.pipeline.chat_photos.read_photo", fail)
    monkeypatch.setattr(photo_notes, "live_entries", lambda state: [{"id": "ph1", "n": 1, "mime": "image/jpeg"}])
    ctx = _ctx(**{TURN_RECORD_KEY: {"task_id": "task-9"}})
    out = await tools.look_at_photo(ctx, 1, "colour?")
    assert out == {"success": False, "error": "read_failed", "message": "The photo could not be read now."}
    assert photo_notes.PHOTOS_READ_KEY not in ctx.state


async def test_look_at_photo_names_a_photo_the_chat_does_not_have(monkeypatch):
    monkeypatch.setattr(photo_notes, "live_entries", lambda state: [])
    out = await tools.look_at_photo(_ctx(), 3, "?")
    assert out["error"] == "no_such_photo"


async def test_get_post_setup_reads_one_board_posts_card(monkeypatch):
    seen = {}

    def fake_facts(user_id, state):
        seen["posts"] = [p["id"] for p in state["posts"]]
        return [{"accounts": [{"id": X, "primary": True, "text": "shared",
                               "settings": {"community_id": "123", "reply_settings": "following"}}],
                 "issues": [{"account_id": X, "code": "too_long", "kind": "blocker", "field": "text"}]}]

    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", fake_facts)
    ctx = _ctx(posts=[{"id": "a", "post": "one"}, {"id": "b", "post": "two", "saved_draft_id": "d"}])
    out = await tools.get_post_setup(ctx, 2)
    assert seen["posts"] == ["b"]
    assert out["accounts"] == [{"account": "X @me", "id": X, "network": "x", "main": True, "text": "shared",
                                "settings": {"community_id": "123", "reply_settings": "following"}}]
    assert out["issues"] == [{"account": "X @me", "code": "too_long", "kind": "blocker", "field": "text"}]
    assert out["saved_as_draft"] and "network_settings" not in out  # the per-turn block lists them
    assert out["text"] == "two" and "parts" not in out  # its own words whole


async def test_get_post_setup_says_why_an_account_failed(monkeypatch):
    why = "The platform rate limit was reached. Wait before retrying."
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [
        {"accounts": [{"id": X, "primary": True, "failed": True, "error": why}], "issues": []}])
    out = await tools.get_post_setup(_ctx(posts=[{"id": "a", "post": "one"}]), 1)
    assert (out["accounts"][0]["failed"], out["accounts"][0]["error"]) == (True, why)


async def test_get_post_setup_gives_a_posts_whole_words_even_when_its_card_is_not_read(monkeypatch):
    """A long board lists its posts cut; "split post 2 without rewriting" reads its words here."""
    long_text = "word " * 400 + "LAST"
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts", lambda user_id, state: [])
    ctx = _ctx(posts=[{"id": "a", "post": "one"}, {"id": "b", "post": long_text},
                      {"id": "c", "post": "p1\n\np2", "parts": ["p1", "p2"]}])
    out = await tools.get_post_setup(ctx, 2)
    assert out["error"] == "not_read" and out["text"] == long_text and out["post"] == 2
    out = await tools.get_post_setup(ctx, 3)
    assert out["parts"] == ["p1", "p2"] and "text" not in out


async def test_get_post_setup_names_a_post_not_on_the_board():
    out = await tools.get_post_setup(_ctx(posts=[{"id": "a"}]), 4)
    assert out == {"success": False, "error": "no_such_post", "message": "The board has 1 post(s)."}


async def test_get_postory_help_gives_an_admin_the_preview_facts(monkeypatch):
    from app.agents.shared.product_facts import POSTORY_PRODUCT_FACTS, PREVIEW_PRODUCT_FACTS
    from app.services.networks.registry import acting_for

    own: list = [None]
    monkeypatch.setattr("app.agents.shared.account_plan.account_plan", lambda state: own[0])
    assert (await tools.get_postory_help(_ctx()))["facts"] == POSTORY_PRODUCT_FACTS
    with acting_for(SimpleNamespace(is_admin=True, is_app_reviewer=False)):
        assert (await tools.get_postory_help(_ctx()))["facts"] == PREVIEW_PRODUCT_FACTS
    own[0] = "the user's own plan"  # their own state opens the sheet
    assert (await tools.get_postory_help(_ctx()))["facts"] == f"the user's own plan\n\n{POSTORY_PRODUCT_FACTS}"


async def test_get_post_setup_lists_a_pinterest_accounts_boards_and_reads_them_once(monkeypatch):
    """Walk: "I can't see your boards" while the account had 7."""
    from app.agents.graph.pipeline import schedule_settings

    pin = str(uuid.uuid4())
    reads = []

    async def fake_read(user_id, ids):
        reads.append(list(ids))
        return {i: [{"value": "b1", "label": "Recipes"}, {"value": "b2", "label": "Travel"}] for i in ids}

    monkeypatch.setattr(schedule_settings, "read_account_choices", fake_read)
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts",
                        lambda user_id, state: [{"accounts": [{"id": pin, "primary": True}, {"id": X}], "issues": []}])
    ctx = _ctx(posts=[{"id": "a", "post": "one"}])
    ctx.state[CONNECTED_ACCOUNTS_KEY] = [*ACCOUNTS, {"id": pin, "platform": "pinterest", "username": "pins"}]
    out = await tools.get_post_setup(ctx, 1)
    assert out["accounts"][0]["boards"] == [{"board_id": "b1", "name": "Recipes"}, {"board_id": "b2", "name": "Travel"}]
    assert "boards" not in out["accounts"][1]                                   # X has none
    await tools.get_post_setup(ctx, 1)
    assert reads == [[pin]]                                                     # the settings action reuses it


async def test_get_post_setup_lists_a_discord_servers_channels(monkeypatch):
    from app.agents.graph.pipeline import schedule_settings

    server = str(uuid.uuid4())

    async def fake_read(user_id, ids):
        return {i: [{"value": "11", "label": "#general"}] for i in ids}

    monkeypatch.setattr(schedule_settings, "read_account_choices", fake_read)
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts",
                        lambda user_id, state: [{"accounts": [{"id": server, "primary": True}], "issues": []}])
    ctx = _ctx(posts=[{"id": "a", "post": "one"}])
    ctx.state[CONNECTED_ACCOUNTS_KEY] = [{"id": server, "platform": "discord", "username": None}]
    out = await tools.get_post_setup(ctx, 1)
    assert out["accounts"][0]["discord_channels"] == [{"channel_id": "11", "name": "#general"}]


async def test_get_post_setup_lists_the_posts_media_and_library_by_the_ids_an_edit_takes(monkeypatch):
    """Audit: removing a post's image, adding a library file or its alt text needs their ids."""
    from app.agents.graph.pipeline import post_library, post_media

    async def media_load(state, posts=None):
        state[post_media.POST_MEDIA_KEY] = {"a": [{"id": "m1", "type": "image"}]}

    async def library_load(state):
        state[post_library.LIBRARY_KEY] = [{"id": "f1", "type": "image", "name": "sunset.jpg", "date": "2026-11-20",
                                            "prompt": ""}]

    monkeypatch.setattr(post_media, "load", media_load)
    monkeypatch.setattr(post_library, "load", library_load)
    monkeypatch.setattr("app.services.sessions.card_issues.load_card_facts",
                        lambda user_id, state: [{"accounts": [{"id": X, "primary": True}], "issues": []}])
    out = await tools.get_post_setup(_ctx(posts=[{"id": "a", "post": "one"}]), 1)
    assert out["media"] == [{"media_id": "m1", "is": "image, uploaded to the post"}]
    assert out["library"] == [{"file_id": "f1", "is": "image, sunset.jpg", "date": "2026-11-20"}]


async def test_get_my_settings_reads_the_settings_block(monkeypatch):
    from app.agents.graph.pipeline import manage_settings

    monkeypatch.setattr(manage_settings, "settings_block", lambda state: "AI INSTRUCTIONS ... SKILLS: none")
    monkeypatch.setattr(tools, "_default_account", lambda state: "x @me")
    assert await tools.get_my_settings(_ctx()) == {"success": True, "settings": "AI INSTRUCTIONS ... SKILLS: none",
                                                   "default_account": "x @me"}
    monkeypatch.setattr(manage_settings, "settings_block", lambda state: "")
    assert (await tools.get_my_settings(_ctx()))["success"] is False
