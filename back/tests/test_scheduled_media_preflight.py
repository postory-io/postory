"""Automatic schedules reject media sets platforms cannot publish intact."""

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
from app.utils.security import create_access_token

TEST_EMAIL = "scheduled-media-preflight@example.com"
HANDLE_PREFIX = "scheduled_media_preflight_"


@pytest.fixture()
def setup(db: Session):
    user = User(
        id=uuid.uuid4(),
        email=TEST_EMAIL,
        name="Scheduled Media Preflight",
        password_hash="unused",
        is_admin=True,
        status="active",
        is_email_verified=True,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.flush()

    connections = {}
    for platform in ("x", "threads", "bluesky", "linkedin"):
        connection = SocialConnection(
            id=uuid.uuid4(),
            user_id=user.id,
            platform=platform,
            platform_username=f"{HANDLE_PREFIX}{platform}",
            access_token="fake-token",
            token_status="valid",
            auth_version="oauth2" if platform == "x" else None,
            # Runway past every refresh window: the schedule's token check
            # refreshes a token that is due, as the publish path would.
            token_expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        db.add(connection)
        connections[platform] = connection
    db.flush()

    post = Post(
        id=uuid.uuid4(),
        user_id=user.id,
        content="Scheduled media preflight post",
        status="draft",
    )
    db.add(post)
    db.flush()
    return user, connections, post


def _attach(
    db: Session,
    user: User,
    post: Post,
    media_type: str,
    position: int,
) -> None:
    extension = "mp4" if media_type == "video" else "jpg"
    db.add(
        PostMedia(
            id=uuid.uuid4(),
            post_id=post.id,
            user_id=user.id,
            r2_key=f"tests/{uuid.uuid4()}.{extension}",
            public_url=f"https://example.invalid/{uuid.uuid4()}.{extension}",
            media_type=media_type,
            mime_type=f"{media_type}/{extension}",
            file_size=1024,
            file_name=f"attachment-{position}.{extension}",
            status="uploaded",
            position=position,
        )
    )
    db.flush()


def _schedule(
    client: TestClient,
    user: User,
    post: Post,
    connection: SocialConnection,
    *,
    mode: str = "auto",
):
    return client.post(
        "/api/v1/scheduled-posts/",
        headers={"Authorization": f"Bearer {create_access_token(str(user.id))}"},
        json={
            "post_id": str(post.id),
            "mode": mode,
            "entries": [
                {
                    "social_connection_id": str(connection.id),
                    "scheduled_at": (
                        datetime.now(timezone.utc) + timedelta(hours=1)
                    ).isoformat(),
                }
            ],
        },
    )


@pytest.mark.parametrize(
    ("media_types", "expected"),
    [
        (["image"] * 21, "at most 20 images"),
        (["video", "video"], "at most 1 video"),
        (["image", "video"], "not mixed media"),
    ],
)
def test_auto_schedule_rejects_x_media_that_would_be_dropped(
    client: TestClient, db: Session, setup, media_types, expected
):
    user, connections, post = setup
    for position, media_type in enumerate(media_types):
        _attach(db, user, post, media_type, position)

    response = _schedule(client, user, post, connections["x"])

    assert response.status_code == 400
    assert expected in response.json()["detail"]
    assert db.query(ScheduledPost).filter_by(post_id=post.id).count() == 0


def test_auto_schedule_rejects_bluesky_mixed_media(
    client: TestClient, db: Session, setup
):
    user, connections, post = setup
    _attach(db, user, post, "image", 0)
    _attach(db, user, post, "video", 1)

    response = _schedule(client, user, post, connections["bluesky"])

    assert response.status_code == 400
    assert "not mixed media" in response.json()["detail"]
    assert db.query(ScheduledPost).filter_by(post_id=post.id).count() == 0


def test_auto_schedule_rejects_threads_ghost_media(
    client: TestClient, db: Session, setup
):
    user, connections, post = setup
    threads = connections["threads"]
    post.social_connection_id = threads.id
    post.per_connection_settings = {str(threads.id): {"is_ghost": True}}
    _attach(db, user, post, "image", 0)

    response = _schedule(client, user, post, threads)

    assert response.status_code == 400
    assert "ghost posts are text-only" in response.json()["detail"]


def test_auto_schedule_rejects_linkedin_extra_media(
    client: TestClient, db: Session, setup
):
    # Up to 20 images or one video; a second video is refused.
    user, connections, post = setup
    _attach(db, user, post, "video", 0)
    _attach(db, user, post, "video", 1)

    response = _schedule(client, user, post, connections["linkedin"])

    assert response.status_code == 400
    assert "LinkedIn supports up to 20 images or 1 video, not mixed media" in response.json()["detail"]


def test_reminder_allows_unfinished_media_but_switch_to_auto_revalidates(
    client: TestClient, db: Session, setup
):
    user, connections, post = setup
    for position in range(21):
        _attach(db, user, post, "image", position)

    reminder = _schedule(
        client, user, post, connections["x"], mode="reminder"
    )
    assert reminder.status_code == 201, reminder.text
    scheduled_id = reminder.json()["scheduled_posts"][0]["id"]

    response = client.patch(
        f"/api/v1/scheduled-posts/{scheduled_id}",
        headers={"Authorization": f"Bearer {create_access_token(str(user.id))}"},
        json={"mode": "auto"},
    )

    assert response.status_code == 400
    assert "at most 20 images" in response.json()["detail"]
    db.expire_all()
    row = db.query(ScheduledPost).filter(ScheduledPost.id == scheduled_id).one()
    assert row.mode == "reminder"
