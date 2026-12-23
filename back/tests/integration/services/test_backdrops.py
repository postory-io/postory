"""An image put on a background, through the app's routes, the database and the fake of R2: what is
saved, what it remembers, what holds what, and the picture swapped on a post."""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from app.models.element import Element
from app.models.media_asset import MediaAsset
from app.models.post_media import PostMedia
from app.services.backdrops import service
from app.services.media_retention import eligible
from tests.factories import make_post, make_post_media, make_user
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.factories.connections import make_threads_connection
from tests.factories.posts import make_thread_post
from tests.factories.scheduling import make_publish_task, make_scheduled_post
from tests.factories.users import auth_headers
from tests.integration.api.test_chat_attachments_library import BUCKET, confirmed_photo, library_file
from tests.support.fakes.r2 import r2  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration


def picture(color, size=(600, 400)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture()
def shot(db, user, r2):
    asset = library_file(db, r2, user, picture("red"), mime="image/png")
    asset.file_name, asset.alt_text = "chart.png", "MRR by month"
    db.commit()
    return asset


@pytest.fixture()
def brand(db, user, r2):
    return library_file(db, r2, user, picture("navy", (1600, 900)), mime="image/png")


@pytest.fixture()
def put(client, as_user):
    def call(image_id, status=200, headers=None, **settings):
        resp = client.post("/api/media-library/backdrop", headers=headers or as_user,
                           json={"image_id": str(image_id), **settings})
        assert resp.status_code == status, resp.text
        return resp.json()
    return call


def test_a_new_file_beside_the_original_that_remembers_what_it_was_made_from(client, db, as_user, r2, put, shot, brand):
    made = put(shot.id, background=str(brand.id), padding=10)
    assert made["id"] != str(shot.id) and made["file_name"] == "chart on background.jpg"
    assert made["alt_text"] == "MRR by month" and made["mime_type"] == "image/jpeg"
    assert made["backdrop"] == {
        "preset": None, "background_id": str(brand.id), "background_url": brand.public_url,
        "shape": "auto", "padding": 10, "corners": 4, "shadow": "soft"}
    stored = r2.get_object(Bucket=BUCKET, Key=db.get(MediaAsset, uuid.UUID(made["id"])).r2_key)["Body"].read()
    with Image.open(io.BytesIO(stored)) as img:
        assert img.size == (made["width"], made["height"])
    db.refresh(shot)
    assert shot.deleted_at is None and shot.made_from is None
    state = client.get(f"/api/media-library/backdrop/{made['id']}", headers=as_user).json()
    assert state["original"]["id"] == str(shot.id) and state["backdrop"] == made["backdrop"]
    bare = client.get(f"/api/media-library/backdrop/{shot.id}", headers=as_user).json()
    assert bare["original"]["id"] == str(shot.id) and bare["backdrop"] is None


def test_changing_it_starts_from_the_original_and_keeps_what_is_not_named(put, shot, brand):
    made = put(shot.id, background=str(brand.id), padding=10, corners=9, shadow="none")
    changed = put(made["id"], padding=3)
    assert changed["backdrop"] == {**made["backdrop"], "padding": 3}
    assert changed["width"] < made["width"]
    onto = put(changed["id"], background="preset:ocean")
    assert onto["backdrop"]["preset"] == "ocean" and onto["backdrop"]["padding"] == 3
    assert (onto["width"], onto["height"]) == (changed["width"], changed["height"])  # never a frame in a frame
    assert put(onto["id"], background="none")["id"] == str(shot.id)
    assert put(shot.id, background="none")["id"] == str(shot.id)


def test_the_same_ask_answers_the_same_file_and_another_never_does(db, put, shot, brand):
    first = put(shot.id, background="preset:dusk", padding=0, corners=0, shadow="none")
    again = put(shot.id, background="preset:dusk", padding=0, corners=0, shadow="none")
    assert again["id"] == first["id"] and again["duplicate"] and not first["duplicate"]
    # Nothing of the background shows, yet it is another recipe: its own file, so changing it later is right.
    other = put(shot.id, background="preset:ocean", padding=0, corners=0, shadow="none")
    assert other["id"] != first["id"] and other["backdrop"]["preset"] == "ocean"


def test_a_file_that_came_back_by_an_upload_or_a_sync_learns_its_recipe(db, user, r2, put, shot):
    first = put(shot.id, background="preset:dusk")
    row = db.get(MediaAsset, uuid.UUID(first["id"]))
    row.made_from = None
    db.commit()
    again = put(shot.id, background="preset:dusk")
    assert again["id"] == first["id"] and again["backdrop"]["preset"] == "dusk"


def _element(db, user, *assets, slug="brand-bg") -> Element:
    item = Element(user_id=user.id, name="Brand", slug=slug, category="brand", asset_ids=[str(a.id) for a in assets])
    db.add(item)
    db.commit()
    return item


def test_an_element_is_a_background_by_its_name_and_never_a_guess(db, user, r2, put, shot, brand):
    item = _element(db, user, brand)
    assert put(shot.id, background="@brand-bg")["backdrop"]["background_id"] == str(brand.id)
    assert put(shot.id, background=str(item.id))["backdrop"]["background_id"] == str(brand.id)
    logo = library_file(db, r2, user, picture("white", (90, 90)), mime="image/png")
    _element(db, user, logo, brand, slug="kit")
    refused = put(shot.id, 422, background="kit")
    assert refused["code"] == "background_which" and refused["images"] == [str(logo.id), str(brand.id)]


def test_refusals_say_why(db, user, r2, put, shot, brand):
    from app.services.media_library import delete_asset

    assert put(uuid.uuid4(), 404, background="preset:dusk")["code"] == "image_not_found"
    assert put(shot.id, 422)["code"] == "background_required"
    for missing in ("preset:none-such", "no-such-element", str(uuid.uuid4())):
        assert put(shot.id, 404, background=missing)["code"] == "background_not_found"
    clip = library_file(db, r2, user, b"clip", mime="video/mp4", media_type="video")
    assert put(clip.id, 404, background="preset:dusk")["code"] == "image_not_found"
    broken = library_file(db, r2, user, b"not a picture", mime="image/png")
    assert put(broken.id, 422, background="preset:dusk")["code"] == "image_unreadable"
    assert put(shot.id, 422, background=str(broken.id))["code"] == "background_unreadable"

    made = put(shot.id, background=str(brand.id))
    delete_asset(db, user.id, brand.id, force=True)
    assert put(made["id"], 409, padding=2)["code"] == "background_gone"
    onto = put(made["id"], background="preset:mint")
    delete_asset(db, user.id, shot.id, force=True)
    assert put(onto["id"], 409, padding=2)["code"] == "original_gone"


def test_another_users_files_are_not_found(client, db, user, r2, put, shot, brand):
    other = make_user(db)
    db.commit()
    headers = auth_headers(other)
    theirs = library_file(db, r2, other, picture("green"), mime="image/png")
    assert put(shot.id, 404, headers=headers, background="preset:dusk")["code"] == "image_not_found"
    assert put(theirs.id, 404, headers=headers, background=str(brand.id))["code"] == "background_not_found"
    assert client.get(f"/api/media-library/backdrop/{shot.id}", headers=headers).status_code == 404


def test_a_framed_image_holds_its_original_and_background_from_the_cleanups(db, user, r2, put, shot, brand):
    from app.services.media_library import delete_asset
    from app.services.media_retention import Periods

    made = put(shot.id, background=str(brand.id))
    old = datetime.now(timezone.utc) - timedelta(days=500)
    for asset in db.query(MediaAsset).filter(MediaAsset.user_id == user.id):
        asset.last_used_at, asset.keep_in_library = old, asset.id != brand.id
    framed = db.get(MediaAsset, uuid.UUID(made["id"]))
    framed.last_used_at = datetime.now(timezone.utc)
    db.commit()
    periods = Periods(published=30, library=30)
    assert eligible(db, user, datetime.now(timezone.utc), periods).all() == []
    delete_asset(db, user.id, framed.id, force=True)
    assert {a.id for a in eligible(db, user, datetime.now(timezone.utc), periods)} == {shot.id, brand.id}


def test_the_cloud_cleanup_of_a_full_library_leaves_them_too(db, user, r2, put, shot, brand):
    from app.services.plan_limits import storage

    if not hasattr(storage, "least_used_over"):
        pytest.skip("the open edition has no paid room")
    made = put(shot.id, background=str(brand.id))
    assert [str(a.id) for a in storage.least_used_over(db, user.id, 10**9)] == [made["id"]]


def test_a_chat_photo_and_a_posts_own_file_become_library_files_first(client, db, user, as_user, r2, put):
    from app.models.chat_attachment import ChatAttachment

    photo_id = confirmed_photo(client, db, r2, as_user)
    made = put(photo_id, background="preset:paper")
    db.expire_all()
    source = db.get(ChatAttachment, uuid.UUID(photo_id)).source_asset_id
    assert db.get(MediaAsset, uuid.UUID(made["id"])).made_from["original"] == str(source)

    post = make_post(db, user)
    key = f"{user.id}/{post.id}/own.png"
    body = picture("orange")
    r2.put_object(Bucket=BUCKET, Key=key, Body=body)
    media = make_post_media(db, post, r2_key=key, mime_type="image/png", file_size=len(body))
    db.commit()
    made = put(media.id, background="preset:paper")
    db.refresh(media)
    assert db.get(MediaAsset, uuid.UUID(made["id"])).made_from["original"] == str(media.asset_id)


# On a post ------------------------------------------------------------------------------------------


def _attached(db, post, asset, **kw) -> PostMedia:
    media = make_post_media(db, post, asset_id=asset.id, r2_key=asset.r2_key, file_size=asset.file_size,
                            mime_type=asset.mime_type, **kw)
    db.commit()
    return media


def _save(client, headers, post, status=200, **body):
    resp = client.put(f"/api/posts/{post.id}", headers=headers, json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def test_a_save_puts_the_framed_picture_in_the_attachments_place(client, db, user, as_user, put, shot):
    post = make_thread_post(db, user, parts=["one", "two"])
    segment = post.segments[0]
    media = _attached(db, post, shot, segment_id=segment.id, alt_text="kept")
    made = put(media.id, background="preset:dusk")
    db.refresh(media)
    assert media.asset_id == shot.id  # nothing on the post changes before its Save
    _save(client, as_user, post, media_swaps=[{"media_id": str(media.id), "asset_id": made["id"]}])
    db.refresh(media)
    assert (str(media.asset_id), media.public_url) == (made["id"], made["url"])
    assert (media.width, media.height, media.mime_type) == (made["width"], made["height"], "image/jpeg")
    assert (media.segment_id, media.alt_text) == (segment.id, "kept")
    assert db.query(PostMedia).filter(PostMedia.post_id == post.id).count() == 1


def test_a_chat_card_changes_the_picture_at_once(raw_client, db, user, shot):
    post = make_post(db, user, content="one")
    media = _attached(db, post, shot, alt_text="kept")
    made = service.put_on_background(db, user, media.id, {"background": "preset:aurora"}).asset
    url = f"/api/posts/{post.id}/media/{media.id}/picture"
    other = make_post(db, user, content="two")
    wrong = raw_client.put(url.replace(str(post.id), str(other.id)), json={"asset_id": str(made.id)}, headers=auth_headers(user))
    assert (wrong.status_code, wrong.json()["code"]) == (409, "media_swap_gone")
    resp = raw_client.put(url, json={"asset_id": str(made.id)}, headers=auth_headers(user))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["id"], body["asset_id"], body["public_url"], body["alt_text"]) == (
        str(media.id), str(made.id), made.public_url, "kept")
    post.status = "published"
    db.commit()
    sent = raw_client.put(url, json={"asset_id": str(shot.id)}, headers=auth_headers(user))
    assert sent.status_code == 409


def test_the_same_save_places_a_picture_on_a_new_part_and_frames_it(raw_client, db, user, shot):
    # A picture just added to a new second part is placed by the very save that carries its background.
    post = make_post(db, user, content="one")
    first, second = _attached(db, post, shot), _attached(db, post, shot, position=1)
    made = service.put_on_background(db, user, second.id, {"background": "preset:dusk"}).asset
    _save(raw_client, auth_headers(user), post,
          parts=[{"content": "one", "media_ids": [str(first.id)]}, {"content": "two", "media_ids": [str(second.id)]}],
          media_swaps=[{"media_id": str(second.id), "asset_id": str(made.id)}])
    db.expire_all()
    parts = {s.position: s.id for s in db.get(type(post), post.id).segments}
    saved = db.get(PostMedia, second.id)
    assert saved.segment_id is not None and saved.segment_id in parts.values()
    assert saved.asset_id == made.id
    assert (db.get(PostMedia, first.id).segment_id, db.get(PostMedia, first.id).asset_id) == (None, shot.id)


def test_a_refused_save_changes_nothing(raw_client, db, user, shot):
    # The route's own session, closed on the refusal (the ``client`` fixture shares the test's).
    as_user = auth_headers(user)
    post = make_post(db, user, content="before")
    media = _attached(db, post, shot)
    made = {"id": str(service.put_on_background(db, user, media.id, {"background": "preset:dusk"}).asset.id)}
    swap = {"media_id": str(media.id), "asset_id": made["id"]}
    gone = _save(raw_client, as_user, post, 409, content="after", media_swaps=[
        swap, {"media_id": str(uuid.uuid4()), "asset_id": made["id"]}])
    assert gone["code"] == "media_swap_gone"
    _save(raw_client, as_user, post, 409, media_swaps=[swap], expect_edit_version="stale")
    post.status = "published"
    db.commit()
    _save(raw_client, as_user, post, 409, media_swaps=[swap])
    db.expire_all()
    assert db.get(type(post), post.id).content == "before"
    assert db.get(PostMedia, media.id).asset_id == shot.id


def test_an_approved_copy_is_released_when_only_its_picture_changed(client, db, user, as_user, put, shot):
    """The attachment keeps its id, so the delivery's stored parts look the same: the changed file
    must still count as a changed copy, else the picture approved earlier would go out as approved."""
    connection = make_threads_connection(db, user)
    post = make_post(db, user, status="scheduled", social_connection_id=connection.id)
    media = _attached(db, post, shot)
    row = make_scheduled_post(db, user, post, connection)
    from app.services.post_plan import effective_delivery_plan, plan_to_snapshot

    row.resolved_parts = plan_to_snapshot(effective_delivery_plan(db, post, connection))
    row.confirmed_settings = {"approved": True}
    db.commit()
    _save(client, as_user, post, content=post.content)
    db.refresh(row)
    assert row.resolved_parts  # an unchanged save keeps it
    made = put(media.id, background="preset:dusk")
    _save(client, as_user, post, media_swaps=[{"media_id": str(media.id), "asset_id": made["id"]}])
    db.refresh(row)
    assert row.resolved_parts is None and row.status == "pending"


def test_a_post_being_published_is_not_touched(client, db, user, as_user, put, shot):
    connection = make_threads_connection(db, user)
    post = make_post(db, user, social_connection_id=connection.id)
    media = _attached(db, post, shot)
    make_publish_task(db, user, post=post, connection=connection, platform="threads")
    db.commit()
    made = put(media.id, background="preset:dusk")
    _save(client, as_user, post, 409, media_swaps=[{"media_id": str(media.id), "asset_id": made["id"]}])
    db.refresh(media)
    assert media.asset_id == shot.id


def test_it_is_committed(raw_client, db, user, r2, shot):
    from app.database import SessionLocal

    headers = auth_headers(user)
    made = raw_client.post("/api/media-library/backdrop", headers=headers,
                           json={"image_id": str(shot.id), "background": "preset:dusk"}).json()
    post = make_post(db, user)
    media = _attached(db, post, shot)
    resp = raw_client.put(f"/api/posts/{post.id}", headers=headers, json={
        "media_swaps": [{"media_id": str(media.id), "asset_id": made["id"]}]})
    assert resp.status_code == 200, resp.text
    with SessionLocal() as fresh:
        assert str(fresh.get(PostMedia, media.id).asset_id) == made["id"]
        assert service.recipe_of(fresh.get(MediaAsset, uuid.UUID(made["id"])))["original"] == str(shot.id)


def test_the_ready_made_backgrounds_are_public(client):
    resp = client.get("/api/media-library/backdrop-presets/dusk.jpg")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/jpeg"
    assert "public" in resp.headers["cache-control"]
    assert client.get("/api/media-library/backdrop-presets/nope.jpg").status_code == 404


# In Studio ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("with_parts", [False, True])
def test_a_studio_cards_save_carries_the_picture_too(
    client, db, user, as_user, fake_adk, fake_redis, put, shot, saved, with_parts,
):
    shadow = make_post(db, user, content="one", status="session_shadow")
    draft = make_post(db, user, content="one") if saved else None
    media = _attached(db, draft or shadow, shot)
    card = make_session_post(post="one", db_post_id=str(shadow.id),
                             **({"saved_draft_id": str(draft.id)} if saved else {}))
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], selected_post_id=card["id"]))
    made = put(media.id, background="preset:dusk")
    parts = {"parts": [{"content": "one", "media_ids": [str(media.id)]}]} if with_parts else {"post": "one"}
    resp = client.put(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user, json={
        **parts, "media_swaps": [{"media_id": str(media.id), "asset_id": made["id"]}]})
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert str(db.get(PostMedia, media.id).asset_id) == made["id"]
