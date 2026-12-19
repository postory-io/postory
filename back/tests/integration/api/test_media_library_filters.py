"""The gallery's filters and sorts, each file's source and posts, and the
default folder for files that arrive on their own.

Real routes, real DB, the moto R2 fake for the upload paths.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from tests.factories import auth_headers, grant_channels, make_post, make_scheduled_post, make_x_connection
from tests.integration.api.test_media_library import _upload
from tests.integration.api.test_media_library_filling import _direct
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.images import image_bytes

pytestmark = pytest.mark.integration
LIBRARY = "/api/media-library"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _asset(db, user, name, *, minutes=0, size=1000, media_type="image", source="upload", used_minutes=None):
    asset = MediaAsset(
        id=uuid.uuid4(), user_id=user.id, r2_key=f"{user.id}/library/{uuid.uuid4()}.jpg", public_url="https://cdn/x",
        media_type=media_type, mime_type="video/mp4" if media_type == "video" else "image/jpeg", file_size=size,
        file_name=name, status="uploaded", source=source, created_at=T0 + timedelta(minutes=minutes),
        last_used_at=None if used_minutes is None else T0 + timedelta(minutes=used_minutes),
    )
    db.add(asset)
    db.flush()
    return asset


def _on(db, post, asset, status="uploaded"):
    db.add(PostMedia(
        id=uuid.uuid4(), post_id=post.id, user_id=post.user_id, r2_key=asset.r2_key, public_url=asset.public_url,
        media_type=asset.media_type, mime_type=asset.mime_type, file_size=asset.file_size, file_name=asset.file_name,
        status=status, asset_id=asset.id,
    ))
    db.flush()


def _names(client, headers, query=""):
    resp = client.get(f"{LIBRARY}?limit=60{query}", headers=headers)
    assert resp.status_code == 200, resp.text
    return [item["file_name"] for item in resp.json()["items"]]


@pytest.fixture
def world(db, user, second_user):
    """Files on a draft, a scheduled post (on account B only by its schedule), a published
    post, a shadow draft, a removed copy, and none; a peer's account and file."""
    grant_channels(db, user)  # B usable: a paused channel filters to nothing
    a, b = make_x_connection(db, user), make_x_connection(db, user)
    peer_account = make_x_connection(db, second_user)
    draft = make_post(db, user, status="draft", social_connection_id=a.id, content="Draft about mugs and glaze " * 4)
    scheduled = make_post(db, user, status="scheduled", content="Scheduled kiln day")
    make_scheduled_post(db, user, scheduled, b, scheduled_at=T0 + timedelta(days=3))
    published = make_post(db, user, status="archived", social_connection_id=a.id, content="Published launch")
    make_scheduled_post(db, user, published, a, status="published", published_at=T0 + timedelta(days=1))
    shadow = make_post(db, user, status="session_shadow")
    files = {
        "draft.jpg": _asset(db, user, "draft.jpg", minutes=1, size=500, source="post", used_minutes=5),
        "sched.mp4": _asset(db, user, "sched.mp4", minutes=2, size=9000, media_type="video", source="chat"),
        "pub.jpg": _asset(db, user, "pub.jpg", minutes=3, size=3000, source="ai", used_minutes=9),
        "both.jpg": _asset(db, user, "Both.jpg", minutes=4, size=100, source="api", used_minutes=1),
        "shadow.jpg": _asset(db, user, "shadow.jpg", minutes=5, size=200),
        "removed.jpg": _asset(db, user, "removed.jpg", minutes=6, size=300),
        "free.jpg": _asset(db, user, "free.jpg", minutes=7, size=400),
    }
    _on(db, draft, files["draft.jpg"])
    _on(db, scheduled, files["sched.mp4"])
    _on(db, published, files["pub.jpg"])
    _on(db, draft, files["both.jpg"])
    _on(db, published, files["both.jpg"])
    _on(db, shadow, files["shadow.jpg"])
    _on(db, draft, files["removed.jpg"], status="removed")
    _asset(db, second_user, "peer.jpg")
    peer_post = make_post(db, second_user, status="draft", social_connection_id=peer_account.id)
    db.commit()
    return {"a": a, "b": b, "peer_account": peer_account, "draft": draft, "scheduled": scheduled,
            "published": published, "files": files, "peer_post": peer_post}


def test_filters_combine_and_read_posts_live(client, as_user, world):
    a, b = world["a"].id, world["b"].id
    assert _names(client, as_user) == ["free.jpg", "removed.jpg", "shadow.jpg", "Both.jpg", "pub.jpg", "sched.mp4", "draft.jpg"]
    assert _names(client, as_user, "&type=video") == ["sched.mp4"]
    assert _names(client, as_user, "&used_in=draft") == ["Both.jpg", "draft.jpg"]
    assert _names(client, as_user, "&used_in=scheduled") == ["sched.mp4"]
    assert _names(client, as_user, "&used_in=published") == ["Both.jpg", "pub.jpg"]
    # A shadow draft's file and a removed copy are in no post.
    assert _names(client, as_user, "&used_in=unused") == ["free.jpg", "removed.jpg", "shadow.jpg"]
    assert _names(client, as_user, "&used_in=unused&used_in=scheduled") == ["free.jpg", "removed.jpg", "shadow.jpg", "sched.mp4"]
    # Account: the post's own connection or a schedule's.
    assert _names(client, as_user, f"&account_id={a}") == ["Both.jpg", "pub.jpg", "draft.jpg"]
    assert _names(client, as_user, f"&account_id={b}") == ["sched.mp4"]
    assert _names(client, as_user, f"&account_id={a}&account_id={b}&type=image") == ["Both.jpg", "pub.jpg", "draft.jpg"]
    # Status and account hold on the same post.
    assert _names(client, as_user, f"&account_id={b}&used_in=draft") == []
    assert _names(client, as_user, f"&account_id={a}&used_in=unused") == []
    assert _names(client, as_user, "&source=ai&source=chat") == ["pub.jpg", "sched.mp4"]
    assert _names(client, as_user, "&source=api&q=bo") == ["Both.jpg"]
    # Another user's account filters to nothing; it never reaches their files.
    assert _names(client, as_user, f"&account_id={world['peer_account'].id}") == []
    assert client.get(f"{LIBRARY}?used_in=everything", headers=as_user).status_code == 422
    assert client.get(f"{LIBRARY}?sort=random", headers=as_user).status_code == 422


def test_sorts(client, as_user, world):
    assert _names(client, as_user, "&sort=oldest")[:3] == ["draft.jpg", "sched.mp4", "pub.jpg"]
    assert _names(client, as_user, "&sort=recently_used")[:3] == ["pub.jpg", "draft.jpg", "Both.jpg"]
    assert _names(client, as_user, "&sort=largest")[:3] == ["sched.mp4", "pub.jpg", "draft.jpg"]
    assert _names(client, as_user, "&sort=name")[:3] == ["Both.jpg", "draft.jpg", "free.jpg"]


def test_each_file_carries_its_source_and_posts(client, as_user, world):
    items = {i["file_name"]: i for i in client.get(LIBRARY, headers=as_user).json()["items"]}
    both = items["Both.jpg"]
    assert both["source"] == "api" and both["used_in_posts"] == 2
    by_status = {p["status"]: p for p in both["posts"]}
    assert set(by_status) == {"draft", "published"}
    draft = by_status["draft"]
    assert draft["id"] == str(world["draft"].id)
    assert len(draft["excerpt"]) <= 60 and draft["excerpt"].startswith("Draft about mugs")
    assert [acc["id"] for acc in draft["accounts"]] == [str(world["a"].id)]
    assert draft["accounts"][0]["platform"] == "x"
    assert by_status["published"]["date"].startswith("2026-11-02")
    sched = items["sched.mp4"]["posts"][0]
    assert sched["status"] == "scheduled" and sched["date"].startswith("2026-11-04")
    assert [acc["id"] for acc in sched["accounts"]] == [str(world["b"].id)]
    assert items["shadow.jpg"]["posts"] == [] and items["removed.jpg"]["posts"] == []
    assert items["pub.jpg"]["source"] == "ai"


def test_newest_in_a_folder_keeps_its_manual_order(client, db, user, as_user):
    folder = client.post(f"{LIBRARY}/folders", headers=as_user, json={"name": "Kit"}).json()["id"]
    first, second = _asset(db, user, "first.jpg", minutes=1), _asset(db, user, "second.jpg", minutes=2)
    first.folder_id = second.folder_id = uuid.UUID(folder)
    first.sort_rank, second.sort_rank = 2, 1
    db.commit()
    assert _names(client, as_user, f"&folder={folder}") == ["second.jpg", "first.jpg"]
    assert _names(client, as_user, f"&folder={folder}&sort=oldest") == ["first.jpg", "second.jpg"]
    assert _names(client, as_user, f"&folder={folder}&sort=name&q=d") == ["second.jpg"]


def test_default_folder_setting_and_where_new_files_land(client, db, user, as_user, second_user, r2):
    assert client.get(f"{LIBRARY}/settings", headers=as_user).json() == {"default_folder_id": None}
    inbox = client.post(f"{LIBRARY}/folders", headers=as_user, json={"name": "Inbox"}).json()["id"]
    kit = client.post(f"{LIBRARY}/folders", headers=as_user, json={"name": "Kit"}).json()["id"]
    theirs = client.post(f"{LIBRARY}/folders", headers=auth_headers(second_user), json={"name": "Theirs"}).json()["id"]

    refused = client.patch(f"{LIBRARY}/settings", headers=as_user, json={"default_folder_id": theirs})
    assert refused.status_code == 404 and refused.json()["code"] == "media_folder_not_found"
    saved = client.patch(f"{LIBRARY}/settings", headers=as_user, json={"default_folder_id": inbox})
    assert saved.status_code == 200 and saved.json() == {"default_folder_id": inbox}
    assert client.patch(f"{LIBRARY}/settings", headers=as_user, json={}).json() == {"default_folder_id": inbox}

    # A composer file lands in the default folder, marked post.
    post = make_post(db, user, status="draft")
    composed = _upload(client, r2, as_user, post)
    asset = db.get(MediaAsset, composed["asset_id"])
    assert (str(asset.folder_id), asset.source, asset.keep_in_library) == (inbox, "post", False)
    # A Media-page upload keeps the folder it was made in, marked upload.
    uploaded = _direct(client, r2, db, as_user, image_bytes("page upload"), folder_id=kit)
    assert client.post(f"{LIBRARY}/{uploaded}/confirm", headers=as_user).status_code == 200
    db.expire_all()
    page_file = db.get(MediaAsset, uploaded)
    assert (str(page_file.folder_id), page_file.source) == (kit, "upload")
    root_upload = _direct(client, r2, db, as_user, image_bytes("root upload"))
    assert db.get(MediaAsset, root_upload).folder_id is None
    # A chat video (library upload, not kept) is marked chat and lands in the default folder.
    chat = client.post(f"{LIBRARY}/upload", headers=as_user, json={
        "file_name": "clip.mp4", "mime_type": "video/mp4", "file_size": 2048, "keep_in_library": False, "source": "chat",
    })
    assert chat.status_code == 200, chat.text
    chat_file = db.get(MediaAsset, chat.json()["asset_id"])
    assert (str(chat_file.folder_id), chat_file.source) == (inbox, "chat")
    # The same bytes again keep their first source.
    again = _upload(client, r2, as_user, make_post(db, user, status="draft"), body=image_bytes("page upload"))
    assert again["asset_id"] == uploaded and db.get(MediaAsset, uploaded).source == "upload"

    # Deleting the folder clears the setting: new files go to General.
    assert client.delete(f"{LIBRARY}/folders/{inbox}", headers=as_user).status_code == 204
    assert client.get(f"{LIBRARY}/settings", headers=as_user).json() == {"default_folder_id": None}
    later = _upload(client, r2, as_user, make_post(db, user, status="draft"))
    assert db.get(MediaAsset, later["asset_id"]).folder_id is None
    assert client.patch(f"{LIBRARY}/settings", headers=as_user, json={"default_folder_id": None}).status_code == 200


def test_session_id_lists_only_what_that_chat_made(client, db, user, second_user):
    """The post editor's Create image watches its chat by ``session_id``: the files that chat drew or
    made, never one it was given, another chat's, or a peer's."""
    from decimal import Decimal

    from app.models.image_generation import ImageGeneration
    from app.models.video_generation import VideoGeneration

    drawn = _asset(db, user, "drawn.png", minutes=1, source="ai")
    clip = _asset(db, user, "clip.mp4", minutes=2, media_type="video", source="ai")
    other = _asset(db, user, "other.png", minutes=3, source="ai")
    _asset(db, user, "given.jpg", minutes=4)
    theirs = _asset(db, second_user, "theirs.png", minutes=5, source="ai")
    db.add_all([
        ImageGeneration(user_id=user.id, session_id="chat-1", prompt="a lime", model="m", aspect="1:1",
                        status="succeeded", price_credits=1, idempotency_key=uuid.uuid4(), asset_id=drawn.id),
        ImageGeneration(user_id=user.id, session_id="chat-2", prompt="a pear", model="m", aspect="1:1",
                        status="succeeded", price_credits=1, idempotency_key=uuid.uuid4(), asset_id=other.id),
        ImageGeneration(user_id=second_user.id, session_id="chat-1", prompt="theirs", model="m", aspect="1:1",
                        status="succeeded", price_credits=1, idempotency_key=uuid.uuid4(), asset_id=theirs.id),
        VideoGeneration(user_id=user.id, session_id="chat-1", model="x-ai/grok-imagine-video-1.5-lite", aspect="9:16",
                        duration_s=6, resolution="720p", status="succeeded", target="chat", price_credits=Decimal("4"),
                        idempotency_key=uuid.uuid4(), asset_id=clip.id),
    ])
    db.commit()
    headers = auth_headers(user)
    assert sorted(_names(client, headers, "&session_id=chat-1")) == ["clip.mp4", "drawn.png"]
    assert _names(client, headers, "&session_id=chat-9") == []
