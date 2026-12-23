"""Integration tests for the presigned-upload entry point.

`POST /api/posts/{post_id}/media/upload` hands a client a presigned R2 write URL
purely on the strength of client-declared size + MIME. That makes this route the
plan-limit boundary (video size) and the first tenant-isolation gate. Every reject
here must leave *zero* `post_media` rows so a rejected upload is truly all-or-nothing.

Uses the moto-backed `r2` fixture: the real `r2_storage` seam runs against an
in-memory bucket, so a presigned URL is genuinely signed and object state is real.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.post_media import PostMedia
from app.plans import PlanTier, get_plan
from tests.factories import auth_headers, make_post, make_post_media, make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration

TWO_MB = 2 * 1024 * 1024
EIGHT_MB = 8 * 1024 * 1024
HUNDRED_MB = 100 * 1024 * 1024
GB = 1024 * 1024 * 1024
#: The one video cap post-sunset (Free is the only tier), derived from the
#: catalog so a cap change moves the boundary tests with it.
VIDEO_CAP = get_plan(PlanTier.FREE.value).max_video_bytes


def _upload_url(post_id) -> str:
    return f"/api/posts/{post_id}/media/upload"


def _body(*, file_name="photo.jpg", mime_type="image/jpeg", file_size=TWO_MB) -> dict:
    return {"file_name": file_name, "mime_type": mime_type, "file_size": file_size}


def _rows(db, post) -> list[PostMedia]:
    return db.query(PostMedia).filter(PostMedia.post_id == post.id).all()


# --------------------------------------------------------------------------- #
# Happy path + positioning
# --------------------------------------------------------------------------- #
def test_upload_creates_pending_row_and_returns_presigned_url(client, db, user, as_user, r2):
    """The row is born `pending` at position 0 with a server-minted key, and the
    response carries a genuinely-signed URL — the whole contract the FE depends on."""
    post = make_post(db, user, status="draft")

    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)

    assert resp.status_code == 200, resp.text
    payload = resp.json()
    rows = _rows(db, post)
    assert len(rows) == 1
    media = rows[0]
    assert media.status == "pending"
    assert media.position == 0
    assert media.media_type == "image"
    # The swept staging prefix: a PUT replayed after confirm never lands on a lasting key.
    assert media.r2_key == f"chat-incoming/{user.id}/post-{media.id}"
    assert payload["r2_key"] == media.r2_key
    # moto signs with s3v4; assert on the parts that are ours, never the host.
    assert "X-Amz-Signature=" in payload["upload_url"]
    assert payload["public_url"].endswith(media.r2_key)


def test_studio_media_mutations_refuse_while_agent_owns_slot(
    client, db, user, as_user, r2, fake_adk, fake_redis,
):
    from app.services.task_redis import try_acquire_user_task

    post = make_post(db, user, status="session_shadow")
    media = make_post_media(db, post)
    db.commit()
    session_post = make_session_post(db_post_id=str(post.id))
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[session_post]))
    assert try_acquire_user_task(str(user.id), sid, "active-run")
    before_count = len(_rows(db, post))

    upload = client.post(
        f"{_upload_url(post.id)}?session_id={sid}", json=_body(), headers=as_user,
    )
    remove = client.delete(
        f"/api/posts/{post.id}/media/{media.id}?session_id={sid}", headers=as_user,
    )
    reorder = client.put(
        f"/api/posts/{post.id}/media/reorder?session_id={sid}",
        json={"media_ids": [str(media.id)]}, headers=as_user,
    )
    picture = client.put(
        f"/api/posts/{post.id}/media/{media.id}/picture?session_id={sid}",
        json={"asset_id": str(uuid.uuid4())}, headers=as_user,
    )

    assert [r.status_code for r in (upload, remove, reorder, picture)] == [409, 409, 409, 409]
    assert "code" not in picture.json() or picture.json()["code"] != "media_swap_gone"
    assert len(_rows(db, post)) == before_count


def test_second_upload_takes_next_position(client, db, user, as_user, r2):
    """Position is max(existing)+1 so the composer's ordering is stable."""
    post = make_post(db, user, status="draft")
    client.post(_upload_url(post.id), json=_body(), headers=as_user)

    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)

    assert resp.status_code == 200
    positions = sorted(m.position for m in _rows(db, post))
    assert positions == [0, 1]


def test_position_is_max_plus_one_never_reuses_a_freed_slot(client, db, user, as_user, r2):
    """Delete position 0, upload again → the new row is max+1, not the reused 0.
    A reused index would silently reorder a user's carousel."""
    post = make_post(db, user, status="draft")
    a = client.post(_upload_url(post.id), json=_body(), headers=as_user).json()
    client.post(_upload_url(post.id), json=_body(), headers=as_user)  # position 1
    client.delete(f"/api/posts/{post.id}/media/{a['media_id']}", headers=as_user)

    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)

    assert resp.status_code == 200
    new_id = uuid.UUID(resp.json()["media_id"])
    new_row = db.query(PostMedia).filter(PostMedia.id == new_id).one()
    assert new_row.position == 2


# --------------------------------------------------------------------------- #
# Ownership / existence / status gate
# --------------------------------------------------------------------------- #
def test_upload_to_another_users_post_is_404_and_writes_no_row(
    client, db, user, second_user, as_user, r2
):
    """cross-tenant post id → 404 and NOT a single row created. A 404 that still
    minted a presigned key would be a write-credential leak across tenants."""
    victim_post = make_post(db, second_user, status="draft")

    resp = client.post(_upload_url(victim_post.id), json=_body(), headers=as_user)

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Post not found"
    assert _rows(db, victim_post) == []


def test_upload_to_unknown_post_is_404(client, db, user, as_user, r2):
    """A random post id → 404, no row."""
    ghost = uuid.uuid4()
    resp = client.post(_upload_url(ghost), json=_body(), headers=as_user)
    assert resp.status_code == 404
    assert db.query(PostMedia).filter(PostMedia.post_id == ghost).count() == 0


def test_upload_to_published_post_is_rejected(client, db, user, as_user, r2):
    """Media may only attach to editable posts; a `published` post → 422, no row."""
    post = make_post(db, user, status="published")
    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert resp.status_code == 422
    assert "Can only upload media" in resp.json()["detail"]
    assert _rows(db, post) == []


def test_upload_to_session_shadow_post_allowed(client, db, user, as_user, r2):
    """`session_shadow` is in the allowlist even though the error copy omits it —
    "Customize with AI" attaches media to a shadow post."""
    post = make_post(db, user, status="session_shadow")
    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert resp.status_code == 200
    assert len(_rows(db, post)) == 1


def test_upload_to_archived_post_allowed(client, db, user, as_user, r2):
    """`archived` is allowed too."""
    post = make_post(db, user, status="archived")
    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert resp.status_code == 200


# --------------------------------------------------------------------------- #
# Size / MIME gate
# --------------------------------------------------------------------------- #
def test_oversized_image_is_413_and_writes_no_row(client, db, user, as_user, r2):
    """Images have a fixed 8 MB cap; one byte over → 413 and no row."""
    post = make_post(db, user, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="big.png", mime_type="image/png", file_size=EIGHT_MB + 1),
        headers=as_user,
    )
    assert resp.status_code == 413
    assert "Max 8MB for images" in resp.json()["detail"]
    assert _rows(db, post) == []


def test_unsupported_mime_is_422(client, db, user, as_user, r2):
    """`image/avif` is not on the allowlist → 422, no row."""
    post = make_post(db, user, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="x.avif", mime_type="image/avif"),
        headers=as_user,
    )
    assert resp.status_code == 422
    assert _rows(db, post) == []


# --------------------------------------------------------------------------- #
# Plan-limited video size — the live plan-bypass surface
# --------------------------------------------------------------------------- #
def test_free_plan_oversized_video_is_structured_429(client, db, user, as_user, r2):
    """One byte over the catalog's video cap → 429 with the structured body the
    limit dialog reads, and no row. This is the plan-limit boundary — post-sunset
    the Free cap is the only cap."""
    post = make_post(db, user, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="clip.mp4", mime_type="video/mp4", file_size=VIDEO_CAP + 1),
        headers=as_user,
    )
    assert resp.status_code == 429
    detail = resp.json()["detail"]
    assert detail["code"] == "video_size_limit"
    assert detail["limit"] == VIDEO_CAP
    assert "Videos must be under" in detail["upgrade_message"]
    assert _rows(db, post) == []


def test_legacy_paid_slug_allows_200mb_video(client, db, r2):
    """A legacy 'pro' row resolves to Free and shares the universal cap —
    a 200 MB video is comfortably under it → 200, row created."""
    pro = make_user(db, plan="pro")
    post = make_post(db, pro, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="clip.mp4", mime_type="video/mp4", file_size=2 * HUNDRED_MB),
        headers=auth_headers(pro),
    )
    assert resp.status_code == 200
    assert len(_rows(db, post)) == 1


def test_legacy_paid_slug_video_over_the_cap_is_429(client, db, r2):
    """The legacy slug gets no bigger cap — over the universal cap → 429."""
    pro = make_user(db, plan="pro")
    post = make_post(db, pro, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="clip.mp4", mime_type="video/mp4", file_size=2 * VIDEO_CAP),
        headers=auth_headers(pro),
    )
    assert resp.status_code == 429
    assert resp.json()["detail"]["limit"] == VIDEO_CAP


def test_admin_upload_still_obeys_the_per_file_cap(client, db, r2):
    """Storage quota bypass does not remove the maximum size of one file."""
    admin = make_user(db, is_admin=True)
    post = make_post(db, admin, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="huge.mp4", mime_type="video/mp4", file_size=5 * GB),
        headers=auth_headers(admin),
    )
    assert resp.status_code == 429
    assert resp.json()["detail"]["code"] == "video_size_limit"
    assert not _rows(db, post)


def test_absurd_declared_video_size_is_422_not_a_500_for_an_admin(client, db, r2):
    """Enforcement being off for admins means nothing bounds the declared size on the
    way to the INSERT, and `file_size` is a BigInteger — so 10**19 used to blow up as a
    psycopg2 overflow 500. The schema's type-ceiling turns it into a clean 422 without
    pre-empting any plan cap (which is why the ceiling is not a product-sized one)."""
    admin = make_user(db, is_admin=True)
    post = make_post(db, admin, status="draft")
    resp = client.post(
        _upload_url(post.id),
        json=_body(file_name="absurd.mp4", mime_type="video/mp4", file_size=10**19),
        headers=auth_headers(admin),
    )
    assert resp.status_code == 422, resp.text
    assert _rows(db, post) == []


# --------------------------------------------------------------------------- #
# Per-post ceiling
# --------------------------------------------------------------------------- #
def test_per_post_media_ceiling_at_100(client, db, user, as_user, r2):
    """The 100th active row is allowed (99 existing → 200), the 101st (100
    existing) → 422. Both sides of the `>= 100` boundary."""
    post = make_post(db, user, status="draft")
    for i in range(99):
        make_post_media(db, post, status="uploaded", position=i)

    ok = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert ok.status_code == 200  # now 100 rows

    over = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert over.status_code == 422
    assert "Maximum 100 media per post" in over.json()["detail"]


def test_removed_rows_do_not_count_toward_ceiling(client, db, user, as_user, r2):
    """The ceiling counts only `pending|uploaded`; 100 `removed` rows still
    leave room to upload."""
    post = make_post(db, user, status="draft")
    for i in range(100):
        make_post_media(db, post, status="removed", position=i)

    resp = client.post(_upload_url(post.id), json=_body(), headers=as_user)
    assert resp.status_code == 200


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
def test_upload_without_token_is_401(client, db, user, r2):
    """No Bearer → 401 and no row (auth runs before the handler)."""
    post = make_post(db, user, status="draft")
    resp = client.post(_upload_url(post.id), json=_body())
    assert resp.status_code == 401
    assert _rows(db, post) == []
