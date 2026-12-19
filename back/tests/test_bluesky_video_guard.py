"""Bluesky's video ceiling (the lexicon's 300,000,000 bytes), enforced before the post is scheduled.

The byte check inside ``publish_to_bluesky`` only runs after the video is
downloaded from R2 at publish time, so an oversized video used to schedule
cleanly and die hours later inside the Celery task — the user just saw a failed
row. These cover the pre-flight guard on the scheduling route.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.database import SessionLocal, get_db
from app.main import app
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.bluesky.publish import MAX_VIDEO_BYTES, oversized_video_bytes
from app.utils.security import create_access_token

from tests.factories.credits import make_credit_purchase

TEST_EMAIL = "bsky-video-test@example.com"
TEST_HANDLE = "test_bsky_video_user"


@pytest.fixture()
def test_user(db: Session) -> User:
    """A funded free account, because scheduling meters publish credits.

    Post-sunset (2026-08) everyone is on Free and always ACTIVE, but
    ``require_publish_credits`` runs on the scheduling route before anything
    ships — a hand-built user has no welcome grant, so an empty ledger would
    trip the credit gate before the Bluesky video rule these tests are about.
    One bought pack keeps the subject isolated to the video ceiling.
    """
    now = datetime.now(timezone.utc)
    user = User(
        id=uuid.uuid4(),
        email=TEST_EMAIL,
        name="Bsky Video Test",
        password_hash="unused",
        status="active",
        is_email_verified=True,
        plan="free",
        plan_source="system",
        plan_started_at=now - timedelta(days=3),
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()
    make_credit_purchase(db, user)
    return user


@pytest.fixture()
def test_post(db: Session, test_user: User) -> Post:
    post = Post(
        id=uuid.uuid4(),
        user_id=test_user.id,
        content="bsky video guard post",
        status="draft",
    )
    db.add(post)
    db.flush()
    return post


def _make_conn(db: Session, user: User, platform: str) -> SocialConnection:
    conn = SocialConnection(
        id=uuid.uuid4(),
        user_id=user.id,
        platform=platform,
        platform_username=TEST_HANDLE,
        access_token="fake-token",
        # Publishable rows: X on OAuth 2.0 and runway past every refresh window,
        # or the schedule's token check refuses them before the guard.
        auth_version="oauth2" if platform == "x" else None,
        token_expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    )
    db.add(conn)
    db.flush()
    return conn


def _attach_video(db: Session, post: Post, user: User, size: int) -> PostMedia:
    m = PostMedia(
        id=uuid.uuid4(),
        post_id=post.id,
        user_id=user.id,
        r2_key=f"test/{uuid.uuid4()}.mp4",
        public_url="https://example.invalid/v.mp4",
        media_type="video",
        mime_type="video/mp4",
        file_size=size,
        file_name="v.mp4",
        status="uploaded",
        position=0,
    )
    db.add(m)
    db.flush()
    return m


def _schedule(client: TestClient, token: str, post: Post, conn: SocialConnection):
    return client.post(
        "/api/v1/scheduled-posts/",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "post_id": str(post.id),
            "entries": [
                {
                    "social_connection_id": str(conn.id),
                    "scheduled_at": (
                        datetime.now(timezone.utc) + timedelta(hours=1)
                    ).isoformat(),
                }
            ],
        },
    )


class TestOversizedVideoHelper:
    def test_returns_none_when_under_limit(
        self, db: Session, test_user: User, test_post: Post
    ):
        _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES - 1)
        assert oversized_video_bytes(db, test_post.id) is None

    def test_returns_size_when_over_limit(
        self, db: Session, test_user: User, test_post: Post
    ):
        _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES + 1)
        assert oversized_video_bytes(db, test_post.id) == MAX_VIDEO_BYTES + 1

    def test_ignores_images_of_any_size(
        self, db: Session, test_user: User, test_post: Post
    ):
        """Only videos go through Bluesky's video service — a big image is
        recompressed to fit, never rejected on size."""
        m = _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES + 1)
        m.media_type = "image"
        m.mime_type = "image/jpeg"
        db.flush()
        assert oversized_video_bytes(db, test_post.id) is None


class TestScheduleRouteGuard:
    def test_blocks_oversized_video_to_bluesky(
        self, client: TestClient, db: Session, test_user: User, test_post: Post
    ):
        conn = _make_conn(db, test_user, "bluesky")
        _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES + 1)
        resp = _schedule(client, create_access_token(str(test_user.id)), test_post, conn)
        assert resp.status_code == 400
        assert "286 MB" in resp.json()["detail"]
        # Nothing was written — the user still has an unscheduled post to fix.
        assert (
            db.query(ScheduledPost).filter(ScheduledPost.post_id == test_post.id).count()
            == 0
        )

    def test_allows_oversized_video_to_other_platforms(
        self, client: TestClient, db: Session, test_user: User, test_post: Post
    ):
        """The cap is Bluesky's, not ours — X takes the same video fine."""
        conn = _make_conn(db, test_user, "x")
        _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES + 1)
        resp = _schedule(client, create_access_token(str(test_user.id)), test_post, conn)
        assert resp.status_code == 201

    def test_allows_within_limit_video_to_bluesky(
        self, client: TestClient, db: Session, test_user: User, test_post: Post
    ):
        conn = _make_conn(db, test_user, "bluesky")
        _attach_video(db, test_post, test_user, MAX_VIDEO_BYTES - 1)
        resp = _schedule(client, create_access_token(str(test_user.id)), test_post, conn)
        assert resp.status_code == 201
