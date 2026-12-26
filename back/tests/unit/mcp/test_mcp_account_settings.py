"""What a user sets by hand on one account, now on MCP and ``/api/v1`` too:
its posting slots (times, on/off) and
finisher — ``get_publish_settings`` / ``update_publish_settings`` and
``GET|PATCH /api/v1/accounts/{id}/publish-settings`` — and its bio, writing-profile
text and posting language on ``get_instructions`` / ``update_instructions``.

* one engine: a value set here is what the app's own routes answer, and the app's
  routes still refuse as before (``services/publish/account_prefs``,
  ``account_voice.save_settings``);
* only what is sent changes; a refusal (another user's account, a network with no
  finisher, a text over the limit, bad slots, no publish scope, a profile not
  ready) changes nothing;
* a posting language sent back to automatic starts the app's one read of it.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.models.social_connection import SocialConnection
from app.services import api_keys
from tests.factories import make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def solo(db, monkeypatch):
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    linkedin = make_x_connection(db, user, platform="linkedin", platform_user_id="li-1", platform_username="me-li")
    db.flush()
    as_caller(monkeypatch, db, user)
    return user, x, linkedin


def _prefs(db, connection) -> ConnectionPublishPrefs | None:
    db.expire_all()
    return db.query(ConnectionPublishPrefs).filter(ConnectionPublishPrefs.connection_id == connection.id).first()


def _conn(db, connection) -> SocialConnection:
    db.expire_all()
    return db.get(SocialConnection, connection.id)


# --------------------------------------------------------------------------- #
# get_publish_settings / update_publish_settings
# --------------------------------------------------------------------------- #
async def test_read_set_and_read_back_as_the_apps_routes_answer(db, fake_redis, solo):
    from app.api.routes.connection_publish_prefs import _answer as web_prefs
    from app.mcp.tools_insights import get_posting_slots
    from app.mcp.tools_publish_settings import get_publish_settings, update_publish_settings
    from app.services.publish.queue import account_slots

    user, x, _li = solo
    read = await get_publish_settings(connection_id=str(x.id))
    assert read["slots"]["enabled"] is True and read["slots"]["source"] in ("default", "best_hours")
    assert read["finisher"] == {"supported": True, "enabled": False, "text": "", "delay_seconds": None,
                                "min_parts": 2}

    answer = await update_publish_settings(
        connection_id=str(x.id),
        slots=[{"weekday": 0, "time": "09:30"}, {"weekday": 0, "time": "09:30"}, {"weekday": 4, "time": "18:00"}],
        finisher_text="  Follow for more  ", finisher_enabled=True, finisher_delay_seconds=120, finisher_min_parts=3,
    )
    assert answer["slots"]["weekly"] == [{"weekday": 0, "time": "09:30"}, {"weekday": 4, "time": "18:00"}]
    assert answer["slots"]["source"] == "user"
    assert answer["finisher"] == {"supported": True, "enabled": True, "text": "Follow for more",
                                  "delay_seconds": 120, "min_parts": 3}
    assert sorted(answer["changed"]) == sorted(
        ["slots", "finisher_text", "finisher_enabled", "finisher_delay_seconds", "finisher_min_parts"])
    assert answer["settings_url"].endswith(f"/accounts/{x.id}")

    # The app's own reads see the same values.
    prefs = _prefs(db, x)
    web = web_prefs(db, _conn(db, x), prefs)
    assert (web.finisher_enabled, web.finisher_text, web.finisher_delay_seconds, web.finisher_min_parts) == (
        True, "Follow for more", 120, 3)
    found = account_slots(db, _conn(db, x))
    assert [s.as_dict() for s in found.slots] == answer["slots"]["weekly"] and found.source == "user"
    assert (await get_publish_settings(connection_id=str(x.id)))["slots"] == answer["slots"]

    # Off: the queue is gone, the times stay; get_posting_slots says so too.
    off = await update_publish_settings(connection_id=str(x.id), slots_enabled=False)
    assert off["changed"] == ["slots_enabled"]
    assert off["slots"]["enabled"] is False and off["slots"]["weekly"] == answer["slots"]["weekly"]
    assert off["finisher"] == answer["finisher"]  # absent fields change nothing
    queue = await get_posting_slots(connection_id=str(x.id), queue=True)
    assert queue["slots_enabled"] is False and queue["slots"] == []

    # Back on, the same value again is a success with nothing changed; [] is the defaults.
    on = await update_publish_settings(connection_id=str(x.id), slots_enabled=True)
    assert on["slots"]["enabled"] is True
    again = await update_publish_settings(connection_id=str(x.id), slots_enabled=True)
    assert again["changed"] == []
    defaults = await update_publish_settings(connection_id=str(x.id), slots=[])
    assert defaults["slots"]["source"] != "user" and defaults["changed"] == ["slots"]

    # A text only: the switch and the timing stay; "" clears the text, off.
    await update_publish_settings(connection_id=str(x.id), finisher_enabled=False)
    text_only = await update_publish_settings(connection_id=str(x.id), finisher_text="New close")
    assert text_only["finisher"] == {"supported": True, "enabled": False, "text": "New close",
                                     "delay_seconds": 120, "min_parts": 3}
    cleared = await update_publish_settings(connection_id=str(x.id), finisher_text="", finisher_delay_seconds=0)
    assert cleared["finisher"]["text"] == "" and cleared["finisher"]["delay_seconds"] is None


def _snapshot(db, connection) -> tuple:
    prefs = _prefs(db, connection)
    if prefs is None:
        return None
    return (list(prefs.slots), prefs.slots_enabled, prefs.finisher_text, prefs.finisher_enabled,
            prefs.finisher_delay_seconds, prefs.finisher_min_parts)


@pytest.mark.parametrize("ask, code, field", [
    ({}, "invalid_argument", None),
    ({"slots": [{"weekday": 7, "time": "09:00"}]}, "invalid_argument", None),
    ({"slots": [{"weekday": 1, "time": "25:00"}]}, "invalid_argument", None),
    ({"slots": [{"weekday": 1, "time": "9:00"}], "finisher_text": "ok"}, "invalid_argument", None),
    ({"finisher_enabled": True, "finisher_text": ""}, "invalid_argument", "finisher_text"),
    ({"finisher_delay_seconds": 5}, "invalid_argument", None),
])
async def test_refusals_change_nothing(db, fake_redis, solo, ask, code, field):
    from app.mcp.tools_publish_settings import update_publish_settings

    _user, x, _li = solo
    await update_publish_settings(connection_id=str(x.id), slots=[{"weekday": 3, "time": "12:00"}],
                                  finisher_text="Kept", finisher_enabled=True)
    before = _snapshot(db, x)
    with pytest.raises(ToolError) as raised:
        await update_publish_settings(connection_id=str(x.id), **ask)
    body = _error(raised)
    assert body["code"] == code, body
    if field:
        assert body.get("field") == field, body
    assert _snapshot(db, x) == before


async def test_a_text_over_the_networks_limit_names_it(db, fake_redis, solo):
    from app.mcp.tools_publish_settings import update_publish_settings

    user, _x, _li = solo
    sky = make_x_connection(db, user, platform="bluesky", platform_user_id="did:plc:me", platform_username="me.bsky")
    db.flush()
    with pytest.raises(ToolError) as raised:
        await update_publish_settings(connection_id=str(sky.id), finisher_text="y" * 400,
                                      slots=[{"weekday": 2, "time": "10:00"}])
    body = _error(raised)
    assert (body["code"], body["field"], body["count"], body["limit"]) == ("invalid_argument", "finisher_text", 400, 300)
    assert body["platform"] == "bluesky"
    assert _prefs(db, sky) is None


async def test_no_finisher_network_another_users_account_and_no_publish_scope(db, fake_redis, solo, monkeypatch):
    from app.mcp.tools_publish_settings import get_publish_settings, update_publish_settings

    user, x, linkedin = solo
    # LinkedIn sends no reply chain: the registry's refusal, and the slots sent beside it are not saved.
    assert (await get_publish_settings(connection_id=str(linkedin.id)))["finisher"]["supported"] is False
    with pytest.raises(ToolError) as raised:
        await update_publish_settings(connection_id=str(linkedin.id), finisher_text="Bye",
                                      slots=[{"weekday": 1, "time": "08:00"}])
    body = _error(raised)
    assert (body["code"], body["capability"], body["network"]) == ("capability_unsupported", "finisher", "linkedin")
    assert _prefs(db, linkedin) is None
    # Its slots alone are fine: every network has a queue.
    assert (await update_publish_settings(connection_id=str(linkedin.id), slots_enabled=False))["slots"]["enabled"] is False

    other = make_user(db)
    theirs = make_x_connection(db, other, platform_user_id="2", platform_username="them")
    db.flush()
    for call in (get_publish_settings(connection_id=str(theirs.id)),
                 update_publish_settings(connection_id=str(theirs.id), slots_enabled=False)):
        with pytest.raises(ToolError) as raised:
            await call
        assert _error(raised)["code"] == "not_found"
    assert _prefs(db, theirs) is None

    # The write changes what queued posts send: it needs Publish & schedule.
    from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_READ

    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS])
    with pytest.raises(ToolError) as raised:
        await update_publish_settings(connection_id=str(x.id), slots_enabled=False)
    assert _error(raised)["code"] == "scope_required"
    assert _prefs(db, x) is None
    assert (await get_publish_settings(connection_id=str(x.id)))["slots"]["enabled"] is True


async def test_the_apps_routes_keep_their_codes(db, fake_redis, solo):
    """The routes moved onto the engine answer as before (their codes, 422)."""
    from fastapi import HTTPException

    from app.api.routes.connection_publish_prefs import update_publish_prefs
    from app.api.routes.connection_slots import update_posting_slots_enabled
    from app.schemas.connection_publish_prefs import PublishPrefsUpdate
    from app.schemas.connection_slots import PostingSlotsEnabledUpdate

    user, x, linkedin = solo
    sky = make_x_connection(db, user, platform="bluesky", platform_user_id="did:plc:me", platform_username="me.bsky")
    db.flush()
    request = None
    call = getattr(update_publish_prefs, "__wrapped__", update_publish_prefs)
    for conn, body, code in (
        (linkedin, PublishPrefsUpdate(), "finisher_unsupported"),
        (x, PublishPrefsUpdate(finisher_enabled=True), "finisher_text_required"),
        (sky, PublishPrefsUpdate(finisher_text="z" * 400), "finisher_too_long"),
    ):
        with pytest.raises(HTTPException) as raised:
            call(request, conn.id, body, user, db)
        assert (raised.value.status_code, raised.value.code) == (422, code)
    enabled = getattr(update_posting_slots_enabled, "__wrapped__", update_posting_slots_enabled)
    assert enabled(request, x.id, PostingSlotsEnabledUpdate(enabled=False), user, db).enabled is False


# --------------------------------------------------------------------------- #
# The account page's bio, writing profile and posting language
# --------------------------------------------------------------------------- #
async def test_bio_profile_and_language_set_read_back_and_return_to_auto(db, fake_redis, solo, monkeypatch):
    from app.api.routes.connectors import get_account_settings  # noqa: F401  (the page's read, below)
    from app.mcp.tools_instructions import get_instructions, update_instructions
    from app.services import account_voice

    user, x, _li = solo
    row = next(a for a in (await get_instructions())["accounts"] if a["connection_id"] == str(x.id))
    assert row["bio"]["source"] == "auto" and row["writing_profile"] == {"text": "", "source": "auto"}
    assert row["posting_language"] == {"language": None, "source": None}

    answer = await update_instructions(connection_id=str(x.id), bio=" I build tools. ",
                                       writing_profile="Short, dry, no emoji.", posting_language="spanish")
    # The page's switch is on by default: with a profile of the user's own it now applies.
    assert sorted(answer["changed"]) == ["bio", "posting_language", "use_writing_profile", "writing_profile"]
    row = next(a for a in answer["accounts"] if a["connection_id"] == str(x.id))
    assert row["use_writing_profile"] is True
    assert row["bio"] == {"text": "I build tools.", "source": "user"}
    assert row["writing_profile"] == {"text": "Short, dry, no emoji.", "source": "user"}
    assert row["posting_language"] == {"language": "Spanish", "source": "user"}
    # The account page's own payload holds the same values.
    page = account_voice.account_settings_response(db, _conn(db, x))
    assert (page.bio_override, page.bio_auto_enabled) == ("I build tools.", False)
    assert (page.voice_profile_override, page.voice_profile_auto) == ("Short, dry, no emoji.", False)
    assert (page.posting_language, page.posting_language_source) == ("Spanish", "user")

    # Absent fields change nothing; the same values again change nothing.
    same = await update_instructions(connection_id=str(x.id), bio="I build tools.")
    assert same["changed"] == []
    assert _conn(db, x).voice_profile_override == "Short, dry, no emoji."

    # "" hands each back to what Postory reads; the language read starts after the answer.
    reads = []

    async def _read(connection_id):
        reads.append(str(connection_id))

    monkeypatch.setattr(account_voice, "start_language_read", lambda *a, **k: True)
    monkeypatch.setattr(account_voice, "read_card_language", _read)
    back = await update_instructions(connection_id=str(x.id), bio="", writing_profile="", posting_language="")
    row = next(a for a in back["accounts"] if a["connection_id"] == str(x.id))
    assert row["bio"]["source"] == "auto" and row["writing_profile"]["source"] == "auto"
    assert row["posting_language"] == {"language": None, "source": None, "reading": True}
    await asyncio.sleep(0)
    assert reads == [str(x.id)]
    conn = _conn(db, x)
    assert (conn.bio_override, conn.bio_auto_enabled, conn.voice_profile_override, conn.voice_profile_auto) == (
        None, True, None, True)


async def test_saving_the_default_times_or_going_back_to_them_is_a_change(db, fake_redis, solo):
    """The slots' source moves (``default`` ↔ ``user``) even when the times do not:
    the app's page shows "your own times" vs the defaults, so ``changed`` names it."""
    from app.mcp.tools_publish_settings import get_publish_settings, update_publish_settings

    _user, x, _li = solo
    weekly = (await get_publish_settings(connection_id=str(x.id)))["slots"]["weekly"]
    own = await update_publish_settings(connection_id=str(x.id), slots=weekly)
    assert own["slots"]["source"] == "user" and own["slots"]["weekly"] == weekly
    assert own["changed"] == ["slots"]
    back = await update_publish_settings(connection_id=str(x.id), slots=[])
    assert back["slots"]["source"] != "user" and back["changed"] == ["slots"]
    again = await update_publish_settings(connection_id=str(x.id), slots=[])
    assert again["changed"] == []


async def test_an_explicit_off_stays_off_whatever_the_profile(db, fake_redis, solo, monkeypatch):
    """``use_writing_profile: false`` saves the switch off as the page's switch does
    (``voice_matching_enabled`` false), even when the profile is handed back in the same
    call or not ready: a profile written later does not turn it back on."""
    from app.mcp.tools_instructions import get_instructions, update_instructions

    monkeypatch.setattr("app.services.plan_limits.has_feature", lambda user, feature: True)
    _user, x, _li = solo

    def row(body):
        return next(a for a in body["accounts"] if a["connection_id"] == str(x.id))

    on = await update_instructions(connection_id=str(x.id), writing_profile="Plain words.", use_writing_profile=True)
    assert row(on)["use_writing_profile"] is True
    off = await update_instructions(connection_id=str(x.id), writing_profile="", use_writing_profile=False)
    assert row(off)["use_writing_profile"] is False and "use_writing_profile" in off["changed"]
    assert _conn(db, x).voice_matching_enabled is False
    later = await update_instructions(connection_id=str(x.id), writing_profile="New words.")
    assert row(later)["use_writing_profile"] is False and "use_writing_profile" not in later["changed"]
    assert row(await get_instructions())["use_writing_profile"] is False

    # Stored on with no profile to follow (shown off): an off still saves it off.
    conn = _conn(db, x)
    conn.voice_matching_enabled = True
    conn.voice_profile_override, conn.voice_profile_auto = None, True
    db.commit()
    quiet = await update_instructions(connection_id=str(x.id), use_writing_profile=False)
    assert row(quiet)["use_writing_profile"] is False and quiet["changed"] == []
    assert _conn(db, x).voice_matching_enabled is False


async def test_a_refused_switch_saves_none_of_the_page_fields(db, fake_redis, solo):
    from app.mcp.tools_instructions import update_instructions

    _user, x, _li = solo
    other = make_user(db)
    theirs = make_x_connection(db, other, platform_user_id="2", platform_username="them")
    db.flush()
    with pytest.raises(ToolError) as raised:
        await update_instructions(connection_id=str(theirs.id), bio="Mine now?")
    assert _error(raised)["code"] == "not_found"
    assert _conn(db, theirs).bio_override is None

    # No posts and the profile handed back to auto: nothing to fit drafts to (or no plan for it).
    with pytest.raises(ToolError) as raised:
        await update_instructions(connection_id=str(x.id), bio="Changed?", posting_language="German",
                                  writing_profile="", use_writing_profile=True)
    assert _error(raised)["code"] in ("writing_profile_not_ready", "plan_required")
    conn = _conn(db, x)
    assert (conn.bio_override, conn.posting_language) == (None, None)

    with pytest.raises(ToolError) as raised:
        await update_instructions(bio="No account named")
    assert _error(raised)["code"] == "invalid_argument"


async def test_a_profile_written_in_the_same_call_counts_for_the_switch(db, fake_redis, solo, monkeypatch):
    from app.mcp.tools_instructions import update_instructions

    monkeypatch.setattr("app.services.plan_limits.has_feature", lambda user, feature: True)
    _user, x, _li = solo
    answer = await update_instructions(connection_id=str(x.id), writing_profile="Plain words.",
                                       use_writing_profile=True)
    row = next(a for a in answer["accounts"] if a["connection_id"] == str(x.id))
    assert row["use_writing_profile"] is True and row["writing_profile"]["source"] == "user"
    assert sorted(answer["changed"]) == ["use_writing_profile", "writing_profile"]


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
async def _call(app, method: str, path: str, key: str, json_body=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json_body)


async def test_rest_reads_and_changes_the_same_settings(fastapi_app, db, fake_redis):
    from app.mcp.scopes import SCOPE_PUBLISH

    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.flush()
    _, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    _, drafts_only = api_keys.create_key(db, user, name="drafts", scopes=[])
    path = f"/api/v1/accounts/{x.id}/publish-settings"

    read = await _call(fastapi_app, "GET", path, key)
    assert read.status_code == 200 and read.json()["finisher"]["supported"] is True
    changed = await _call(fastapi_app, "PATCH", path, key, {
        "slots": [{"weekday": 6, "time": "07:15"}], "finisher_text": "Thanks", "finisher_enabled": True,
    })
    assert changed.status_code == 200, changed.text
    assert changed.json()["slots"]["weekly"] == [{"weekday": 6, "time": "07:15"}]
    assert (await _call(fastapi_app, "GET", path, key)).json()["finisher"]["text"] == "Thanks"

    bad = await _call(fastapi_app, "PATCH", path, key, {"slots": [{"weekday": 9, "time": "07:15"}]})
    assert bad.status_code == 422 and bad.headers["content-type"].startswith("application/problem+json")
    unknown = await _call(fastapi_app, "PATCH", path, key, {"finishr_text": "typo"})
    assert unknown.status_code == 422
    scope = await _call(fastapi_app, "PATCH", path, drafts_only, {"slots_enabled": False})
    assert scope.status_code == 403 and scope.json()["code"] == "scope_required"
    assert _prefs(db, x).slots_enabled is True

    page = await _call(fastapi_app, "PATCH", "/api/v1/instructions", drafts_only, {
        "connection_id": str(x.id), "bio": "From the API", "posting_language": "French",
    })
    assert page.status_code == 200, page.text
    row = next(a for a in page.json()["accounts"] if a["connection_id"] == str(x.id))
    assert row["bio"] == {"text": "From the API", "source": "user"}
    assert row["posting_language"]["language"] == "French"
    long = await _call(fastapi_app, "PATCH", "/api/v1/instructions", drafts_only, {
        "connection_id": str(x.id), "writing_profile": "w" * 4001,
    })
    assert long.status_code == 422
    assert _conn(db, x).voice_profile_override is None
