"""``create_draft``'s ``media_urls`` and the user's own clock for a time with no offset
(a sheet's row in Make or Zapier is one step, at the hour the sheet says)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_credit_purchase, make_threads_connection
from tests.factories.credits import grant_channels
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import encoded, error, make_asset, rows, solo, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

WARSAW = ZoneInfo("Europe/Warsaw")
GOOD, SECOND, BAD = (f"https://cdn.example.com/{name}" for name in ("one.png", "two.jpg", "gone.png"))


@pytest.fixture(autouse=True)
def paid(db, request):
    """Credits and slots for what schedules."""
    if "solo" in request.fixturenames:
        user, _ = request.getfixturevalue("solo")
        make_credit_purchase(db, user, credits=100)
        grant_channels(db, user)
        db.commit()


@pytest.fixture()
def links(monkeypatch):
    """``fetch_media`` without egress: ``BAD`` is the host's 404."""
    from app.mcp.errors import McpFailure
    from app.mcp.media_bodies import Fetched

    asked: list[str] = []
    images = {GOOD: ("PNG", "image/png", "png"), SECOND: ("JPEG", "image/jpeg", "jpg")}

    def fake(url: str, **kwargs):
        asked.append(url)
        if url not in images:
            raise McpFailure("That link answered 404.", code="media_fetch_failed")
        fmt, mime, ext = images[url]
        return Fetched(data=encoded(fmt), mime=mime, ext=ext, width=8, height=8)

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fake)
    return asked


def _in_warsaw(user, db):
    user.calendar_preferences = {"tz": "Europe/Warsaw"}
    db.commit()


def _tomorrow(hour: int = 9) -> tuple[str, datetime]:
    """``"YYYY-MM-DD HH:00"`` as a sheet writes it, and the instant it is in Warsaw."""
    local = (datetime.now(WARSAW) + timedelta(days=2)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return local.strftime("%Y-%m-%d %H:%M"), local.astimezone(timezone.utc)


def _posts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id).all()


# --------------------------------------------------------------------------- #
# media_urls
# --------------------------------------------------------------------------- #
async def test_the_links_go_on_part_one_in_their_order(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    out = await create_draft(parts=[{"text": "one"}, {"text": "two"}], media_urls=[GOOD, SECOND])
    (post,) = _posts(db, user)
    assert out["draft"]["status"] == "draft" and links == [GOOD, SECOND]
    media = sorted(rows(db, post), key=lambda m: m.position)
    assert [m.mime_type for m in media] == ["image/png", "image/jpeg"]
    assert [len(part["media_ids"]) for part in out["draft"]["parts"]] == [2, 0]


async def test_a_sheets_row_is_one_call_text_picture_and_hour(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    _in_warsaw(user, db)
    text, instant = _tomorrow()
    key = str(uuid.uuid4())
    call = {"parts": [{"text": "row"}], "media_urls": [GOOD], "scheduled_at": text, "idempotency_key": key}
    out = await create_draft(**call)
    (post,) = _posts(db, user)
    assert post.status == "scheduled" and len(rows(db, post)) == 1
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == post.id).one().scheduled_at == instant
    assert out["draft"]["status"] == "scheduled"

    again = await create_draft(**call)  # a retry: the same post, no second picture
    assert again["draft"]["id"] == out["draft"]["id"]
    assert len(_posts(db, user)) == 1 and len(rows(db, post)) == 1


async def test_a_link_that_fails_leaves_no_post_and_the_retry_works(db, fake_redis, solo, store, links, monkeypatch):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    text, _at = _tomorrow()
    key = str(uuid.uuid4())
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "row"}], media_urls=[GOOD, BAD], scheduled_at=text, idempotency_key=key)
    body = error(raised)
    assert body["code"] == "media_fetch_failed"
    assert body["message"] == "media_urls[1]: That link answered 404. Nothing was saved."
    assert _posts(db, user) == [] and db.query(ScheduledPost).count() == 0

    out = await create_draft(parts=[{"text": "row"}], media_urls=[GOOD], scheduled_at=text, idempotency_key=key)
    (post,) = _posts(db, user)
    assert out["draft"]["status"] == "scheduled" and len(rows(db, post)) == 1


async def test_a_private_link_and_a_storage_fault_leave_no_post(db, fake_redis, solo, store, links, monkeypatch):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "row"}], media_urls=["file:///etc/passwd"])
    assert error(raised)["message"].startswith("media_urls[0]: ") and links == []
    assert _posts(db, user) == []

    def down(*args, **kwargs):
        raise RuntimeError("storage is down")

    monkeypatch.setattr("app.mcp.media_ops.attach_one", down)
    with pytest.raises(ToolError):
        await create_draft(parts=[{"text": "row"}], media_urls=[GOOD])
    assert _posts(db, user) == []


async def test_media_urls_is_for_one_post(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    with pytest.raises(ToolError) as raised:
        await create_draft(posts=[{"parts": [{"text": "a"}]}, {"parts": [{"text": "b"}]}], media_urls=[GOOD])
    assert error(raised)["code"] == "invalid_argument" and links == []
    assert _posts(db, solo[0]) == []

    # One post sent as posts takes the call's links (call 5862, 12-14: refused, then resent with parts).
    out = await create_draft(posts=[{"parts": [{"text": "a"}]}], media_urls=[GOOD])
    (post,) = _posts(db, solo[0])
    assert out["saved"] == 1 and out["drafts"][0]["media_count"] == 1 and len(rows(db, post)) == 1


# --------------------------------------------------------------------------- #
# asset_ids: a video just made is in the post from the first card
# --------------------------------------------------------------------------- #
async def test_a_library_video_is_on_the_post_in_the_call_that_makes_it(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    video = make_asset(db, user, store, name="clip.mp4", media_type="video", alt="A woman waves")
    db.commit()
    key = str(uuid.uuid4())
    call = {"parts": [{"text": "one"}, {"text": "two"}], "asset_ids": [str(video.id)], "idempotency_key": key}
    out = await create_draft(**call)
    (post,) = _posts(db, user)
    (row,) = rows(db, post)
    assert (row.asset_id, row.segment_id, row.alt_text) == (video.id, None, "A woman waves")
    assert out["draft"]["media_count"] == 1 and [len(p["media_ids"]) for p in out["draft"]["parts"]] == [1, 0]

    again = await create_draft(**call)  # a retry: the same post, no second video
    assert again["replayed"] is True and len(_posts(db, user)) == 1 and len(rows(db, post)) == 1


async def test_the_cards_button_puts_a_file_on_a_draft_with_no_text_yet(db, fake_redis, solo, store, links):
    """The generation card's "Use in a post" sends the file alone (``WIDGET_ACT_ARGS``); it was refused (live 12-12)."""
    from app.mcp import ratelimit
    from app.mcp.registry import RateClass
    from app.mcp.tools_drafts import create_draft, update_draft
    from app.mcp.widgets import WIDGET_ACT_ARGS

    user, _ = solo
    video = make_asset(db, user, store, name="clip.mp4", media_type="video")
    db.commit()
    assert WIDGET_ACT_ARGS["create_draft"] == ("asset_ids", "connection_id")
    out = await create_draft(asset_ids=[str(video.id)])
    (post,) = _posts(db, user)
    # A copy of a stored file is no media action of the day's 60 (live 12-12: the 61st refused the button).
    assert ratelimit.peek(user.id, RateClass.MEDIA)["day"] == 0
    assert out["draft"]["status"] == "draft" and [row.asset_id for row in rows(db, post)] == [video.id]
    assert post.content == ""
    await update_draft(post_id=str(post.id), parts=[{"text": "now with words"}])
    db.refresh(post)
    assert post.content == "now with words" and [row.asset_id for row in rows(db, post)] == [video.id]
    with pytest.raises(ToolError) as raised:
        await create_draft()
    assert error(raised)["message"].startswith("Send parts")


async def test_library_files_come_before_links_and_go_out_with_the_schedule(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    image = make_asset(db, user, store)
    db.commit()
    text, _instant = _tomorrow()
    out = await create_draft(parts=[{"text": "row"}], asset_ids=[str(image.id)], media_urls=[SECOND], scheduled_at=text)
    (post,) = _posts(db, user)
    media = sorted(rows(db, post), key=lambda m: m.position)
    assert out["draft"]["status"] == "scheduled" and [m.mime_type for m in media] == ["image/png", "image/jpeg"]
    assert media[0].asset_id == image.id


async def test_each_post_of_a_batch_has_its_own_files_and_one_that_fails_saves_none(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    first, second = make_asset(db, user, store), make_asset(db, user, store, name="b.png")
    gone = make_asset(db, user, store, name="gone.png", deleted=True)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await create_draft(posts=[
            {"parts": [{"text": "a"}], "asset_ids": [str(first.id)]},
            {"parts": [{"text": "b"}], "asset_ids": [str(gone.id)]},
        ])
    body = error(raised)
    assert body["message"].startswith("posts[1].asset_ids[0]: ") and body["message"].endswith("Nothing was saved.")
    assert _posts(db, user) == []

    await create_draft(posts=[
        {"parts": [{"text": "a"}], "asset_ids": [str(first.id)]},
        {"parts": [{"text": "b"}], "asset_ids": [str(second.id)]},
        {"parts": [{"text": "c"}]},
    ])
    held = {post.content: [m.asset_id for m in rows(db, post)] for post in _posts(db, user)}
    assert held == {"a": [first.id], "b": [second.id], "c": []}

    with pytest.raises(ToolError) as raised:
        await create_draft(posts=[{"parts": [{"text": "d"}]}], asset_ids=[str(first.id)])
    assert "inside it" in error(raised)["message"]


async def test_a_mix_the_network_refuses_sends_nobody_to_the_deleted_draft(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft

    user, _ = solo
    image, video = make_asset(db, user, store), make_asset(db, user, store, name="c.mp4", media_type="video")
    db.commit()
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "row"}], asset_ids=[str(image.id), str(video.id)])
    body = error(raised)
    assert body["message"].startswith("asset_ids[1]: ") and body["hint"].startswith("Send the call again")
    assert "post_id" not in body and "hint_id" not in body and _posts(db, user) == []


async def test_another_users_file_is_not_found_and_no_post_is_left(db, fake_redis, solo, store, links):
    from app.mcp.tools_drafts import create_draft
    from tests.factories import make_user

    user, _ = solo
    theirs = make_asset(db, make_user(db), store)
    db.commit()
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "row"}], asset_ids=[str(theirs.id)])
    assert error(raised)["message"].startswith("asset_ids[0]: ") and _posts(db, user) == []


async def test_the_api_takes_media_urls_and_the_users_clock(db, fake_redis, solo, store, links):
    from app.main import app
    from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH
    from app.services import api_keys

    user, _ = solo
    _in_warsaw(user, db)
    _row, secret = api_keys.create_key(db, user, name="ci", scopes=[SCOPE_DRAFTS, SCOPE_PUBLISH])
    db.commit()
    text, instant = _tomorrow()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t",
                                 headers={"Authorization": f"Bearer {secret}"}) as client:
        made = await client.post("/api/v1/posts", json={
            "parts": [{"text": "row"}], "mode": "schedule", "scheduled_at": text, "media_urls": [GOOD]})
        assert made.status_code == 201, made.text
        bad = await client.post("/api/v1/posts", json={
            "parts": [{"text": "bad"}], "mode": "schedule", "scheduled_at": text, "media_urls": [BAD]})
        assert bad.status_code >= 400 and "media_urls[0]" in bad.json()["message"], bad.text
        image = make_asset(db, user, store)
        db.commit()
        library = await client.post("/api/v1/drafts", json={"parts": [{"text": "lib"}], "asset_ids": [str(image.id)]})
        assert library.status_code < 300 and library.json()["draft"]["media_count"] == 1, library.text
        assert (await client.delete(f"/api/v1/drafts/{library.json()['post_id']}")).status_code < 300
        wordless = await client.post("/api/v1/drafts", json={"parts": [{"text": ""}], "asset_ids": [str(image.id)]})
        assert wordless.status_code == 201, wordless.text
        assert (await client.delete(f"/api/v1/drafts/{wordless.json()['post_id']}")).status_code < 300
        draft = await client.post("/api/v1/drafts", json={"parts": [{"text": "d"}], "media_urls": [SECOND]})
        assert draft.status_code == 201, draft.text
        moved, later = _tomorrow(15)
        sid = made.json()["schedule"]["scheduled_post_id"]
        again = await client.post(f"/api/v1/deliveries/{sid}/reschedule", json={"scheduled_at": moved})
        assert again.status_code == 200, again.text
    posts = {post.status: post for post in _posts(db, user)}
    assert set(posts) == {"scheduled", "draft"} and len(_posts(db, user)) == 2
    assert all(len(rows(db, post)) == 1 for post in posts.values())
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == posts["scheduled"].id).one().scheduled_at == later
    assert later > instant


# --------------------------------------------------------------------------- #
# The user's clock
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("zone,value,utc", [
    (WARSAW, "2027-01-20 09:00", "2027-01-20T08:00:00+00:00"),
    (WARSAW, "2027-07-20T09:00", "2027-07-20T07:00:00+00:00"),  # summer time
    (WARSAW, "2027-01-20T09:00:00Z", "2027-01-20T09:00:00+00:00"),
    (WARSAW, "2027-01-20T09:00:00-05:00", "2027-01-20T14:00:00+00:00"),
    (WARSAW, "2027-01-20", "2027-01-19T23:00:00+00:00"),
    (None, "2027-01-20 09:00", "2027-01-20T09:00:00+00:00"),
])
def test_a_time_with_no_offset_is_on_the_given_clock(zone, value, utc):
    from app.mcp.common import parse_datetime

    assert parse_datetime(value, "scheduled_at", zone).isoformat() == utc


def test_a_bare_last_day_ends_on_the_given_clock():
    from app.mcp.common import parse_day_end

    assert parse_day_end("2027-01-20", "until", WARSAW).isoformat() == "2027-01-20T22:59:59.999999+00:00"
    assert parse_day_end("9999-12-31", "until").isoformat() == "9999-12-31T23:59:59.999999+00:00"


async def test_schedule_and_the_calendars_day_are_on_the_users_clock(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, list_drafts
    from app.mcp.tools_publish import list_scheduled, schedule_draft

    user, _ = solo
    _in_warsaw(user, db)
    saved = await create_draft(parts=[{"text": "late"}], event_date="2027-01-20 23:30")
    assert (await list_drafts(date_from="2027-01-20", date_to="2027-01-20"))["items"]
    assert not (await list_drafts(date_from="2027-01-21"))["items"]

    text, instant = _tomorrow(23)
    await schedule_draft(post_id=saved["draft"]["id"], scheduled_at=text)
    assert db.query(ScheduledPost).one().scheduled_at == instant
    day = text[:10]
    assert len((await list_scheduled(since=day, until=day))["items"]) == 1
    before = (datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat()
    assert (await list_scheduled(until=before))["items"] == []


# --------------------------------------------------------------------------- #
# thread_note
# --------------------------------------------------------------------------- #
async def test_a_thread_for_a_one_post_network_is_named(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft

    user, x = solo
    linkedin = make_threads_connection(db, user, platform="linkedin", platform_user_id="li", platform_username="Kiln")
    both, thread = [str(x.id), str(linkedin.id)], [{"text": "one"}, {"text": "two, with the link"}]
    note = (await create_draft(parts=thread, connection_ids=both))["draft"]["thread_note"]
    assert note.startswith("LinkedIn takes one post, no thread: only part 1 goes out there.")
    own = [{"connection_id": str(linkedin.id), "parts": [{"text": "one and the link"}]}]
    assert "thread_note" not in (await create_draft(parts=thread, connection_ids=both, versions=own))["draft"]
    assert "thread_note" not in (await create_draft(parts=thread, connection_ids=[str(x.id)]))["draft"]
    assert "thread_note" not in (await create_draft(parts=thread[:1], connection_ids=both))["draft"]
