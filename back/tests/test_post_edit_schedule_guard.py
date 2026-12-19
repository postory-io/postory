"""An edit cannot make a queued delivery undeliverable.

A post with a ``pending`` schedule row is re-validated against each queued
account on save, with the validator the schedule call ran; a draft with no
pending row stays freely editable. A refusal is not committed: the request's
session closes with a rollback (the test client shares one session across
requests, so the unsaved state is not asserted here — the dev-stack run is).
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.user import User

from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)

FREE_DETAIL = (
    "X text exceeds 280 characters in part {n}: only X Premium accounts post "
    "longer text (reconnect the account if it has Premium now)"
)


@pytest.fixture()
def user(db: Session) -> User:
    owner = make_user(db, name="Edit Guard")
    make_credit_purchase(db, owner, credits=100)
    return owner


def _scheduled(db: Session, user: User, *, subscription_type: str | None):
    conn = make_x_connection(db, user, subscription_type=subscription_type)
    post = make_post(
        db, user, content="short", status="scheduled", social_connection_id=conn.id
    )
    make_scheduled_post(db, user, post, conn)
    db.commit()
    return post


def test_over_280_edit_of_a_free_x_scheduled_post_is_refused(
    client, db: Session, user: User
):
    post = _scheduled(db, user, subscription_type="None")

    resp = client.put(
        f"/api/posts/{post.id}", headers=auth_headers(user), json={"content": "a" * 399}
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == FREE_DETAIL.format(n=1)


def test_over_280_thread_part_of_a_free_x_scheduled_post_is_refused(
    client, db: Session, user: User
):
    post = _scheduled(db, user, subscription_type="None")

    resp = client.put(
        f"/api/posts/{post.id}",
        headers=auth_headers(user),
        json={"parts": [{"content": "Hook"}, {"content": "b" * 300}]},
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == FREE_DETAIL.format(n=2)


def test_within_limit_edit_of_a_scheduled_post_saves(client, db: Session, user: User):
    post = _scheduled(db, user, subscription_type="None")

    resp = client.put(
        f"/api/posts/{post.id}", headers=auth_headers(user), json={"content": "a" * 280}
    )

    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("subscription_type", [None, "Premium"])
def test_long_edit_saves_for_a_paid_or_unread_x_account(
    client, db: Session, user: User, subscription_type
):
    post = _scheduled(db, user, subscription_type=subscription_type)

    resp = client.put(
        f"/api/posts/{post.id}", headers=auth_headers(user), json={"content": "a" * 399}
    )

    assert resp.status_code == 200, resp.text


def test_draft_without_a_pending_row_holds_over_limit_text(
    client, db: Session, user: User
):
    conn = make_x_connection(db, user, subscription_type="None")
    post = make_post(db, user, content="short", social_connection_id=conn.id)
    # A delivery that already went out queues nothing.
    make_scheduled_post(db, user, post, conn, status="published")
    db.commit()

    resp = client.put(
        f"/api/posts/{post.id}", headers=auth_headers(user), json={"content": "a" * 399}
    )

    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(Post, post.id).content == "a" * 399
