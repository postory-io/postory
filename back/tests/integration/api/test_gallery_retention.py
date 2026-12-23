"""Gallery cleanup as the user sees it: the date a file goes, keeping it, and the
last use a draft or schedule leaves behind; the three periods of
Media settings — post files on drafts, post files nothing holds, library files —
and what holds a file under all of them."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import text

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from tests.support.fakes.r2 import r2  # noqa: F401


def _released(db, r2, user, body: bytes, *, days_ago: int) -> MediaAsset:
    from tests.integration.api.test_chat_attachments_library import library_file

    asset = library_file(db, r2, user, body)
    asset.keep_in_library = False
    asset.last_used_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    db.commit()
    return asset


def _item(client, headers, asset_id) -> dict:
    page = client.get("/api/media-library", headers=headers)
    assert page.status_code == 200, page.text
    return next(item for item in page.json()["items"] if item["id"] == str(asset_id))


def test_a_deleted_draft_leaves_its_file_a_full_retention(client, db, user, as_user, r2):
    from app.services.media_retention import eligible, sweep_gallery
    from tests.factories import make_post, make_post_media

    asset = _released(db, r2, user, b"composer photo", days_ago=40)
    draft = make_post(db, user, status="draft")
    make_post_media(db, draft, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size)
    db.commit()
    now = datetime.now(timezone.utc)
    assert sweep_gallery(db, now) == 0
    db.refresh(asset)
    assert abs(asset.last_used_at - now) < timedelta(seconds=1)  # held: stamped, not deleted
    assert client.delete(f"/api/posts/{draft.id}", headers=as_user).status_code == 204
    db.expire_all()
    assert sweep_gallery(db, now + timedelta(minutes=10)) == 0
    assert not eligible(db, user, now + timedelta(days=29)).all()
    assert [a.id for a in eligible(db, user, now + timedelta(days=30, minutes=1))] == [asset.id]


def test_an_archived_draft_keeps_its_files_like_a_draft(client, db, user, as_user, r2):
    """The Archive promises a restore: a never-sent archived post's file follows
    the drafts period, a sent or failed one's the published period."""
    from app.services.media_retention import sweep_gallery
    from tests.factories import make_connection, make_post, make_post_media, make_publish_task, make_scheduled_post

    now = datetime.now(timezone.utc)
    then = now - timedelta(days=40)
    files = {}
    for kind in ("unsent", "cancelled", "sent", "failed"):
        asset = _released(db, r2, user, kind.encode(), days_ago=40)
        post = make_post(db, user, status="archived", updated_at=then, created_at=then)
        make_post_media(db, post, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size, created_at=then)
        if kind in ("cancelled", "sent"):
            make_scheduled_post(db, user, post, make_connection(db, user), status="published" if kind == "sent" else "cancelled")
        if kind == "failed":
            make_publish_task(db, user, post=post, status="failed")
        files[kind] = (asset.id, post.id)
    user.media_draft_retention_from = then - timedelta(days=1)
    db.commit()
    assert _ids(db, user, now) == {files["sent"][0], files["failed"][0]}
    assert sweep_gallery(db, now) == 2
    db.expire_all()
    restored = client.patch(f"/api/posts/{files['unsent'][1]}/status", headers=as_user, json={"status": "draft"})
    assert restored.status_code == 200, restored.text
    assert db.get(MediaAsset, files["unsent"][0]).deleted_at is None
    # The drafts period still ends it: 90 days from the archived post's last edit.
    assert files["cancelled"][0] in _ids(db, user, then + timedelta(days=91))


def test_the_gallery_shows_when_a_file_goes_and_keeps_it_on_request(client, db, user, as_user, r2):
    from tests.factories import make_post, make_post_media

    free = _released(db, r2, user, b"free", days_ago=3)
    held = _released(db, r2, user, b"held", days_ago=3)
    kept = _released(db, r2, user, b"kept", days_ago=3)
    kept.keep_in_library, free.alt_text = True, "a dog"
    draft = make_post(db, user, status="draft")
    make_post_media(db, draft, asset_id=held.id, r2_key=held.r2_key, file_size=held.file_size)
    db.commit()
    shown = _item(client, as_user, free.id)
    assert shown["keep_in_library"] is False
    assert datetime.fromisoformat(shown["auto_delete_at"]) == free.last_used_at + timedelta(days=30)
    # A draft holds a post file for the drafts period: 90 days from its last edit by default.
    held_until = datetime.fromisoformat(_item(client, as_user, held.id)["auto_delete_at"])
    assert abs(held_until - (draft.updated_at + timedelta(days=90))) < timedelta(minutes=1)  # or its file's attach
    shown_kept = _item(client, as_user, kept.id)
    assert shown_kept["keep_in_library"] is True and shown_kept["auto_delete_at"] is None

    pinned = client.patch(f"/api/media-library/{free.id}", headers=as_user, json={"keep_in_library": True})
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["keep_in_library"] is True and pinned.json()["auto_delete_at"] is None
    assert pinned.json()["alt_text"] == "a dog"  # only the fields sent change
    released = client.patch(f"/api/media-library/{free.id}", headers=as_user, json={"keep_in_library": False})
    assert released.json()["keep_in_library"] is False
    # Letting it go starts its full period now, never a delete on the next sweep.
    assert datetime.fromisoformat(released.json()["auto_delete_at"]) > datetime.now(timezone.utc) + timedelta(days=29)

    assert client.put("/api/media-library/retention", headers=as_user, json={"published": 0}).status_code == 200
    assert _item(client, as_user, free.id)["auto_delete_at"] is None


def test_a_elements_file_is_held_under_every_period(client, db, user, as_user, r2):
    """The sweep, the shown date and the period preview all skip it."""
    from app.models.element import Element
    from app.services.media_retention import eligible, sweep_gallery

    free = _released(db, r2, user, b"free", days_ago=40)
    held = _released(db, r2, user, b"held", days_ago=40)
    other = _released(db, r2, user, b"held in library", days_ago=400)
    other.keep_in_library, user.media_library_retention_days = True, 30
    item = Element(user_id=user.id, name="Logo", slug="logo", asset_ids=[str(other.id), str(held.id)])
    db.add(item)
    db.commit()
    now = datetime.now(timezone.utc)

    assert _item(client, as_user, held.id)["auto_delete_at"] is None
    preview = client.get("/api/media-library/retention/preview?kind=library&days=30", headers=as_user).json()
    assert preview["files"] == 0
    assert [a.id for a in eligible(db, user, now)] == [free.id]
    assert sweep_gallery(db, now) == 1
    db.expire_all()
    assert [db.get(MediaAsset, a).deleted_at is None for a in (held.id, other.id, free.id)] == [True, True, False]

    # Let go: a full period from the last day the item held it.
    db.delete(item)
    db.commit()
    assert not _ids(db, user, now + timedelta(days=29))
    assert _ids(db, user, now + timedelta(days=31)) == {held.id, other.id}


def test_another_users_item_naming_a_file_holds_nothing(db, user, r2):
    from app.models.element import Element
    from tests.factories import make_user

    free = _released(db, r2, user, b"free", days_ago=40)
    db.add(Element(user_id=make_user(db).id, name="Logo", slug="logo", asset_ids=[str(free.id)]))
    db.commit()
    assert _ids(db, user, datetime.now(timezone.utc)) == {free.id}


def _ids(db, user, now, periods=None) -> set:
    from app.services.media_retention import eligible

    return {a.id for a in eligible(db, user, now, periods)}


def _dates(db, user, assets, now) -> dict:
    from app.services.media_retention import auto_delete_dates

    return auto_delete_dates(db, user, [a.id for a in assets], now)


def test_settings_read_save_and_validate_per_period(client, db, user, as_user):
    assert client.get("/api/media-library/retention", headers=as_user).json() == {
        "drafts": 90, "published": 30, "library": 0,
    }
    saved = client.put("/api/media-library/retention", headers=as_user, json={"drafts": 7, "library": 365})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"drafts": 7, "published": 30, "library": 365}  # only the periods sent change
    db.expire_all()
    assert (user.media_draft_retention_days, user.media_published_retention_days,
            user.media_library_retention_days) == (7, 30, 365)
    # Each period takes only its own choices.
    assert client.put("/api/media-library/retention", headers=as_user, json={"library": 7}).status_code == 422
    assert client.put("/api/media-library/retention", headers=as_user, json={"drafts": 365}).status_code == 422
    preview = client.get("/api/media-library/retention/preview?kind=library&days=30", headers=as_user)
    assert preview.status_code == 200, preview.text
    assert client.get("/api/media-library/retention/preview?kind=library&days=7", headers=as_user).status_code == 422
    assert client.get("/api/media-library/retention/preview?kind=all&days=30", headers=as_user).status_code == 422
    assert "retention_days" not in client.get("/api/media-library", headers=as_user).json()["usage"]


def test_drafts_period_counts_from_the_last_edit_of_every_draft_holding_a_post_file(client, db, user, as_user, r2):
    from app.models.post_media import PostMedia
    from app.services.media_retention import Periods, sweep_gallery
    from tests.factories import make_post, make_post_media

    now = datetime.now(timezone.utc)
    edited = now - timedelta(days=40)
    asset = _released(db, r2, user, b"draft photo", days_ago=40)
    stale = make_post(db, user, status="draft", updated_at=edited, created_at=edited)
    placed = make_post_media(db, stale, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size,
                             created_at=edited)
    user.media_draft_retention_days, user.media_draft_retention_from = 30, now - timedelta(days=1)
    db.commit()
    # The period began yesterday (the deploy for an existing account): an older draft's clock starts there.
    assert not _ids(db, user, now)
    assert _dates(db, user, [asset], now) == {asset.id: now - timedelta(days=1) + timedelta(days=30)}
    assert client.get("/api/media-library/retention/preview?kind=drafts&days=30", headers=as_user).json()["files"] == 0
    # Never: a draft keeps its files, whatever the published period says.
    user.media_draft_retention_days, user.media_draft_retention_from = 0, edited - timedelta(days=30)
    db.commit()
    assert not _ids(db, user, now) and not _dates(db, user, [asset], now)
    assert client.get("/api/media-library/retention/preview?kind=drafts&days=30", headers=as_user).json()["files"] == 1
    assert client.get("/api/media-library/retention/preview?kind=published&days=7", headers=as_user).json()["files"] == 0
    user.media_draft_retention_days = 30
    db.commit()
    assert _dates(db, user, [asset], now) == {asset.id: edited + timedelta(days=30)}
    assert _ids(db, user, now) == {asset.id}
    assert not _ids(db, user, now, Periods(drafts=90))

    # A second, fresh draft holds it until that one sits unedited too.
    fresh = make_post(db, user, status="draft", updated_at=now - timedelta(days=2))
    make_post_media(db, fresh, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size, created_at=edited)
    db.commit()
    assert not _ids(db, user, now)
    assert _dates(db, user, [asset], now) == {asset.id: now - timedelta(days=2) + timedelta(days=30)}

    # Attaching a file to an old draft is an edit of it.
    other = _released(db, r2, user, b"attached today", days_ago=40)
    make_post_media(db, stale, asset_id=other.id, r2_key=other.r2_key, file_size=other.file_size, created_at=now)
    db.commit()
    assert other.id not in _ids(db, user, now + timedelta(days=29))
    assert other.id in _ids(db, user, now + timedelta(days=30, minutes=1))

    db.delete(fresh)
    db.commit()
    assert sweep_gallery(db, now) == 1
    db.expire_all()
    assert asset.deleted_at and not other.deleted_at
    # The draft stays, its file a placeholder the post says the auto-delete took.
    assert stale.status == "draft"
    row = db.get(PostMedia, placed.id)
    assert (row.status, row.removed_reason, row.public_url) == ("removed", "retention", "")
    shown = client.get(f"/api/posts/{stale.id}", headers=as_user).json()["media"]
    assert {(m["id"], m["status"], m["removed_reason"]) for m in shown} >= {(str(placed.id), "removed", "retention")}


def test_a_retention_placeholder_is_never_sent(db, user):
    from app.services.publish_media_preflight import collect_expired_media_issues, sendable_and_expired_media
    from tests.factories import make_connection, make_post, make_post_media

    post = make_post(db, user, status="draft")
    make_post_media(db, post, status="removed", public_url="", removed_reason="retention")
    db.commit()
    sendable, placeholders = sendable_and_expired_media(db, post)
    assert not sendable and len(placeholders) == 1
    issues = collect_expired_media_issues(post, [make_connection(db, user)], placeholders)
    assert [issue.code for issue in issues] == ["media_unavailable"]


def test_library_period_counts_from_the_last_use_and_spares_files_on_drafts(client, db, user, as_user, r2):
    from tests.integration.api.test_chat_attachments_library import library_file
    from app.services.media_retention import Periods, sweep_gallery
    from tests.factories import make_post, make_post_media

    now = datetime.now(timezone.utc)
    old = now - timedelta(days=100)
    loose, on_draft, recent = [library_file(db, r2, user, body) for body in (b"loose", b"on draft", b"recent")]
    for asset, used in ((loose, old), (on_draft, old), (recent, now - timedelta(days=10))):
        asset.last_used_at = used
    stale = make_post(db, user, status="draft", updated_at=old, created_at=old)
    make_post_media(db, stale, asset_id=on_draft.id, r2_key=on_draft.r2_key, created_at=old)
    db.commit()
    assert all(a.keep_in_library for a in (loose, on_draft, recent))
    # Default never: library files stay, the post periods never reach them.
    assert not _ids(db, user, now, Periods(drafts=7, published=7))
    assert not _dates(db, user, [loose, on_draft, recent], now)
    preview = client.get("/api/media-library/retention/preview?kind=library&days=90", headers=as_user).json()
    assert preview["files"] == 1 and preview["bytes"] == len(b"loose")

    assert client.put("/api/media-library/retention", headers=as_user,
                      json={"library": 90, "drafts": 7}).status_code == 200
    db.expire_all()
    # A draft holds a library file under the drafts period too.
    assert _dates(db, user, [loose, on_draft, recent], now) == {
        loose.id: old + timedelta(days=90), recent.id: now - timedelta(days=10) + timedelta(days=90),
    }
    assert _ids(db, user, now) == {loose.id}
    assert not _ids(db, user, now, Periods(library=180))
    assert sweep_gallery(db, now) == 1
    db.expire_all()
    assert loose.deleted_at and not on_draft.deleted_at and not recent.deleted_at
    # The stamp keeps a held library file's last use at the last day a draft held it.
    assert abs(on_draft.last_used_at - now) < timedelta(seconds=1)


def test_a_published_delivery_shows_its_retention_placeholder_only_in_the_apps_own_read(client, db, user, as_user):
    """The calendar peek (GET one delivery) lists a file the media settings removed, so the post
    says why; the list, MCP and the public API keep uploaded files only."""
    from app.models.scheduled_post import ScheduledPost
    from app.services.scheduled_posts_serialize import _scheduled_post_to_response
    from tests.factories import make_connection, make_post, make_post_media, make_scheduled_post

    post = make_post(db, user, status="published")
    kept = make_post_media(db, post, position=0)
    gone = make_post_media(db, post, position=1, status="removed", public_url="", removed_reason="retention")
    make_post_media(db, post, position=2, status="removed", public_url="")
    row = make_scheduled_post(db, user, post, make_connection(db, user), status="published")
    db.commit()

    peek = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=as_user).json()["post_media"]
    assert [(m["id"], m["status"], m.get("removed_reason")) for m in peek] == [
        (str(kept.id), "uploaded", None), (str(gone.id), "removed", "retention"),
    ]
    db.expire_all()
    others = _scheduled_post_to_response(db.get(ScheduledPost, row.id)).post_media
    assert [m["id"] for m in others] == [str(kept.id)] and "removed_reason" not in others[0]


def test_schedules_repeats_studio_and_sends_hold_files_under_every_period(client, db, user, as_user, r2):
    from tests.factories import make_connection, make_post, make_post_media, make_publish_task, make_scheduled_post
    from tests.integration.api.test_chat_attachments_library import library_file
    from app.services.media_retention import sweep_gallery

    now = datetime.now(timezone.utc)
    old = now - timedelta(days=400)
    connection = make_connection(db, user)
    queued_draft = make_post(db, user, status="draft", updated_at=old, created_at=old)
    make_scheduled_post(db, user, queued_draft, connection, status="pending")
    failed_retry = make_post(db, user, status="failed", updated_at=old, created_at=old)
    make_scheduled_post(db, user, failed_retry, connection, status="failed")
    sending = make_post(db, user, status="draft", updated_at=old, created_at=old)
    make_publish_task(db, user, post_id=sending.id, connection=connection, status="pending")
    holders = [
        make_post(db, user, status="scheduled", updated_at=old, created_at=old),
        make_post(db, user, status="session_shadow", updated_at=old, created_at=old),
        make_post(db, user, status="published", updated_at=old, created_at=old, repeat_interval="1w"),
        make_post(db, user, status="draft", updated_at=old, created_at=old, repeat_interval="1m",
                  repeat_until=now + timedelta(days=500)),
        queued_draft, failed_retry, sending,
    ]
    files = []
    for index, post in enumerate(holders):
        for keep in (False, True):
            asset = library_file(db, r2, user, f"held {index} {keep}".encode())
            asset.keep_in_library, asset.last_used_at = keep, old
            make_post_media(db, post, asset_id=asset.id, r2_key=asset.r2_key, created_at=old)
            files.append(asset)
    db.commit()
    assert client.put("/api/media-library/retention", headers=as_user,
                      json={"drafts": 7, "published": 7, "library": 30}).status_code == 200
    db.expire_all()
    later = now + timedelta(days=365)
    assert not _ids(db, user, later) and not _dates(db, user, files, later)
    for kind, days in (("drafts", 7), ("published", 7), ("library", 30)):
        preview = client.get(f"/api/media-library/retention/preview?kind={kind}&days={days}", headers=as_user)
        assert preview.json()["files"] == 0, kind
    assert sweep_gallery(db, now) == 0
    db.expire_all()
    assert not any(asset.deleted_at for asset in files)


def test_a_chat_photo_sent_later_moves_the_date(client, db, user, as_user, r2):
    asset = _released(db, r2, user, b"sent", days_ago=20)
    sent = datetime.now(timezone.utc) - timedelta(days=2)
    db.add(ChatAttachment(id=uuid4(), user_id=user.id, source_asset_id=asset.id, status="uploaded",
                          r2_key=asset.r2_key, incoming_key="", public_url=asset.public_url,
                          mime_type="image/jpeg", file_size=asset.file_size, session_id="s-1", sent_at=sent))
    db.commit()
    assert datetime.fromisoformat(_item(client, as_user, asset.id)["auto_delete_at"]) == sent + timedelta(days=30)


def test_impact_names_chats_by_title(client, db, user, as_user, r2):
    asset = _released(db, r2, user, b"in chats", days_ago=1)
    # ADK makes its tables at runtime, not Alembic: the test template has none.
    db.execute(text(
        "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
        "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
        "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"
    ))
    for session_id, state in (("named", {"session_name": "Launch week"}), ("blank", {})):
        db.execute(text(
            "INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
            "VALUES ('postory', :uid, :sid, :state, now(), now())"
        ), {"uid": str(user.id), "sid": session_id, "state": json.dumps(state)})
        db.add(ChatAttachment(id=uuid4(), user_id=user.id, source_asset_id=asset.id, status="uploaded",
                              r2_key=asset.r2_key, incoming_key="", public_url=asset.public_url,
                              mime_type="image/jpeg", file_size=asset.file_size, session_id=session_id))
    db.commit()
    preview = client.post("/api/media-library/delete/preview", headers=as_user, json={"asset_ids": [str(asset.id)]})
    assert preview.status_code == 200, preview.text
    assert preview.json()["chats"] == [{"id": "blank", "title": ""}, {"id": "named", "title": "Launch week"}]


