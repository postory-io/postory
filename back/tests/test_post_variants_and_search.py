"""Per-account versions the composer can still save, and a search that finds them.

A1-9  an override id whose account is gone is dropped silently (a disconnect used
      to make every later save of that post 400 "One or more variant accounts are
      unavailable", so the post could not be saved, scheduled or published at
      all) — while an id belonging to somebody else's account stays a 400.
A1-10 ``q`` searches what the user can read on the card: the per-account versions
      and thread parts 2..N, not just Post.content.
A1-8  the Scheduled tab filtered by account matches posts with a delivery row for
      it, not only posts whose (unrelated) primary account it is.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User

from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_post,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_user,
)


@pytest.fixture()
def owner(db: Session) -> User:
    user = make_user(db, name="Variant Owner")
    make_credit_purchase(db, user, credits=100)
    return user


def _ids(resp) -> set[str]:
    return {post["id"] for post in resp.json()["posts"]}


# ─── A1-9 ────────────────────────────────────────────────────────────────────


def test_save_drops_an_override_whose_account_is_gone(client, db: Session, owner: User):
    conn = make_threads_connection(db, owner)
    dead_id = uuid.uuid4()  # a connection that no longer exists anywhere
    post = make_post(
        db,
        owner,
        status="draft",
        content="shared copy",
        per_connection_settings={
            str(conn.id): {"content_override": "threads copy"},
            str(dead_id): {"content_override": "copy for a disconnected account"},
        },
    )
    db.commit()

    resp = client.put(
        f"/api/posts/{post.id}",
        headers=auth_headers(owner),
        json={
            "content": "shared copy v2",
            "connection_content_overrides": {
                str(conn.id): "threads copy",
                str(dead_id): "copy for a disconnected account",
            },
        },
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    stored = db.get(Post, post.id).per_connection_settings or {}
    # The live account keeps its version; the dead key is gone for good.
    assert str(conn.id) in stored
    assert str(dead_id) not in stored


def test_save_still_refuses_another_users_account(client, db: Session, owner: User):
    """A live connection that belongs to somebody else is a tenant boundary, not
    a disconnected account."""
    stranger = make_user(db, name="Someone Else")
    theirs = make_threads_connection(db, stranger)
    post = make_post(db, owner, status="draft", content="shared copy")
    db.commit()

    resp = client.put(
        f"/api/posts/{post.id}",
        headers=auth_headers(owner),
        json={
            "connection_content_overrides": {str(theirs.id): "not mine to write"},
        },
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "One or more variant accounts are unavailable"
    db.expire_all()
    assert not (db.get(Post, post.id).per_connection_settings or {})


def test_create_drops_an_override_whose_account_is_gone(
    client, db: Session, owner: User
):
    conn = make_threads_connection(db, owner)
    dead_id = uuid.uuid4()

    resp = client.post(
        "/api/posts",
        headers=auth_headers(owner),
        json={
            "content": "brand new",
            "connection_content_overrides": {
                str(conn.id): "threads flavour",
                str(dead_id): "gone",
            },
        },
    )

    assert resp.status_code == 201, resp.text
    stored = resp.json().get("per_connection_settings") or {}
    assert str(dead_id) not in stored


# ─── A1-10 ───────────────────────────────────────────────────────────────────


def test_search_matches_account_versions_and_thread_parts(
    client, db: Session, owner: User
):
    conn = make_threads_connection(db, owner)
    variant = make_post(
        db,
        owner,
        status="draft",
        content="nothing to see",
        per_connection_settings={
            str(conn.id): {"content_override": "a narwhal writes threads"}
        },
    )
    threaded = make_post(db, owner, status="draft", content="part one")
    make_post_segment(db, threaded, content="a narwhal appears in part two", position=1)
    unrelated = make_post(db, owner, status="draft", content="something else")
    db.commit()

    resp = client.get("/api/posts?q=narwhal", headers=auth_headers(owner))

    assert resp.status_code == 200, resp.text
    found = _ids(resp)
    assert str(variant.id) in found
    assert str(threaded.id) in found
    assert str(unrelated.id) not in found


def test_search_does_not_match_the_variant_field_names(
    client, db: Session, owner: User
):
    """Only the override VALUES are searched. A `::text` match on the whole JSONB
    document would return every post that has any per-account version."""
    conn = make_threads_connection(db, owner)
    post = make_post(
        db,
        owner,
        status="draft",
        content="plain copy",
        per_connection_settings={str(conn.id): {"content_override": "plain copy"}},
    )
    db.commit()

    resp = client.get("/api/posts?q=content_override", headers=auth_headers(owner))

    assert resp.status_code == 200, resp.text
    assert str(post.id) not in _ids(resp)


# ─── A1-8 ────────────────────────────────────────────────────────────────────


def test_scheduled_tab_filtered_by_account_sees_delivery_rows(
    client, db: Session, owner: User
):
    """Scheduling never touches Post.social_connection_id, so filtering the
    Scheduled tab on the "primary" account alone hid every multi-account post
    whose primary was another account — badge N, "Nothing scheduled"."""
    target = make_threads_connection(db, owner)
    other = make_threads_connection(db, owner)
    primary = make_post(
        db, owner, status="scheduled", social_connection_id=target.id
    )
    make_scheduled_post(db, owner, primary, target, status="pending")
    delivered_only = make_post(
        db, owner, status="scheduled", social_connection_id=other.id
    )
    make_scheduled_post(db, owner, delivered_only, target, status="pending")
    elsewhere = make_post(
        db, owner, status="scheduled", social_connection_id=other.id
    )
    make_scheduled_post(db, owner, elsewhere, other, status="pending")
    db.commit()

    resp = client.get(
        f"/api/posts?status=scheduled&connection_id={target.id}",
        headers=auth_headers(owner),
    )

    assert resp.status_code == 200, resp.text
    found = _ids(resp)
    assert {str(primary.id), str(delivered_only.id)} <= found
    assert str(elsewhere.id) not in found


def test_draft_tab_filtered_by_account_still_matches_only_the_primary(
    client, db: Session, owner: User
):
    """Other tabs are unchanged: a draft has no deliveries to reason about."""
    target = make_threads_connection(db, owner)
    other = make_threads_connection(db, owner)
    mine = make_post(db, owner, status="draft", social_connection_id=target.id)
    theirs = make_post(db, owner, status="draft", social_connection_id=other.id)
    db.commit()

    resp = client.get(
        f"/api/posts?status=draft&connection_id={target.id}",
        headers=auth_headers(owner),
    )

    assert resp.status_code == 200, resp.text
    found = _ids(resp)
    assert str(mine.id) in found
    assert str(theirs.id) not in found


def test_scheduled_tab_none_filter_keeps_primaryless_posts(
    client, db: Session, owner: User
):
    """The frozen "none" wire value still means "no primary account"."""
    conn = make_threads_connection(db, owner)
    orphan = make_post(db, owner, status="scheduled", social_connection_id=None)
    make_scheduled_post(db, owner, orphan, conn, status="pending")
    owned = make_post(db, owner, status="scheduled", social_connection_id=conn.id)
    make_scheduled_post(db, owner, owned, conn, status="pending")
    db.commit()

    resp = client.get(
        "/api/posts?status=scheduled&connection_id=none", headers=auth_headers(owner)
    )

    assert resp.status_code == 200, resp.text
    found = _ids(resp)
    assert str(orphan.id) in found
    assert str(owned.id) not in found


# ───: an emptied Instagram/Facebook caption ───────────────────


def test_save_keeps_an_emptied_instagram_caption_and_an_emptied_threads_tab_inherits(
    client, db: Session, owner: User
):
    """The composer sends an emptied Instagram tab's caption as ``""``: it is that
    account's own blank caption, never the shared text; on Threads (not caption-optional)
    a blank still inherits,
    and null clears the Instagram one back to the shared text."""
    from app.services.post_variants import effective_post_parts

    from tests.factories import make_connection

    ig = make_connection(db, owner, platform="instagram")
    th = make_connection(db, owner, platform="threads")
    post = make_post(db, owner, status="draft", content="hello", social_connection_id=th.id)
    db.commit()

    resp = client.put(
        f"/api/posts/{post.id}",
        headers=auth_headers(owner),
        json={"connection_content_overrides": {str(ig.id): "", str(th.id): "  "}},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    saved = db.get(Post, post.id)
    assert (saved.per_connection_settings or {}).get(str(ig.id)) == {"content_override": ""}
    assert "content_override" not in ((saved.per_connection_settings or {}).get(str(th.id)) or {})
    assert effective_post_parts(saved, ig.id) == [""]
    assert effective_post_parts(saved, th.id) == ["hello"]

    resp = client.put(
        f"/api/posts/{post.id}",
        headers=auth_headers(owner),
        json={"connection_content_overrides": {str(ig.id): None}},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert effective_post_parts(db.get(Post, post.id), ig.id) == ["hello"]
