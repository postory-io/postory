"""The delivery-history read answers for successful posts after archive deletion."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from tests.factories import make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._publish_support import _error, solo  # noqa: F401

pytestmark = pytest.mark.db


async def test_history_merges_actual_send_times_and_keeps_deleted_direct_copy(
    db, fake_redis, solo
):
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    morning = datetime(2026, 10, 24, 8, tzinfo=timezone.utc)
    direct = make_publish_task(
        db, user, connection=connection, status="success", completed_at=morning,
        resolved_parts=[{"text": "Sent then deleted on Threads"}],
        published_part_count=1, platform_post_url="https://x.com/me/status/1",
        created_via="mcp", idempotency_key=None,
    )
    scheduled = make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        status="published", scheduled_at=morning - timedelta(days=1),
        published_at=morning + timedelta(hours=1),
        resolved_parts=[{"text": "Scheduled copy"}], published_part_count=1,
    )
    make_publish_task(
        db, user, connection=connection, status="failed", completed_at=morning,
        resolved_parts=[{"text": "Never sent"}], published_part_count=0,
    )
    make_publish_task(
        db, user, connection=connection, status="success",
        completed_at=morning - timedelta(days=1),
        resolved_parts=[{"text": "Yesterday"}], published_part_count=1,
    )
    db.commit()

    body = await list_published(
        since="2026-10-24T00:00:00+02:00", until="2026-10-25T00:00:00+02:00"
    )
    assert body["period"] == {
        "since": "2026-10-23T22:00:00+00:00",
        "until": "2026-10-24T22:00:00+00:00",
    }
    assert [(i["id"], i["source"]) for i in body["items"]] == [
        (str(scheduled.id), "scheduled"), (str(direct.id), "publish_now"),
    ]
    assert body["items"][0]["scheduled_at"] == "2026-10-23T08:00:00+00:00"
    assert body["items"][1]["text"] == "Sent then deleted on Threads"
    assert "current availability" in body["coverage"]
    assert "url" not in body["items"][1]
    for item in body["items"]:
        assert not ({"mcp_grant_id", "idempotency_key", "celery_task_id",
                     "batch_id", "confirmed_settings", "last_error"} & item.keys())


async def test_history_pages_both_sources_and_binds_account_and_range(
    db, fake_redis, solo
):
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    at = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    direct = make_publish_task(
        db, user, connection=connection, status="success", completed_at=at,
        resolved_parts=[{"text": "Direct"}], published_part_count=1,
    )
    scheduled = make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        status="published", scheduled_at=at, published_at=at,
        resolved_parts=[{"text": "Schedule"}], published_part_count=1,
    )
    foreign = make_user(db)
    foreign_connection = make_x_connection(db, foreign)
    other_own_connection = make_x_connection(
        db, user, platform_user_id="another-account", platform_username="other"
    )
    make_publish_task(
        db, foreign, connection=foreign_connection, status="success", completed_at=at,
        resolved_parts=[{"text": "Foreign"}], published_part_count=1,
    )
    db.commit()
    args = {
        "since": "2026-10-24T00:00Z", "until": "2026-10-25T00:00Z",
        "connection_id": str(connection.id), "limit": 1,
    }
    first = await list_published(**args)
    second = await list_published(**args, cursor=first["next_cursor"])
    assert first["has_more"] and not second["has_more"]
    assert {first["items"][0]["id"], second["items"][0]["id"]} == {
        str(direct.id), str(scheduled.id),
    }
    assert "coverage" in first and "coverage" not in second
    for changed, expected_code in (
        ({"until": "2026-10-26T00:00Z"}, "bad_cursor"),
        ({"connection_id": str(other_own_connection.id)}, "bad_cursor"),
        ({"connection_id": str(foreign_connection.id)}, "not_found"),
    ):
        with pytest.raises(ToolError) as raised:
            await list_published(**{**args, **changed}, cursor=first["next_cursor"])
        assert _error(raised)["code"] == expected_code


async def test_with_no_account_named_and_no_default_every_account_is_read(db, fake_redis, solo):
    """"What did I publish this week" over two accounts is one answer, each send naming its account."""
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    second = make_x_connection(db, user, platform_user_id="second", platform_username="second")
    at = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    for n, conn in enumerate((connection, second, connection)):
        make_publish_task(
            db, user, connection=conn, status="success", completed_at=at + timedelta(hours=n),
            resolved_parts=[{"text": f"Send {n}"}], published_part_count=1,
        )
    db.commit()
    window = {"since": "2026-10-24T00:00Z", "until": "2026-10-25T00:00Z"}

    first = await list_published(**window, limit=2)
    assert [(i["text"], i["account"]["id"]) for i in first["items"]] == [
        ("Send 2", str(connection.id)), ("Send 1", str(second.id))]
    assert {a["id"] for a in first["accounts"]} == {str(connection.id), str(second.id)} and "account" not in first
    rest = await list_published(**window, limit=2, cursor=first["next_cursor"])
    assert [i["text"] for i in rest["items"]] == ["Send 0"]
    with pytest.raises(ToolError):
        await list_published(**window, connection_id=str(second.id), cursor=first["next_cursor"])

    named = await list_published(**window, connection_id=str(second.id))
    assert [i["text"] for i in named["items"]] == ["Send 1"] and named["account"]["id"] == str(second.id)


async def test_partial_delivery_is_marked_as_attempt_time(db, fake_redis, solo):
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    at = datetime(2026, 10, 24, 9, tzinfo=timezone.utc)
    make_publish_task(
        db, user, connection=connection, status="failed", completed_at=at,
        resolved_parts=[{"text": "first"}, {"text": "second"}],
        published_part_count=1,
    )
    db.commit()
    item = (await list_published(
        since="2026-10-24", until="2026-10-25", timezone="Europe/Warsaw",
    ))["items"][0]
    assert item["status"] == "partial"
    assert item["published_part_count"] == 1 and item["part_count"] == 2
    assert item["time_basis"] == "last_attempt_end"


async def test_reminder_is_not_a_send_and_cancelled_partial_still_is(
    db, fake_redis, solo
):
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    at = datetime(2026, 10, 24, 13, tzinfo=timezone.utc)
    make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        mode="reminder", status="published", scheduled_at=at,
        published_at=at, resolved_parts=[],
    )
    cancelled = make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        mode="auto", status="cancelled", scheduled_at=at,
        published_part_count=1,
        resolved_parts=[{"text": "First part"}, {"text": "Second part"}],
    )
    cancelled.updated_at = at
    db.commit()
    body = await list_published(since="2026-10-24T00:00Z", until="2026-10-25T00:00Z")
    assert [row["id"] for row in body["items"]] == [str(cancelled.id)]
    assert body["items"][0]["status"] == "partial"
    assert body["items"][0]["time_basis"] == "record_updated"


async def test_reply_kind_and_local_dst_day(db, fake_redis, solo):
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    reply = make_post(db, user, reply_to_platform_post_id="parent")
    at = datetime(2026, 10, 25, 22, 30, tzinfo=timezone.utc)
    make_publish_task(
        db, user, connection=connection, post=reply, status="success",
        completed_at=at, resolved_parts=[{"text": "My reply"}],
        published_part_count=1,
    )
    db.commit()
    local_day = await list_published(
        since="2026-10-25", until="2026-10-26", timezone="Europe/Warsaw"
    )
    assert local_day["period"] == {
        "since": "2026-10-24T22:00:00+00:00",
        "until": "2026-10-25T23:00:00+00:00",
    }
    assert local_day["items"][0]["kind"] == "reply"
    with pytest.raises(ToolError) as raised:
        await list_published(since="2026-10-25T00:00:00", until="2026-10-26")
    assert _error(raised)["code"] == "invalid_argument"


@pytest.mark.parametrize("tz,since_utc,until_utc", [
    # The days the clocks go back: 25 h long.
    ("Europe/Warsaw", datetime(2026, 10, 24, 22), datetime(2026, 10, 25, 23)),
    ("America/New_York", datetime(2026, 10, 25, 4), datetime(2026, 10, 26, 4)),
    (None, datetime(2026, 10, 25), datetime(2026, 10, 26)),
])
async def test_bare_dates_are_the_users_saved_days(db, fake_redis, solo, tz, since_utc, until_utc):
    """No `timezone` → the saved clock; `since` in, `until`
    out; the cursor pages on with the same arguments; a passed `timezone` wins."""
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    user.calendar_preferences = {"tz": tz} if tz else {}
    since_utc, until_utc = (at.replace(tzinfo=timezone.utc) for at in (since_utc, until_utc))
    second = timedelta(seconds=1)
    sent = {
        name: make_publish_task(
            db, user, connection=connection, status="success", completed_at=at, created_via="mcp",
            resolved_parts=[{"text": name}], published_part_count=1, idempotency_key=None,
        )
        for name, at in (("before", since_utc - second), ("first", since_utc),
                         ("last", until_utc - second), ("after", until_utc))
    }
    db.commit()
    args = {"since": "2026-10-25", "until": "2026-10-26", "limit": 1}
    page = await list_published(**args)
    rest = await list_published(**args, cursor=page["next_cursor"])
    assert page["period"] == {"since": since_utc.isoformat(), "until": until_utc.isoformat()}
    assert [page["items"][0]["id"], rest["items"][0]["id"]] == [str(sent["last"].id), str(sent["first"].id)]
    assert not rest["has_more"]

    tokyo = await list_published(**args, timezone="Asia/Tokyo")
    assert tokyo["period"]["since"] == "2026-10-24T15:00:00+00:00"
    mixed = await list_published(since="2026-10-25", until="2026-10-25T21:00:00+00:00")
    assert mixed["period"] == {"since": since_utc.isoformat(), "until": "2026-10-25T21:00:00+00:00"}
    for bad in ({"since": "2026-10-25T00:00"}, {"until": "2026-10-26T00:00"}, {"until": "2026-10-25"},
                {"since": "20261025"}, {"since": "2026-13-01"}):
        with pytest.raises(ToolError) as raised:
            await list_published(**{**args, **bad})
        assert _error(raised)["code"] == "invalid_argument", bad


async def test_a_bare_date_no_instant_can_hold_is_refused(db, fake_redis, solo):
    from app.mcp.tools_published import list_published

    user, _connection, _grant = solo
    user.calendar_preferences = {"tz": "Europe/Warsaw"}
    db.commit()
    with pytest.raises(ToolError) as raised:
        await list_published(since="0001-01-01", until="2026-10-26")
    assert _error(raised)["code"] == "invalid_argument"


async def test_history_marks_a_delivery_deleted_through_postory_and_drops_its_link(
    db, fake_redis, solo
):
    """A delivery whose root part Postory deleted from the
    platform keeps its row and `status`, loses its dead permalink and says why;
    a live delivery in the same page is unchanged, and so is one whose delete
    reached only a later part or failed."""
    from app.mcp.tools_published import list_published
    from app.models.platform_deletion import PlatformDeletion

    user, connection, _grant = solo
    at = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    gone_direct = make_publish_task(
        db, user, connection=connection, status="success", completed_at=at,
        resolved_parts=[{"text": "Deleted direct"}], published_part_count=1,
        platform_post_url="https://x.com/me/status/11",
    )
    gone_scheduled = make_scheduled_post(
        db, user, post=make_post(db, user), connection=connection,
        status="published", scheduled_at=at, published_at=at + timedelta(minutes=1),
        resolved_parts=[{"text": "Deleted scheduled"}], published_part_count=1,
        platform_post_url="https://x.com/me/status/12",
    )
    live = make_publish_task(
        db, user, connection=connection, status="success", completed_at=at + timedelta(minutes=2),
        resolved_parts=[{"text": "Live"}], published_part_count=1,
        platform_post_url="https://x.com/me/status/13",
    )
    half = make_publish_task(
        db, user, connection=connection, status="success", completed_at=at + timedelta(minutes=3),
        resolved_parts=[{"text": "A"}, {"text": "B"}], published_part_count=2,
        platform_post_url="https://x.com/me/status/14",
    )
    for kind, row, part, status in (
        ("direct", gone_direct, 0, "deleted"),
        ("scheduled", gone_scheduled, 0, "already_gone"),
        ("direct", live, 0, "failed"),
        ("direct", half, 1, "deleted"),
    ):
        db.add(PlatformDeletion(
            user_id=user.id, social_connection_id=connection.id, platform="x",
            post_id=row.post_id, delivery_kind=kind, delivery_id=row.id,
            platform_post_id=str(part), part_index=part, status=status,
        ))
    db.commit()

    body = await list_published(since="2026-10-24T00:00Z", until="2026-10-25T00:00Z")
    items = {item["id"]: item for item in body["items"]}
    for row in (gone_direct, gone_scheduled):
        item = items[str(row.id)]
        assert item["deleted_from_platform"] is True
        assert "permalink" not in item
        assert item["status"] == "published"
    for row, link in ((live, "https://x.com/me/status/13"), (half, "https://x.com/me/status/14")):
        item = items[str(row.id)]
        assert item["permalink"] == link
        assert "deleted_from_platform" not in item
    assert "deleted_from_platform" in body["coverage"]


async def test_list_scheduled_marks_a_published_delivery_deleted_through_postory(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import list_scheduled
    from app.models.platform_deletion import PlatformDeletion

    user, connection, _grant = solo
    at = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    gone, live = (
        make_scheduled_post(
            db, user, post=make_post(db, user), connection=connection,
            status="published", scheduled_at=at + timedelta(minutes=n), published_at=at,
            resolved_parts=[{"text": f"Post {n}"}], published_part_count=1,
            platform_post_url=f"https://x.com/me/status/2{n}",
        )
        for n in (0, 1)
    )
    db.add(PlatformDeletion(
        user_id=user.id, social_connection_id=connection.id, platform="x",
        post_id=gone.post_id, delivery_kind="scheduled", delivery_id=gone.id,
        platform_post_id="20", part_index=0, status="deleted",
    ))
    db.commit()

    body = await list_scheduled(status="published")
    items = {item["id"]: item for item in body["items"]}
    assert items[str(gone.id)]["deleted_from_platform"] is True
    assert "permalink" not in items[str(gone.id)]
    assert items[str(live.id)]["permalink"] == "https://x.com/me/status/21"
    assert "deleted_from_platform" not in items[str(live.id)]


async def test_without_dates_the_last_30_days_are_read_and_the_cursor_keeps_that_range(db, fake_redis, solo):
    """A real API script asked with neither bound. A later page sends only the cursor."""
    from app.mcp.tools_published import list_published

    user, connection, _grant = solo
    now = datetime.now(timezone.utc)
    for days in (1, 2, 45):
        make_publish_task(
            db, user, connection=connection, status="success", completed_at=now - timedelta(days=days),
            resolved_parts=[{"text": f"{days}"}], published_part_count=1,
        )
    db.commit()

    first = await list_published(limit=1)
    second = await list_published(limit=1, cursor=first["next_cursor"])

    assert second["period"] == first["period"]
    assert not second["has_more"]
    assert len({first["items"][0]["id"], second["items"][0]["id"]}) == 2
