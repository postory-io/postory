"""``restore_draft``, ``duplicate_draft``, ``get_instructions`` and ``update_instructions``:
what only the Postory Agent's chat did, now MCP
and ``/api/v1`` through the same operations.

* a restore is the app's Restore (``posts.return_to_draft``): the post is a draft again,
  the rows its archive cancelled are gone (it shows once on the calendar), nothing is
  queued again; one that went out, a scheduled one and another user's are refused and
  stay as they were;
* a copy is the app's Duplicate: parts, labels; a retry under its key makes no second
  copy, a key that made another post is ``idempotency_conflict``; every stored file is
  copied or nothing is saved (storage failing: ``storage_unavailable``, no library room:
  ``media_library_full``), and a source file no longer stored is counted, not copied —
  by the call that copied: a replay states no count (never rebuilt from the copy now);
* an archive's answer offers ``restore_draft`` only for a post restore takes (single),
  and in words true of every post (bulk);
* an instructions write changes only what is sent, never moves a switch a text does not
  name, and a refused call (no ``connection_id``, a foreign one, a profile not ready)
  changes nothing.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_post_media, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def solo(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me", created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, connection


def _post(db, post_id) -> Post:
    db.expire_all()
    return db.query(Post).filter(Post.id == uuid.UUID(str(post_id))).one()


def _rows(db, post_id) -> list[ScheduledPost]:
    db.expire_all()
    return db.query(ScheduledPost).filter(ScheduledPost.post_id == uuid.UUID(str(post_id))).all()


# --------------------------------------------------------------------------- #
# restore_draft
# --------------------------------------------------------------------------- #
async def test_restore_brings_an_archived_post_back_once_on_the_calendar(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft
    from app.mcp.tools_restore import restore_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    when = datetime.now(timezone.utc) + timedelta(days=3)
    make_scheduled_post(db, user, _post(db, created["id"]), connection, status="cancelled", scheduled_at=when)
    db.flush()
    await archive_draft(post_id=created["id"])

    answer = await restore_draft(post_id=created["id"])
    assert answer["message"] == "Post was restored to drafts"
    assert answer["draft"]["status"] == "draft"
    post = _post(db, created["id"])
    assert post.status == "draft"
    # The cancelled row is gone (a draft keeps none) and nothing is queued again.
    assert _rows(db, created["id"]) == []
    assert abs(post.event_date.replace(tzinfo=post.event_date.tzinfo or timezone.utc) - when) < timedelta(seconds=1)

    # Idempotent: already a draft.
    again = await restore_draft(post_id=created["id"])
    assert again["message"] == "Post is already a draft"


async def test_restore_refuses_a_post_that_went_out_and_changes_nothing(db, fake_redis, solo):
    from app.mcp.tools_restore import restore_draft

    user, connection = solo
    post = make_post(db, user, status="archived", social_connection_id=connection.id)
    make_scheduled_post(db, user, post, connection, status="published", platform_post_id="99")
    db.flush()

    with pytest.raises(ToolError) as raised:
        await restore_draft(post_id=str(post.id))
    body = _error(raised)
    assert (body["code"], body["hint_id"]) == ("conflict", "duplicate_to_repost")
    assert "duplicate_draft" in body["hint"]
    assert _post(db, post.id).status == "archived"
    assert [r.status for r in _rows(db, post.id)] == ["published"]


async def test_restore_refuses_a_scheduled_post_and_another_users(db, fake_redis, solo):
    from app.mcp.tools_restore import restore_draft

    user, connection = solo
    scheduled = make_post(db, user, status="scheduled", social_connection_id=connection.id)
    other = make_user(db)
    theirs_on = make_x_connection(db, other, platform_user_id="2")
    theirs = make_post(db, other, status="archived", social_connection_id=theirs_on.id)
    db.flush()

    with pytest.raises(ToolError) as raised:
        await restore_draft(post_id=str(scheduled.id))
    assert _error(raised)["code"] == "conflict"
    with pytest.raises(ToolError) as raised:
        await restore_draft(post_id=str(theirs.id))
    assert _error(raised)["code"] == "not_found"
    assert _post(db, scheduled.id).status == "scheduled"
    assert _post(db, theirs.id).status == "archived"


# --------------------------------------------------------------------------- #
# duplicate_draft
# --------------------------------------------------------------------------- #
async def test_duplicate_copies_a_published_post_once_per_key(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_restore import duplicate_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}, {"text": "two"}], labels=["launch"]))["draft"]
    source = _post(db, created["id"])
    source.status = "published"
    db.commit()
    key = str(uuid.uuid4())

    first = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    copy = _post(db, first["draft"]["id"])
    assert copy.id != source.id and copy.status == "draft" and copy.source_post_id == source.id
    assert [p["n"] for p in first["draft"]["parts"]] == [1, 2]
    assert first["draft"]["labels"] == ["launch"]
    assert _rows(db, copy.id) == []

    again = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert again["draft"]["id"] == first["draft"]["id"] and again["replayed"] is True
    assert db.query(Post).filter(Post.source_post_id == source.id).count() == 1

    other = (await create_draft(parts=[{"text": "other"}]))["draft"]
    with pytest.raises(ToolError) as raised:
        await duplicate_draft(post_id=other["id"], idempotency_key=key)
    assert _error(raised)["code"] == "idempotency_conflict"


async def test_duplicate_refuses_another_users_post(db, fake_redis, solo):
    from app.mcp.tools_restore import duplicate_draft

    other = make_user(db)
    theirs = make_post(db, other, social_connection_id=make_x_connection(db, other, platform_user_id="2").id)
    db.flush()
    with pytest.raises(ToolError) as raised:
        await duplicate_draft(post_id=str(theirs.id))
    assert _error(raised)["code"] == "not_found"
    assert db.query(Post).filter(Post.source_post_id == theirs.id).count() == 0


def _with_files(db, r2, post_id, *statuses):
    """Uploaded (stored) or other-status files on part 1 of ``post_id``."""
    from app.config import settings

    post = _post(db, post_id)
    rows = [make_post_media(db, post, status=st, position=i) for i, st in enumerate(statuses)]
    for m in rows:
        if m.status == "uploaded":
            r2.put_object(Bucket=settings.r2_bucket_name, Key=m.r2_key, Body=m.r2_key.encode())
    db.commit()
    return rows


def _library_keys(r2) -> list[str]:
    from app.config import settings

    listed = r2.list_objects_v2(Bucket=settings.r2_bucket_name).get("Contents", [])
    return [o["Key"] for o in listed if "/library/" in o["Key"]]


async def test_duplicate_saves_nothing_when_storage_fails_a_copy(db, fake_redis, solo, r2, monkeypatch):
    """qa FIX 1: storage failing the second of two files: no copy, no key to replay, the
    first file's copied object removed; the same key after storage recovers copies all."""
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_restore import duplicate_draft
    from app.services import r2_storage

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    _with_files(db, r2, created["id"], "uploaded", "uploaded")
    real, calls = r2_storage.copy_object, {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("R2 copy blip")
        return real(src, dst)

    monkeypatch.setattr(r2_storage, "copy_object", flaky)
    key = str(uuid.uuid4())
    with pytest.raises(ToolError) as raised:
        await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert _error(raised)["code"] == "storage_unavailable"
    assert db.query(Post).filter(Post.source_post_id == uuid.UUID(created["id"])).count() == 0
    assert _library_keys(r2) == []

    monkeypatch.setattr(r2_storage, "copy_object", real)
    answer = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert answer.get("replayed") is not True and "media_not_copied" not in answer
    assert len(_post(db, answer["draft"]["id"]).media) == 2


async def test_duplicate_saves_nothing_when_the_library_is_full(db, fake_redis, solo, r2, monkeypatch):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_restore import duplicate_draft
    from app.services import plan_limits
    from app.services.plan_limits import LimitExceeded

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    _with_files(db, r2, created["id"], "uploaded")

    def full(*_a, **_k):
        raise LimitExceeded("media_library_full", "library_files", 100, 100, "free")

    monkeypatch.setattr(plan_limits, "check_library_room", full)
    key = str(uuid.uuid4())
    with pytest.raises(ToolError) as raised:
        await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert _error(raised)["code"] == "media_library_full"
    assert db.query(Post).filter(Post.source_post_id == uuid.UUID(created["id"])).count() == 0
    assert _library_keys(r2) == []


async def test_duplicate_counts_a_file_no_longer_stored(db, fake_redis, solo, r2):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_restore import duplicate_draft

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    _with_files(db, r2, created["id"], "uploaded", "expired")
    key = str(uuid.uuid4())

    answer = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert answer["media_not_copied"] == 1
    assert answer["message"] == "1 of the source post's files was not copied: no longer stored."
    assert len(_post(db, answer["draft"]["id"]).media) == 1
    again = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert again["replayed"] is True
    assert "media_not_copied" not in again and "not copied" not in again.get("message", "")


async def test_a_replay_states_no_count_after_a_file_left_the_copy(db, fake_redis, solo, r2):
    """qa FIX (round 2): both files copied, one removed from the copy since: the same key
    answers the copy, never "1 file was not copied" (the copy's present files are no record
    of the first call)."""
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_restore import duplicate_draft
    from app.models.post_media import PostMedia

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    _with_files(db, r2, created["id"], "uploaded", "uploaded")
    key = str(uuid.uuid4())

    first = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert "media_not_copied" not in first
    copy = _post(db, first["draft"]["id"])
    assert len(copy.media) == 2
    db.query(PostMedia).filter(PostMedia.id == copy.media[0].id).delete()
    db.commit()

    again = await duplicate_draft(post_id=created["id"], idempotency_key=key)
    assert again["replayed"] is True and again["draft"]["id"] == first["draft"]["id"]
    assert "media_not_copied" not in again and "not copied" not in again.get("message", "")


def _answer(result):
    return result if isinstance(result, dict) else json.loads(result)


async def test_archive_answers_offer_restore_only_by_restores_rule(db, fake_redis, solo):
    """qa FIX (round 2): a draft that went out before (sent Back to Draft) is archived with no
    restore offer — restore refuses it — and the bulk note is true of every post."""
    from app.mcp.tools_bulk import bulk_drafts
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_removal import archive_draft
    from app.mcp.tools_restore import restore_draft

    user, connection = solo
    one = (await create_draft(parts=[{"text": "one"}]))["draft"]
    single = _answer(await archive_draft(post_id=one["id"]))
    assert single["hint_id"] == "delete_in_archive"
    assert "restore_draft" in single["note"] and "Archive" in single["note"]

    sent = make_post(db, user, status="draft", social_connection_id=connection.id)
    make_scheduled_post(db, user, sent, connection, status="published", platform_post_id="99")
    db.commit()
    gone = _answer(await archive_draft(post_id=str(sent.id)))
    assert gone["status"] == "archived" and gone["hint_id"] == "sent_in_archive"
    assert "restore_draft" not in gone["note"] and "duplicate_draft" in gone["note"]
    # A post that went out is not in the Archive and its delete refuses it.
    assert "Archive" not in gone["note"] and "delete" not in gone["note"]
    again = _answer(await archive_draft(post_id=str(sent.id)))
    assert again["hint_id"] == "sent_in_archive"
    with pytest.raises(ToolError) as raised:
        await restore_draft(post_id=str(sent.id))
    assert _error(raised)["code"] == "conflict"

    sent2 = make_post(db, user, status="draft", social_connection_id=connection.id)
    make_scheduled_post(db, user, sent2, connection, status="published", platform_post_id="98")
    two = (await create_draft(parts=[{"text": "two"}]))["draft"]
    db.commit()
    bulk = _answer(await bulk_drafts(action="archive", items=[{"post_id": two["id"]}, {"post_id": str(sent2.id)}]))
    assert bulk["applied"] == 2
    assert "Those that never went out: restore_draft restores them" in bulk["note"]
    assert "Those that went out are not restored; duplicate_draft" in bulk["note"]


# --------------------------------------------------------------------------- #
# get_instructions / update_instructions
# --------------------------------------------------------------------------- #
def _prefs(db, user) -> dict:
    db.expire_all()
    from app.services.creator_settings import get_agent_preferences

    return get_agent_preferences(db, db.merge(user))


async def test_read_and_change_only_what_is_sent(db, fake_redis, solo):
    from app.mcp.tools_instructions import get_instructions, update_instructions

    user, connection = solo
    read = await get_instructions()
    assert read["writer"] == {"text": "", "enabled": True}
    assert read["accounts"][0]["connection_id"] == str(connection.id)
    assert read["accounts"][0]["use_writing_profile"] is False

    await update_instructions(writer_enabled=False)
    answer = await update_instructions(writer="Short lines.", connection_id=str(connection.id),
                                       account_instructions="No emoji.")
    # A text turns nothing on: the switch stays off as the settings page keeps it.
    assert answer["writer"] == {"text": "Short lines.", "enabled": False}
    assert sorted(answer["changed"]) == ["account_instructions", "writer"]
    assert answer["assistant"] == {"text": "", "enabled": True}
    assert answer["accounts"][0]["instructions"] == "No emoji."
    assert _prefs(db, user)["writer_preferences"] == {"content": "Short lines.", "enabled": False}

    # The same values again: success, nothing changed.
    same = await update_instructions(writer="Short lines.", connection_id=str(connection.id),
                                     account_instructions="No emoji.")
    assert same["changed"] == []
    # "" clears a text.
    cleared = await update_instructions(connection_id=str(connection.id), account_instructions="")
    assert cleared["accounts"][0]["instructions"] == ""


@pytest.mark.parametrize("ask, code", [
    ({"account_instructions": "x"}, "invalid_argument"),
    ({"use_writing_profile": True}, "invalid_argument"),
    ({}, "invalid_argument"),
])
async def test_refusals_change_nothing(db, fake_redis, solo, ask, code):
    from app.mcp.tools_instructions import update_instructions

    user, _connection = solo
    with pytest.raises(ToolError) as raised:
        await update_instructions(writer="Changed?", **ask) if ask else await update_instructions()
    assert _error(raised)["code"] == code
    assert _prefs(db, user)["writer_preferences"]["content"] == ""


async def test_a_foreign_account_and_a_profile_not_ready_change_nothing(db, fake_redis, solo):
    from app.mcp.tools_instructions import update_instructions

    user, connection = solo
    other = make_user(db)
    theirs = make_x_connection(db, other, platform_user_id="2")
    db.flush()
    switch_before = bool(connection.voice_matching_enabled)

    with pytest.raises(ToolError) as raised:
        await update_instructions(writer="Changed?", connection_id=str(theirs.id), account_instructions="x")
    assert _error(raised)["code"] == "not_found"

    # No posts in Postory: no profile to fit drafts to.
    with pytest.raises(ToolError) as raised:
        await update_instructions(writer="Changed?", connection_id=str(connection.id), use_writing_profile=True)
    body = _error(raised)
    assert body["code"] == "writing_profile_not_ready"
    assert body["settings_url"].endswith(f"/accounts/{connection.id}")
    assert "posts_needed" in body
    assert _prefs(db, user)["writer_preferences"]["content"] == ""
    db.expire_all()
    assert bool(db.merge(connection).voice_matching_enabled) is switch_before
    assert theirs.writer_instructions is None
