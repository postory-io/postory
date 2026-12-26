"""Atomic multi-account delivery-plan API tests."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.database import SessionLocal, get_db
from app.main import app
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.utils.security import create_access_token


TEST_EMAIL = "delivery-plan-test@example.com"
USERNAME_PREFIX = "delivery_plan_test_"


@pytest.fixture()
def test_user(db: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=TEST_EMAIL,
        name="Delivery Plan Test User",
        password_hash="unused",
        is_admin=True,
        status="active",
        is_email_verified=True,
        # The billing window starts here and the rows take the database's now(): an account made
        # "now" falls after its own rows when this process's clock is a few ms ahead (a host run).
        created_at=datetime.now(timezone.utc) - timedelta(days=1),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.flush()
    return user

@pytest.fixture()
def user_token(test_user: User) -> str:
    return create_access_token(str(test_user.id))

@pytest.fixture()
def test_post(db: Session, test_user: User) -> Post:
    post = Post(
        id=uuid.uuid4(),
        user_id=test_user.id,
        content="delivery plan content",
        status="scheduled",
    )
    db.add(post)
    db.flush()
    return post


@pytest.fixture()
def connections(db: Session, test_user: User) -> list[SocialConnection]:
    rows = [
        SocialConnection(
            id=uuid.uuid4(),
            user_id=test_user.id,
            platform="threads",
            platform_username=f"{USERNAME_PREFIX}{index}",
            access_token="fake-token",
        )
        for index in range(4)
    ]
    db.add_all(rows)
    db.commit()
    return rows


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _future(hours: int) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def _row(
    db: Session,
    user: User,
    post: Post,
    connection: SocialConnection,
    *,
    scheduled_at: datetime,
    status: str = "pending",
    mode: str = "auto",
) -> ScheduledPost:
    row = ScheduledPost(
        post_id=post.id,
        social_connection_id=connection.id,
        user_id=user.id,
        scheduled_at=scheduled_at,
        status=status,
        mode=mode,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class TestAtomicDeliveryPlan:
    def test_add_update_remove_commit_as_one_mixed_mode_plan(
        self, client, db, user_token, test_user, test_post, connections
    ):
        updated = _row(
            db, test_user, test_post, connections[0], scheduled_at=_future(2)
        )
        removed = _row(
            db,
            test_user,
            test_post,
            connections[1],
            scheduled_at=_future(3),
            status="failed",
            mode="reminder",
        )
        new_time = _future(6)
        update_time = _future(5)

        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[2].id),
                    "scheduled_at": new_time.isoformat(),
                    "mode": "auto",
                }],
                "update": [{
                    "scheduled_post_id": str(updated.id),
                    "scheduled_at": update_time.isoformat(),
                    "mode": "reminder",
                }],
                "remove_ids": [str(removed.id)],
                "source": "manual",
            },
        )

        assert response.status_code == 200
        assert response.json()["removed_ids"] == [str(removed.id)]
        db.expire_all()
        assert db.get(ScheduledPost, removed.id) is None
        changed = db.get(ScheduledPost, updated.id)
        assert changed.mode == "reminder"
        assert changed.scheduled_at == update_time
        created = db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[2].id,
        ).one()
        assert created.mode == "auto"
        assert created.scheduled_at == new_time

    def test_invalid_active_removal_rolls_back_other_changes(
        self, client, db, user_token, test_user, test_post, connections
    ):
        changed = _row(
            db, test_user, test_post, connections[0], scheduled_at=_future(2)
        )
        publishing = _row(
            db,
            test_user,
            test_post,
            connections[1],
            scheduled_at=_future(3),
            status="publishing",
        )
        original_time = changed.scheduled_at

        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[2].id),
                    "scheduled_at": _future(7).isoformat(),
                    "mode": "auto",
                }],
                "update": [{
                    "scheduled_post_id": str(changed.id),
                    "scheduled_at": _future(6).isoformat(),
                }],
                "remove_ids": [str(publishing.id)],
            },
        )

        assert response.status_code == 409
        assert "already publishing" in response.json()["detail"]
        db.expire_all()
        assert db.get(ScheduledPost, changed.id).scheduled_at == original_time
        assert db.get(ScheduledPost, publishing.id).status == "publishing"
        assert db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[2].id,
        ).count() == 0

    def test_duplicate_active_destination_rejects_whole_plan(
        self, client, db, user_token, test_user, test_post, connections
    ):
        existing = _row(
            db,
            test_user,
            test_post,
            connections[0],
            scheduled_at=_future(2),
            mode="reminder",
        )

        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[0].id),
                    "scheduled_at": _future(5).isoformat(),
                    "mode": "auto",
                }],
                "update": [{
                    "scheduled_post_id": str(existing.id),
                    "scheduled_at": _future(4).isoformat(),
                }],
                "remove_ids": [],
            },
        )

        assert response.status_code == 409
        assert "another active delivery" in response.json()["detail"]
        db.expire_all()
        assert db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[0].id,
        ).count() == 1

    def test_cannot_mutate_a_row_from_another_post(
        self, client, db, user_token, test_user, test_post, connections
    ):
        other_post = Post(
            id=uuid.uuid4(),
            user_id=test_user.id,
            content="delivery plan other content",
            status="scheduled",
        )
        db.add(other_post)
        db.commit()
        foreign_row = _row(
            db, test_user, other_post, connections[0], scheduled_at=_future(2)
        )

        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [],
                "update": [{
                    "scheduled_post_id": str(foreign_row.id),
                    "mode": "reminder",
                }],
                "remove_ids": [],
            },
        )

        assert response.status_code == 404
        db.expire_all()
        assert db.get(ScheduledPost, foreign_row.id).mode == "auto"

    def test_plan_limit_failure_does_not_partially_update_existing_row(
        self,
        client,
        db,
        user_token,
        test_user,
        test_post,
        connections,
        monkeypatch,
    ):
        existing = _row(
            db, test_user, test_post, connections[0], scheduled_at=_future(2)
        )

        def reject_limit(*_args, **_kwargs):
            raise HTTPException(status_code=429, detail="test plan limit")

        monkeypatch.setattr(
            "app.services.scheduled_delivery_plan.check_scheduled_posts_limit",
            reject_limit,
        )
        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[1].id),
                    "scheduled_at": _future(5).isoformat(),
                    "mode": "reminder",
                }],
                "update": [{
                    "scheduled_post_id": str(existing.id),
                    "mode": "reminder",
                }],
                "remove_ids": [],
            },
        )

        assert response.status_code == 429
        db.expire_all()
        assert db.get(ScheduledPost, existing.id).mode == "auto"
        assert db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[1].id,
        ).count() == 0

    def test_database_failure_after_mutations_rolls_back_the_entire_plan(
        self,
        client,
        db,
        user_token,
        test_user,
        test_post,
        connections,
        monkeypatch,
    ):
        existing = _row(
            db, test_user, test_post, connections[0], scheduled_at=_future(2)
        )
        original_time = existing.scheduled_at

        def fail_commit():
            # The service has already assigned the update and inserted the new
            # row by this point. Force the failure at the transaction boundary.
            db.flush()
            raise RuntimeError("injected commit failure")

        # The shared `client` fixture already overrides get_db to yield this same
        # session, and it is constructed WITHOUT the lifespan context manager —
        # `with TestClient(app)` here would re-point the live dev Telegram webhook.
        monkeypatch.setattr(db, "commit", fail_commit)
        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[1].id),
                    "scheduled_at": _future(5).isoformat(),
                    "mode": "reminder",
                }],
                "update": [{
                    "scheduled_post_id": str(existing.id),
                    "scheduled_at": _future(6).isoformat(),
                    "mode": "reminder",
                }],
                "remove_ids": [],
            },
        )

        assert response.status_code == 500
        db.expire_all()
        unchanged = db.get(ScheduledPost, existing.id)
        assert unchanged.scheduled_at == original_time
        assert unchanged.mode == "auto"
        assert db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[1].id,
        ).count() == 0

    def test_replacing_failed_row_does_not_consume_an_extra_plan_slot(
        self,
        client,
        db,
        user_token,
        test_user,
        test_post,
        connections,
        monkeypatch,
    ):
        failed = _row(
            db,
            test_user,
            test_post,
            connections[0],
            scheduled_at=_future(2),
            status="failed",
        )

        def unexpected_limit_check(*_args, **_kwargs):
            raise AssertionError("A one-for-one replacement has no net addition")

        monkeypatch.setattr(
            "app.services.scheduled_delivery_plan.check_scheduled_posts_limit",
            unexpected_limit_check,
        )
        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [{
                    "social_connection_id": str(connections[1].id),
                    "scheduled_at": _future(5).isoformat(),
                    "mode": "reminder",
                }],
                "update": [],
                "remove_ids": [str(failed.id)],
            },
        )

        assert response.status_code == 200
        db.expire_all()
        assert db.get(ScheduledPost, failed.id) is None
        replacement = db.query(ScheduledPost).filter(
            ScheduledPost.post_id == test_post.id,
            ScheduledPost.social_connection_id == connections[1].id,
        ).one()
        assert replacement.mode == "reminder"

    def test_rescheduling_cancelled_row_revives_it_and_checks_allowance(
        self,
        client,
        db,
        user_token,
        test_user,
        test_post,
        connections,
        monkeypatch,
    ):
        cancelled = _row(
            db,
            test_user,
            test_post,
            connections[0],
            scheduled_at=_future(2),
            status="cancelled",
            mode="reminder",
        )
        checked: list[int] = []
        monkeypatch.setattr(
            "app.services.scheduled_delivery_plan.check_scheduled_posts_limit",
            lambda _db, _user, adding: checked.append(adding),
        )

        response = client.put(
            f"/api/v1/scheduled-posts/plans/{test_post.id}",
            headers=_headers(user_token),
            json={
                "create": [],
                "update": [{
                    "scheduled_post_id": str(cancelled.id),
                    "scheduled_at": _future(8).isoformat(),
                }],
                "remove_ids": [],
            },
        )

        assert response.status_code == 200
        assert checked == [1]
        db.expire_all()
        assert db.get(ScheduledPost, cancelled.id).status == "pending"


def test_the_plan_validates_the_first_comment_the_delivery_sends(
    client, db, user_token, test_post, connections
):
    """The plan checks every part the delivery sends — the
    first comment too — as ``schedule_post`` and the publisher do. A comment
    Threads cannot take is refused here, not at send time."""
    test_post.first_comment = "x" * 501  # Threads takes 500 characters
    db.commit()

    response = client.put(
        f"/api/v1/scheduled-posts/plans/{test_post.id}",
        headers=_headers(user_token),
        json={
            "create": [{
                "social_connection_id": str(connections[0].id),
                "scheduled_at": _future(5).isoformat(),
                "mode": "reminder",
            }],
            "update": [],
            "remove_ids": [],
        },
    )

    assert response.status_code == 400, response.text
    # The comment is named as the comment, never as "part 2".
    assert response.json()["detail"] == "Threads text exceeds 500 characters in the first comment"
    db.expire_all()
    assert db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).count() == 0
