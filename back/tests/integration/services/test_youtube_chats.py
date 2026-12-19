"""A YouTube channel's data in the Postory Agent's chats (``connectors/youtube_chats``):
a Disconnect and a dead grant clear the structured copies and the links in the assistant's replies,
the user's words, a draft's text and the names the assistant wrote stay,
and another account keeps its own; a connected channel's copies go before they are 30 days old."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.services.connectors import youtube_chats, youtube_data
from app.services.connectors.lifecycle import disconnect_connection
from tests.factories import make_connection, make_post, make_scheduled_post, make_user
from tests.integration.api.test_connectors_disconnect import _sessions_table  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

VIDEO = "ChatVideo01"
LINK = f"https://www.youtube.com/watch?v={VIDEO}"
AVATAR = "https://yt3.ggpht.com/face"
NOW = datetime.now(timezone.utc)


@pytest.fixture(params=["jsonb", "json"])
def chats(db, request, _sessions_table):  # noqa: F811
    """ADK's two tables, ``jsonb`` as on an older database and ``json`` as on a new one."""
    db.execute(text("CREATE TABLE IF NOT EXISTS events (id varchar(128), app_name varchar(128), user_id varchar(128), "
                    "session_id varchar(128), invocation_id varchar(256), timestamp timestamp, event_data jsonb)"))
    db.execute(text(f"ALTER TABLE sessions ALTER COLUMN state TYPE {request.param} USING state::{request.param}"))
    db.execute(text(
        f"ALTER TABLE events ALTER COLUMN event_data TYPE {request.param} USING event_data::{request.param}"))


@pytest.fixture()
def channel(db):
    user = make_user(db)
    row = make_connection(
        db, user, platform="youtube", platform_user_id=f"UC{uuid.uuid4().hex[:22]}", platform_username="same_name",
        platform_display_name="Ünique \"Title\"", platform_avatar_url=AVATAR, access_token="at", refresh_token=None,
        token_status="valid", token_expires_at=NOW + timedelta(hours=1), profile_refreshed_at=NOW)
    # Another network's account of the same handle: its copies are not this channel's.
    x = make_connection(db, user, platform="x", platform_username="same_name", platform_display_name="X Name")
    post = make_post(db, user, status="published")
    make_scheduled_post(db, user, post, row, status="success", platform_post_id=VIDEO, platform_post_url=LINK)
    db.commit()
    return user, row, x


def _state(row, x) -> dict:
    return {
        "social_connection_id": str(x.id), "social_connection_username": "same_name",
        "_connected_accounts": [{"id": str(row.id), "platform": "youtube", "username": "same_name"},
                                {"id": str(x.id), "platform": "x", "username": "same_name"}],
        "_account_contexts": {str(row.id): {"platform": "youtube", "username": "same_name", "bio": None}},
        "_turn_tail": "On YouTube @same_name I posted " + LINK,
        "posts": [{"content": "My channel: YouTube @same_name " + LINK, "parts": [LINK]}],
    }


def _event(row, x) -> dict:
    return {
        "author": "chat_agent",
        "content": {"parts": [
            {"text": "Posted to YouTube @same_name: " + LINK},
            {"function_response": {"name": "list_posts", "response": {
                "accounts": ["YouTube @same_name", "@same_name · YouTube", "@same_name · X", "X @same_name"],
                "default_account": "YouTube @same_name",
                "posts": [{"account": "YouTube @same_name", "permalink": LINK},
                          {"account": "X @same_name", "permalink": "https://x.com/same_name/status/1"}]}}}]},
        "actions": {"state_delta": {"social_connection_id": str(row.id), "social_connection_username": "same_name",
                                    "social_connection_avatar_url": AVATAR}},
    }


def _save(db, user, row, x, at=None):
    at = (at or NOW).replace(tzinfo=None)
    sid = uuid.uuid4().hex
    db.execute(text("INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
                    "VALUES ('postory', :u, :s, CAST(:j AS jsonb), :t, :t)"),
               {"u": str(user.id), "s": sid, "j": json.dumps(_state(row, x)), "t": at})
    db.execute(text("INSERT INTO events (id, app_name, user_id, session_id, invocation_id, timestamp, event_data) "
                    "VALUES (:e, 'postory', :u, :s, 'i', :t, CAST(:j AS jsonb))"),
               {"u": str(user.id), "s": sid, "e": uuid.uuid4().hex, "j": json.dumps(_event(row, x)), "t": at})
    db.commit()
    return sid


def _read(db, sid):
    return (db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar(),
            db.execute(text("SELECT event_data FROM events WHERE session_id = :s"), {"s": sid}).scalar())


def _assert_cleared(state, event, row_id, x_id, *, disconnected=False):
    assert state["_connected_accounts"] == [{"id": str(row_id), "platform": "youtube", "username": None},
                                            {"id": str(x_id), "platform": "x", "username": "same_name"}]
    # A disconnect takes the account out of the chat's own too.
    assert (state["_account_contexts"] == {} if disconnected
            else state["_account_contexts"][str(row_id)]["username"] is None)
    assert state["social_connection_username"] == "same_name"  # the X account's
    # A draft's text and the names stay; a link of the channel goes from what the assistant said.
    assert state["_turn_tail"] == "On YouTube @same_name I posted (link removed)"
    assert state["posts"] == [{"content": "My channel: YouTube @same_name " + LINK, "parts": [LINK]}]
    parts = event["content"]["parts"]
    assert parts[0]["text"] == "Posted to YouTube @same_name: (link removed)"
    assert parts[1]["function_response"]["response"] == {
        "accounts": ["your YouTube channel", "your YouTube channel", "@same_name · X", "X @same_name"],
        "default_account": "your YouTube channel",
        "posts": [{"account": "your YouTube channel", "permalink": None},
                  {"account": "X @same_name", "permalink": "https://x.com/same_name/status/1"}]}
    delta = event["actions"]["state_delta"]
    assert (delta["social_connection_username"], delta["social_connection_avatar_url"]) == (None, None)


async def test_a_disconnect_clears_the_chats(db, chats, channel, monkeypatch):
    user, row, x = channel
    monkeypatch.setattr("app.services.connector_revoke.enqueue_revoke", lambda *a, **k: None)
    sid, row_id, x_id = _save(db, user, row, x), row.id, x.id
    await disconnect_connection(db, user.id, row.id, None)
    _assert_cleared(*_read(db, sid), row_id, x_id, disconnected=True)


def test_a_dead_grant_clears_the_chats(db, chats, channel):
    user, row, x = channel
    sid = _save(db, user, row, x)
    youtube_data.forget_revoked(db, [row])
    db.commit()
    _assert_cleared(*_read(db, sid), row.id, x.id)


async def test_a_connected_channels_copies_go_before_they_are_30_days_old(db, chats, channel):
    user, row, x = channel
    new = _save(db, user, row, x, NOW - timedelta(days=youtube_data.STALE_DAYS - 1))
    old = _save(db, user, row, x, NOW - timedelta(days=youtube_data.STALE_DAYS, hours=1))
    assert await youtube_data.sweep_one(db, row, NOW) == "kept"
    assert _read(db, new) == (_state(row, x), _event(row, x))
    _assert_cleared(*_read(db, old), row.id, x.id)


def test_a_channel_no_chat_names_changes_nothing(db, chats, channel):
    user, row, x = channel
    sid = _save(db, user, row, x)
    other = make_connection(db, make_user(db), platform="youtube", platform_username="same_name")
    assert youtube_data.forget_chats(db, other) == 0
    assert _read(db, sid) == (_state(row, x), _event(row, x))


def test_the_labels_are_the_shared_formatters_own(db, chats, channel):
    """The labels the AI apps' and the agent's tools write (``mcp/default_account``)."""
    from app.mcp.default_account import label
    from app.services.studio_publish import _account_label

    user, row, x = channel
    cleared = youtube_chats._Channel(row, [], {"same_name"}).clear(
        {"accounts": [label(row), _account_label(row), label(x), _account_label(x)]})
    assert cleared == {"accounts": ["your YouTube channel"] * 2 + [label(x), _account_label(x)]}


def _marker(db, sid):
    return db.execute(text("SELECT update_time FROM sessions WHERE id = :s"), {"s": sid}).scalar()


def test_a_turn_that_lands_meanwhile_is_kept(db, chats, channel, monkeypatch):
    """Between the scan and the write a turn commits: what it wrote stays, and only the channel's
    data goes. ADK's marker stays: a run that loaded the chat before the commit is not failed."""
    user, row, x = channel
    sid = _save(db, user, row, x)
    was, found = _marker(db, sid), youtube_chats._found

    def scan_then_a_turn(*args):
        rows = found(*args)
        if "sessions" in args:
            db.execute(text("UPDATE sessions SET state = jsonb_set(state::jsonb, '{new_draft}', '\"kept\"') WHERE id = :s"),
                       {"s": sid})
        return rows

    monkeypatch.setattr(youtube_chats, "_found", scan_then_a_turn)
    assert youtube_data.forget_chats(db, row) == 2
    db.commit()
    state, event = _read(db, sid)
    assert state.pop("new_draft") == "kept"
    _assert_cleared(state, event, row.id, x.id)
    assert _marker(db, sid) == was


# ─── links in the assistant's words ─────────────────────────


@pytest.mark.parametrize("said, left", [
    (f"Live: {LINK}.", "Live: (link removed)."),
    (f"Live: https://youtu.be/{VIDEO}?t=3, and [Watch it]({LINK}&t=1s)!", "Live: (link removed), and Watch it!"),
    (f"**{LINK}** (`{VIDEO}`) <https://youtube.com/shorts/{VIDEO}>",
     "**(link removed)** (`(link removed)`) <(link removed)>"),
    (f"[{LINK}]({LINK})", "(link removed)"),
    # Another video, or an id that only contains this one, is not this channel's.
    (f"See https://youtu.be/Other_vid01 and x{VIDEO} and {VIDEO}-2", None),
    (f"The word {VIDEO.lower()} and @same_name on YouTube", None),
])
def test_a_reply_loses_the_links_of_the_stored_ids_alone(channel, said, left):
    _user, row, _x = channel
    assert youtube_chats._Channel(row, [VIDEO], {"same_name"}).words_of(said) == (said if left is None else left)


def test_the_channels_own_id_goes_and_a_channel_of_no_id_changes_nothing(channel):
    _user, row, _x = channel
    found = youtube_chats._Channel(row, [], set())
    assert found.words_of(f"https://www.youtube.com/channel/{row.platform_user_id} is yours") == "(link removed) is yours"
    row.platform_user_id = None
    assert youtube_chats._Channel(row, [], set()).words_of("anything") == "anything"


def _chat(db, user, sid):
    """The events' own chat: ADK's table, once an earlier suite made it, holds the foreign key to it."""
    db.execute(text("INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
                    "VALUES ('postory', :u, :s, '{}', :t, :t) ON CONFLICT DO NOTHING"),
               {"u": str(user.id), "s": sid, "t": NOW.replace(tzinfo=None)})


def _say(db, user, sid, author, part):
    _chat(db, user, sid)
    eid = uuid.uuid4().hex
    db.execute(text("INSERT INTO events (id, app_name, user_id, session_id, invocation_id, timestamp, event_data) "
                    "VALUES (:e, 'postory', :u, :s, 'i', :t, CAST(:j AS jsonb))"),
               {"u": str(user.id), "s": sid, "e": eid, "t": NOW.replace(tzinfo=None),
                "j": json.dumps({"author": author, "content": {"parts": [part]}})})
    return eid


def _said(db, eid):
    return db.execute(text("SELECT event_data FROM events WHERE id = :e"), {"e": eid}).scalar()["content"]["parts"][0]


def test_the_users_messages_and_a_writers_draft_keep_their_links(db, chats, channel):
    user, row, _x = channel
    sid = uuid.uuid4().hex
    kept = {author: _say(db, user, sid, author, {"text": f"mine {LINK}"}) for author in ("user", "writer_sonnet")}
    call = _say(db, user, sid, "chat_agent", {"function_call": {"name": "create_posts", "args": {"text": LINK}}})
    reply = _say(db, user, sid, "chat_agent", {"text": f"Channel {row.platform_user_id}"})
    db.commit()
    youtube_data.forget_revoked(db, [row])
    db.commit()
    assert all(_said(db, eid) == {"text": f"mine {LINK}"} for eid in kept.values())
    assert _said(db, call)["function_call"]["args"] == {"text": LINK}
    assert _said(db, reply) == {"text": "Channel (link removed)"}


def test_a_video_youtube_no_longer_has_takes_its_links_and_no_name(db, chats, channel):
    """The channel lives on: its names stay, and so does the link of another video."""
    user, row, x = channel
    sid = _save(db, user, row, x)
    other = _say(db, user, sid, "chat_agent", {"text": "https://youtu.be/Other_vid01"})
    db.commit()
    assert youtube_data.forget_videos(db, row.id, {VIDEO}) == 1
    db.commit()
    state = db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar()
    assert state["_connected_accounts"] == _state(row, x)["_connected_accounts"]
    assert state["_turn_tail"].endswith("I posted (link removed)")
    event = db.execute(text("SELECT event_data FROM events WHERE session_id = :s AND id <> :o"),
                       {"s": sid, "o": other}).scalar()
    assert event["content"]["parts"][0]["text"] == "Posted to YouTube @same_name: (link removed)"
    response = event["content"]["parts"][1]["function_response"]["response"]
    assert response["posts"][0] == {"account": "YouTube @same_name", "permalink": None}
    assert event["actions"] == _event(row, x)["actions"]
    assert _said(db, other) == {"text": "https://youtu.be/Other_vid01"}


# ─── the chat agent's memory, and a turn that outlives the scrub ───


def _memory(db, user, sid, said):
    """An ADK compaction event: the chat agent's summary, authored ``user``, no content of its own."""
    _chat(db, user, sid)
    eid = uuid.uuid4().hex
    db.execute(text("INSERT INTO events (id, app_name, user_id, session_id, invocation_id, timestamp, event_data) "
                    "VALUES (:e, 'postory', :u, :s, 'i', :t, CAST(:j AS jsonb))"),
               {"u": str(user.id), "s": sid, "e": eid, "t": NOW.replace(tzinfo=None), "j": json.dumps({
                   "author": "user", "actions": {"compaction": {
                       "start_timestamp": 1.0, "end_timestamp": 2.0,
                       "compacted_content": {"role": "model", "parts": [{"text": said}]}}}})})
    return eid


def _remembered(db, eid):
    data = db.execute(text("SELECT event_data FROM events WHERE id = :e"), {"e": eid}).scalar()
    return data["actions"]["compaction"]["compacted_content"]["parts"][0]["text"]


def test_the_chat_agents_memory_loses_the_links(db, chats, channel):
    user, row, _x = channel
    memory = _memory(db, user, uuid.uuid4().hex, f"Posted {LINK}, channel {row.platform_user_id}; see youtu.be/Other_vid01")
    db.commit()
    youtube_data.forget_revoked(db, [row])
    db.commit()
    assert _remembered(db, memory) == "Posted (link removed), channel (link removed); see youtu.be/Other_vid01"


def test_the_memory_keeps_its_key_names_in_adk():
    """The path ``youtube_chats`` reads is how ADK stores the event (``schemas/v1``)."""
    from google.adk.events.event import Event
    from google.adk.events.event_actions import EventActions, EventCompaction
    from google.genai import types

    event = Event(author="user", actions=EventActions(compaction=EventCompaction(
        start_timestamp=1.0, end_timestamp=2.0,
        compacted_content=types.Content(role="model", parts=[types.Part(text="m")]))))
    stored = event.model_dump(exclude_none=True, mode="json")
    assert stored["actions"]["compaction"]["compacted_content"]["parts"][0]["text"] == "m"


@pytest.fixture()
def queued(monkeypatch):
    """The Celery tasks queued, as (name, args, options); none runs."""
    from celery.app.task import Task

    sent = []
    monkeypatch.setattr(Task, "apply_async", lambda self, args=None, kwargs=None, **options: sent.append(
        (self.name, args or (), options)))
    monkeypatch.setattr("app.services.connector_revoke.enqueue_revoke", lambda *a, **k: None)
    return sent


def _run(queued):
    """Run each queued repeat once, as the worker does."""
    from app.celery_app import celery_app

    due = [(name, args, options) for name, args, options in queued if name.startswith("app.tasks.youtube_data.")]
    for name, args, _options in due:
        celery_app.tasks[name].apply(args=args, throw=True)
    return due


@pytest.mark.parametrize("how", ["disconnect", "dead grant"])
async def test_a_reply_that_lands_after_the_scrub_loses_its_link(db, chats, channel, queued, how):
    """A turn running through the scrub appends its reply and memory later; the ids are gone from the rows."""
    from app.turn_worker.turn import HARD_LIMIT_S, TURN_TIMEOUT_S

    user, row, x = channel
    row_id, x_id, channel_id = row.id, x.id, row.platform_user_id
    if how == "disconnect":
        await disconnect_connection(db, user.id, row.id, None)
    else:
        row.token_status = "revoked"  # as ``GoogleConnect._revoke_grant`` does first
        youtube_data.forget_revoked(db, [row])
        assert queued == []  # nothing before the commit
        db.commit()
    sid = uuid.uuid4().hex
    late = _say(db, user, sid, "chat_agent", {"text": f"Live: {LINK} on {channel_id}"})
    mine = _say(db, user, sid, "user", {"text": LINK})
    memory = _memory(db, user, sid, f"Posted {LINK}")
    db.commit()

    [(_name, args, options)] = _run(queued)
    assert TURN_TIMEOUT_S + HARD_LIMIT_S < options["countdown"] < 3600  # under the broker's visibility timeout
    assert all(secret not in str(args) for secret in (VIDEO, channel_id, "same_name", str(row_id)))
    assert _said(db, late) == {"text": "Live: (link removed) on (link removed)"}
    assert _said(db, mine) == {"text": LINK}
    assert _remembered(db, memory) == "Posted (link removed)"
    again = _save(db, user, SimpleNamespace(id=row_id), SimpleNamespace(id=x_id))
    _run(queued)  # a second delivery clears what is there and changes nothing else
    _assert_cleared(*_read(db, again), row_id, x_id)
    assert len(queued) == 1  # the repeat queues no repeat


def test_the_turns_results_and_the_tools_account_label_lose_the_channel(db, chats, channel, queued):
    """The executor's ledger holds what the reply told, ``get_account_data`` "youtube @handle"."""
    user, row, _x = channel
    row.platform_username = "own_name"
    db.commit()
    ledger = {"turn": "t", "done": {"1": {"ok": True, "text": f"Your post — YouTube @own_name: {LINK}", "post_ids": ["p"]}}}
    sid = uuid.uuid4().hex
    db.execute(text("INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) VALUES "
                    "('postory', :u, :s, CAST(:j AS jsonb), now(), now())"),
               {"u": str(user.id), "s": sid, "j": json.dumps({"_v2_ledger": ledger})})
    tool = _say(db, user, sid, "chat_agent", {"function_response": {"response": {
        "accounts": [{"account": "youtube @own_name"}, {"account": "x @same_name"}]}}})
    db.commit()
    youtube_data.forget_revoked(db, [row])
    db.commit()
    state = db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar()
    assert state["_v2_ledger"] == {"turn": "t", "done": {"1": {
        "ok": True, "text": "Your post — your YouTube channel: (link removed)", "post_ids": ["p"]}}}
    assert _said(db, tool)["function_response"]["response"]["accounts"] == [
        {"account": "your YouTube channel"}, {"account": "x @same_name"}]


def test_a_rolled_back_scrub_repeats_nothing(db, chats, channel, queued):
    _user, row, _x = channel
    youtube_data.forget_revoked(db, [row])
    db.rollback()
    db.commit()
    assert queued == []


async def test_a_channel_connected_again_keeps_its_names_and_new_links(db, chats, channel, queued):
    user, row, _x = channel
    channel_id = row.platform_user_id
    await disconnect_connection(db, user.id, row.id, None)
    new = make_connection(db, user, platform="youtube", platform_user_id=channel_id, platform_username="same_name",
                          token_status="valid")
    post = make_post(db, user, status="published")
    make_scheduled_post(db, user, post, new, status="success", platform_post_id="NewVideo_01")
    sid = uuid.uuid4().hex
    reply = _say(db, user, sid, "chat_agent", {"text": f"{LINK} https://youtu.be/NewVideo_01 {channel_id}"})
    tool = _say(db, user, sid, "chat_agent", {"function_response": {"response": {
        "accounts": [{"platform": "youtube", "username": "same_name"}]}}})
    db.commit()
    _run(queued)
    assert _said(db, reply) == {"text": f"(link removed) https://youtu.be/NewVideo_01 {channel_id}"}
    assert _said(db, tool)["function_response"]["response"]["accounts"][0]["username"] == "same_name"


def test_a_gone_video_is_looked_for_again_too(db, chats, channel, queued):
    user, row, _x = channel
    youtube_data.forget_videos(db, row.id, {VIDEO})
    db.commit()
    late = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": f"{LINK} {row.platform_user_id}"})
    db.commit()
    _run(queued)
    assert _said(db, late) == {"text": f"(link removed) {row.platform_user_id}"}


def test_a_broker_that_refuses_never_blocks(db, chats, channel, monkeypatch, caplog):
    from celery.app.task import Task

    def refuse(self, *args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(Task, "apply_async", refuse)
    _user, row, _x = channel
    youtube_data.forget_revoked(db, [row])
    db.commit()
    assert row.access_token is None
    [lost] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert "repeat" in lost.getMessage()


def test_a_repeat_that_keeps_failing_is_logged_without_its_ids(db, monkeypatch, caplog):
    from app.tasks.connector_revoke import MAX_RETRIES
    from app.tasks.youtube_data import repeat_chat_forget

    calls = []

    def fail(_db, _sealed):
        calls.append(1)
        raise ValueError(LINK)

    monkeypatch.setattr(youtube_chats, "run_repeat", fail)
    repeat_chat_forget.apply(args=["sealed"])
    assert len(calls) == MAX_RETRIES + 1  # about a day, as a revoke is
    [lost] = [r for r in caplog.records if r.levelname == "ERROR"]
    assert f"{MAX_RETRIES + 1} times (ValueError)" in lost.getMessage() and VIDEO not in caplog.text


def test_a_chat_already_read_shows_the_scrubbed_reply(db, chats, channel):
    """Each API process keeps a chat's parsed messages (``sessions/messages``): qa's reproducer, round 1."""
    from google.adk.events.event import Event

    from app.services.sessions.messages import events_to_messages, invalidate_messages_cache

    user, row, _x = channel
    sid = uuid.uuid4().hex
    first = _say(db, user, sid, "chat_agent", {"text": f"Live: {LINK}"})
    db.commit()

    def shown():
        rows = db.execute(text("SELECT id, event_data FROM events WHERE session_id = :s ORDER BY id = :first DESC"),
                          {"s": sid, "first": first})
        events = [Event.model_validate({"id": eid, **data}) for eid, data in rows]
        return [m.content for m in events_to_messages(events, sid)[0]]

    assert shown() == [f"Live: {LINK}"]
    youtube_data.forget_revoked(db, [row])
    db.commit()
    assert shown() == ["Live: (link removed)"]
    # A later clearing of the same reply shows too.
    _say(db, user, sid, "chat_agent", {"text": "https://youtu.be/Other_vid01"})
    db.commit()
    assert shown() == ["Live: (link removed)", "https://youtu.be/Other_vid01"]
    other = make_connection(db, user, platform="youtube", platform_username="second", platform_user_id="UCsecond")
    youtube_chats.forget(db, other, ["Other_vid01"])
    db.commit()
    assert shown() == ["Live: (link removed)", "(link removed)"]
    invalidate_messages_cache(sid)


async def test_a_channel_connected_again_with_every_video_repeats_nothing(db, chats, channel, queued):
    """The repeat has no id left to look for (qa round 2: its SQL had no condition)."""
    user, row, _x = channel
    channel_id = row.platform_user_id
    await disconnect_connection(db, user.id, row.id, None)
    new = make_connection(db, user, platform="youtube", platform_user_id=channel_id, platform_username="same_name",
                          token_status="valid")
    make_scheduled_post(db, user, make_post(db, user, status="published"), new, status="success", platform_post_id=VIDEO)
    reply = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": f"{LINK} {channel_id}"})
    db.commit()
    [(_name, [sealed], _options)] = queued
    assert youtube_chats.run_repeat(db, sealed) == 0
    assert _said(db, reply) == {"text": f"{LINK} {channel_id}"}


# ─── the channel's names in the assistant's words ───────────

YOURS = "your YouTube channel"


def _named(*names, shared=(), links_only=False, ids=(VIDEO,), picture=None, still=None):
    username, title = names
    row = SimpleNamespace(id=uuid.uuid4(), platform="youtube", platform_user_id="UCnames", platform_username=username,
                          platform_display_name=title, platform_avatar_url=picture)
    return youtube_chats._Channel(row, ids, set(shared), links_only=links_only, still=still)


@pytest.mark.parametrize("said, left", [
    ("Posted to YouTube @my.chan-1.", f"Posted to {YOURS}."),
    ("Posted to @my.chan-1 · YouTube, and @my.chan-1!", f"Posted to {YOURS}, and {YOURS}!"),
    ("«Tom's \"Café\"» (my.chan-1): **Tom's \"Café\"**'s news", f"«{YOURS}» ({YOURS}): **{YOURS}**'s news"),
    ("[Tom's \"Café\"](https://youtube.com/@my.chan-1) or youtube.com/@my.chan-1/videos.",
     f"{YOURS} or (link removed)."),
    # Another case, a longer word or another handle is not the stored value.
    ("MY.CHAN-1 @my.chan-10 my.chan-1.example xmy.chan-1 tom's \"café\" a@my.chan-1", None),
    (f"{YOURS} and (link removed)", None),
    # Emphasis is no part of a word; a script written without spaces has no word to be part of.
    ("_my.chan-1_, __my.chan-1__ and _my.chan-1", f"_{YOURS}_, __{YOURS}__ and _my.chan-1"),
    ("チャンネルmy.chan-1です", f"チャンネル{YOURS}です"),
])
def test_a_reply_loses_the_channels_names(said, left):
    found = _named("my.chan-1", "Tom's \"Café\"")
    once = found.words_of(said)
    assert once == (said if left is None else left)
    assert found.words_of(once) == once  # the repeat changes nothing more


def test_a_name_another_account_shares_stays_and_links_only_keeps_names():
    said = "YouTube @same_name, @same_name and My Title"
    assert _named("same_name", "My Title", shared={"same_name"}).words_of(said) == (
        f"YouTube @same_name, @same_name and {YOURS}")
    assert _named("same_name", "My Title", links_only=True).words_of(said) == said


@pytest.mark.parametrize("names", [(None, None), ("", ""), ("...", "!!!"), ("—", "🔥"), ("A", "@"), ("@", " "),
                                   ("YouTube", "youtube")])
def test_a_name_that_is_no_word_replaces_nothing(names):
    said = "A new post... Wow!!! — 🔥 @ home (A) on YouTube"
    assert _named(*names).words_of(said) == said
    assert _named(*names, ids=()).words_of(said) == said


@pytest.mark.parametrize("title", ["your", "link", "removed", "channel"])
def test_a_title_inside_our_own_words_is_cleared_once(title):
    found = _named("handle_1", title)
    once = found.words_of(f"On {title}: {LINK} by @handle_1")
    assert once == f"On {YOURS}: (link removed) by {YOURS}" == found.words_of(once)


#: The hosted edition's analytics masking reads it too: it masks every name told here.
NAMES = json.loads((Path(__file__).parents[2] / "fixtures" / "youtube_names.json").read_text())


@pytest.mark.parametrize("name, told", [
    *((name, True) for name in NAMES["told"]), *((name, False) for name in [*NAMES["not_told"], None]),
])
def test_a_name_text_can_be_told_from(name, told):
    assert youtube_chats.can_be_told(name) is told


@pytest.mark.parametrize("url, path", [
    ("https://yt3.ggpht.com/ytc/AIdro_x=s88-c", "/ytc/AIdro_x"), ("https://yt3.googleusercontent.com/AB=w9=x", "/AB"),
    ("My Title", None), ("http://[", None), ("https://a.b/", None), ("", None), (None, None),
])
def test_one_picture_is_its_path_whatever_its_size(url, path):
    assert youtube_chats.picture_path(url) == path


FACE = "https://yt3.ggpht.com/ytc/AIdro_kFace-1"


@pytest.mark.parametrize("said, left", [
    (f"Its picture: {FACE}=s800-c-k-c0x00ffffff-no-rj.", "Its picture: (link removed)."),
    (f"{FACE}=s88 {FACE} yt3.googleusercontent.com/ytc/AIdro_kFace-1=s900-c", "(link removed) (link removed) (link removed)"),
    (f"![channel picture]({FACE}=s88-c) and [it]({FACE} \"Face\")", "channel picture and it"),
    (f"![]({FACE}=s88)<img src=\"{FACE}=s240\">", "<img src=\"(link removed)\">"),
    # Another picture, however alike, is not the stored one.
    (f"{FACE}b=s88 {FACE}-c https://yt3.ggpht.com/ytc/AIdro_other=s800 AIdro_kFace-1", None),
])
def test_a_reply_loses_the_channels_picture_at_any_size(said, left):
    found = _named("my.chan-1", "My Title", picture=f"{FACE}=s800-c-k-c0x00ffffff-no-rj")
    once = found.words_of(said)
    assert once == (said if left is None else left) and found.words_of(once) == once
    for kept in (_named("a.b", "My Title", links_only=True, picture=FACE),
                 _named("a.b", "My Title", picture=FACE, still={f"{FACE}=s88"})):
        assert kept.words_of(said) == said


async def test_the_names_go_from_replies_tails_and_memory_alone(db, chats, channel, queued):
    user, row, _x = channel
    title = row.platform_display_name
    sid = uuid.uuid4().hex
    db.execute(text("INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
                    "VALUES ('postory', :u, :s, CAST(:j AS jsonb), :t, :t)"),
               {"u": str(user.id), "s": sid, "t": NOW.replace(tzinfo=None),
                "j": json.dumps({"_turn_tail": f"on {title}", "posts": [{"content": title}]})})
    reply = _say(db, user, sid, "chat_agent", {"text": f"On {title} and @same_name"})
    kept = [_say(db, user, sid, author, {"text": f"mine: {title}"}) for author in ("user", "writer_sonnet")]
    memory = _memory(db, user, sid, f"Posts go to {title}")
    db.commit()
    await disconnect_connection(db, user.id, row.id, None)
    assert _said(db, reply) == {"text": f"On {YOURS} and @same_name"}
    assert [_said(db, one) for one in kept] == [{"text": f"mine: {title}"}] * 2
    assert _remembered(db, memory) == f"Posts go to {YOURS}"
    assert db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar() == {
        "_turn_tail": f"on {YOURS}", "posts": [{"content": title}]}


# ─── a renamed channel ──────────────────────────────────────


def _rename(monkeypatch, db, row, *, handle="new.handle", title="New Title", avatar="https://yt3.ggpht.com/new"):
    """YouTube answers a re-read with another handle, title and picture."""
    async def channel(_client, _token):
        return {"id": row.platform_user_id, "handle": handle, "title": title, "avatar_url": avatar, "subscribers": 1}

    async def gone(*_args):
        return set()

    monkeypatch.setattr(youtube_data, "_read_channel", channel)
    monkeypatch.setattr(youtube_data, "_gone_videos", gone)
    return youtube_data.refresh_channel(db, row)


def _state_of(db, user, state):
    sid = uuid.uuid4().hex
    db.execute(text("INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
                    "VALUES ('postory', :u, :s, CAST(:j AS jsonb), :t, :t)"),
               {"u": str(user.id), "s": sid, "t": NOW.replace(tzinfo=None), "j": json.dumps(state)})
    return sid


@pytest.fixture()
def named(db):
    """A YouTube channel with a handle of its own, and an X account sharing nothing."""
    user = make_user(db)
    row = make_connection(
        db, user, platform="youtube", platform_user_id=f"UC{uuid.uuid4().hex[:22]}", platform_username="old.handle",
        platform_display_name="Old Studio", platform_avatar_url=AVATAR, access_token="at", refresh_token=None,
        token_status="valid", token_expires_at=NOW + timedelta(hours=1), profile_refreshed_at=NOW - timedelta(days=8))
    make_connection(db, user, platform="x", platform_username="x_name", platform_display_name="X Name")
    db.commit()
    return user, row


OLD_WORDS = "Old Studio (YouTube @old.handle, youtube.com/@old.handle)"


async def test_a_rename_then_a_disconnect_leaves_no_name_in_the_replies(db, chats, named, queued, monkeypatch):
    user, row = named
    sid = _state_of(db, user, {"_turn_tail": OLD_WORDS, "posts": [{"content": OLD_WORDS}],
                               "_connected_accounts": [{"platform": "youtube", "username": "old.handle"}]})
    reply = _say(db, user, sid, "chat_agent", {"text": OLD_WORDS})
    mine = [_say(db, user, sid, author, {"text": OLD_WORDS}) for author in ("user", "writer_sonnet")]
    memory = _memory(db, user, sid, OLD_WORDS)
    db.commit()
    assert await _rename(monkeypatch, db, row) == "refreshed"
    cleared = f"{YOURS} ({YOURS}, (link removed))"
    assert _said(db, reply) == {"text": cleared}
    assert _remembered(db, memory) == cleared
    state = db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar()
    assert state == {"_turn_tail": cleared, "posts": [{"content": OLD_WORDS}],
                     "_connected_accounts": [{"platform": "youtube", "username": None}]}
    assert (row.platform_username, row.platform_display_name) == ("new.handle", "New Title")
    newer = _say(db, user, sid, "chat_agent", {"text": "On New Title"})
    db.commit()
    await disconnect_connection(db, user.id, row.id, None)
    assert (_said(db, reply), _said(db, newer)) == ({"text": cleared}, {"text": f"On {YOURS}"})
    assert [_said(db, one) for one in mine] == [{"text": OLD_WORDS}] * 2


async def test_a_rename_while_a_chat_is_busy_is_repeated(db, chats, named, queued, monkeypatch):
    """The reply that lands after the re-read committed loses the old names; the new ones, also one that
    holds an old one, stay while the channel is connected."""
    user, row = named
    await _rename(monkeypatch, db, row, title="New Old Studio")
    late = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": f"{OLD_WORDS}; New Old Studio, @new.handle"})
    mine = _say(db, user, uuid.uuid4().hex, "user", {"text": OLD_WORDS})
    db.commit()
    [(_name, args, options)] = _run(queued)
    assert options["countdown"] == youtube_chats.REPEAT_SECONDS and "Old Studio" not in str(args)
    assert _said(db, late) == {"text": f"{YOURS} ({YOURS}, (link removed)); New Old Studio, @new.handle"}
    assert _said(db, mine) == {"text": OLD_WORDS}
    _run(queued)
    assert _said(db, late)["text"].endswith("New Old Studio, @new.handle") and len(queued) == 1


async def test_a_rename_whose_chat_clearing_failed_keeps_the_old_names_for_the_next_sweep(
    db, chats, named, queued, monkeypatch,
):
    user, row = named
    reply = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": "On Old Studio"})
    db.commit()
    read_at, clear = row.profile_refreshed_at, youtube_chats._clear_events
    monkeypatch.setattr(youtube_chats, "_clear_events", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        await _rename(monkeypatch, db, row)
    db.rollback()  # as ``_each`` does
    db.refresh(row)
    assert (row.platform_display_name, row.profile_refreshed_at, queued) == ("Old Studio", read_at, [])
    monkeypatch.setattr(youtube_chats, "_clear_events", clear)
    assert await _rename(monkeypatch, db, row) == "refreshed"
    assert _said(db, reply) == {"text": f"On {YOURS}"}


async def test_a_rename_keeps_todays_rules_for_a_shared_or_one_character_name(db, chats, named, queued, monkeypatch):
    user, row = named
    row.platform_username, row.platform_display_name = "x_name", "A"
    reply = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": "A post on @x_name"})
    db.commit()
    await _rename(monkeypatch, db, row)
    assert _said(db, reply) == {"text": "A post on @x_name"}


NEW_FACE = "https://yt3.ggpht.com/ytc/AIdro_kNew"


@pytest.fixture()
def pictured(db, named):
    """The channel with a real picture, a chat that holds it and the new one, and the AI app log of both."""
    from app.models.mcp_oauth import McpCallLog

    user, row = named
    row.platform_avatar_url = f"{FACE}=s800"
    said = f"![face]({FACE}=s88) {FACE} {NEW_FACE}=s88"
    sid = _state_of(db, user, {"_turn_tail": said, "posts": [{"content": said}], "_connected_accounts": [
        {"platform": "youtube", "username": "old.handle", "avatar_url": f"{FACE}=s88"}]})
    reply = _say(db, user, sid, "chat_agent", {"text": said})
    mine = [_say(db, user, sid, author, {"text": said}) for author in ("user", "writer_sonnet")]
    memory = _memory(db, user, sid, said)
    logged = [McpCallLog(user_id=user.id, tool="t", status="ok", args={}, response_text=json.dumps({"avatar_url": url}),
                         created_at=datetime.now(timezone.utc) + timedelta(minutes=1))  # after the connect
              for url in (f"{FACE}=s240", f"{NEW_FACE}=s240")]
    db.add_all(logged)
    db.commit()

    def read():
        db.expire_all()
        state = db.execute(text("SELECT state FROM sessions WHERE id = :s"), {"s": sid}).scalar()
        assert [_said(db, one) for one in mine] == [{"text": said}] * 2  # the user's, a draft's
        assert state["posts"] == [{"content": said}]
        assert state["_turn_tail"] == _remembered(db, memory) == _said(db, reply)["text"]
        return (_said(db, reply)["text"], state["_connected_accounts"][0]["avatar_url"],
                [one.response_text is not None for one in logged])

    return user, row, read


async def test_a_changed_picture_alone_goes_from_the_chats_and_the_ai_app_log(
    db, chats, pictured, queued, monkeypatch,
):
    user, row, read = pictured
    await _rename(monkeypatch, db, row, handle="old.handle", title="Old Studio", avatar=f"{NEW_FACE}=s800")
    assert read() == (f"face (link removed) {NEW_FACE}=s88", None, [False, True])
    late = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": f"{FACE}=s88 Old Studio {NEW_FACE}=s88"})
    db.commit()
    _run(queued)
    assert _said(db, late) == {"text": f"(link removed) Old Studio {NEW_FACE}=s88"}
    await disconnect_connection(db, user.id, row.id, None)
    assert read() == ("face (link removed) (link removed)", None, [False, False])


async def test_the_repeat_drops_the_picture_from_the_ai_app_log(db, chats, pictured, queued, monkeypatch):
    from app.models.mcp_oauth import McpCallLog

    user, row, _read_ = pictured
    await _rename(monkeypatch, db, row, handle="old.handle", title="Old Studio", avatar=f"{NEW_FACE}=s800")
    late = [McpCallLog(user_id=user.id, tool="t", status="ok", args={}, response_text=url)
            for url in (f"{FACE}=s88", f"{NEW_FACE}=s88", "old.handle")]
    db.add_all(late)
    db.commit()
    _run(queued)
    db.expire_all()
    assert [one.response_text is not None for one in late] == [False, True, True]


async def test_another_size_of_the_same_picture_changes_nothing(db, chats, pictured, queued, monkeypatch):
    user, row, read = pictured
    before = read()
    await _rename(monkeypatch, db, row, handle="old.handle", title="Old Studio", avatar=f"{FACE}=s88")
    assert read() == before and queued == []


@pytest.mark.parametrize("how", ["disconnect", "dead grant", "19 days", "held"])
async def test_the_picture_goes_with_the_rest(db, chats, pictured, queued, how, monkeypatch):
    user, row, read = pictured
    if how == "disconnect":
        await disconnect_connection(db, user.id, row.id, None)
    elif how == "dead grant":
        youtube_data.forget_revoked(db, [row])
        db.commit()
    elif how == "19 days":
        youtube_data.forget_chats(db, row, before=NOW + timedelta(days=1))
        db.commit()
    else:  # no channel can be read and nothing says whose failure it is: the picture leaves the row at 19 days
        async def silent(*_args):
            return youtube_data.NO_ANSWER

        monkeypatch.setattr(youtube_data, "refresh_channel", silent)
        monkeypatch.setattr(youtube_data, "forget_chats", lambda *a, **kw: 0)  # copies younger than that
        row.profile_refreshed_at = NOW - timedelta(days=youtube_data.STALE_DAYS, hours=1)
        db.commit()
        assert await youtube_data.sweep_one(db, row, NOW) == "held"
    said, field, logged = read()
    assert said == f"face (link removed) {NEW_FACE}=s88" and field is None
    assert logged == [how == "19 days", True]  # the log has its own clock


async def test_an_unchanged_channel_clears_and_queues_nothing(db, chats, named, queued, monkeypatch):
    user, row = named
    reply = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": OLD_WORDS})
    db.commit()
    await _rename(monkeypatch, db, row, handle="old.handle", title="Old Studio", avatar=AVATAR)
    assert _said(db, reply) == {"text": OLD_WORDS} and queued == []


async def test_a_channel_renamed_and_connected_again_before_the_repeat(db, chats, named, queued):
    """Disconnected as Old Studio, back as New Title within the half hour: the late reply's old name still goes."""
    user, row = named
    channel_id = row.platform_user_id
    await disconnect_connection(db, user.id, row.id, None)
    make_connection(db, user, platform="youtube", platform_user_id=channel_id, platform_username="new.handle",
                    platform_display_name="New Title", token_status="valid")
    late = _say(db, user, uuid.uuid4().hex, "chat_agent", {"text": f"Old Studio is New Title, {channel_id}"})
    db.commit()
    _run(queued)
    assert _said(db, late) == {"text": f"{YOURS} is New Title, {channel_id}"}
