"""The Studio chat list (the rail) and a chat's rename.

The Formatter's projects went with its page: the list holds chats only.
"""

import base64
import json
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from tests.factories import auth_headers, make_x_connection
from tests.factories.adk_sessions import fake_adk  # noqa: F401
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.test_adk_session_queries import adk_db  # noqa: F401

pytestmark = pytest.mark.integration


def _cursor(updated_at: str, kind: str, row_id: str) -> str:
    raw = json.dumps([updated_at, kind, row_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def test_chat_list_search_and_cursor_pagination(client, user, as_user, second_user, adk_db, fake_redis):
    base = datetime(2026, 11, 20, 12, 0)
    ids = [
        adk_db.seed(user.id, session_id=str(uuid4()), when=base + timedelta(minutes=i),
                    state={"surface": "posts", "session_name": name, "last_message": name})
        for i, name in enumerate(("Old chat", "100% organic", "Newest chat"))
    ]
    adk_db.seed(user.id, session_id=str(uuid4()), when=base + timedelta(hours=1),
                state={"surface": "assistant", "session_name": "Legacy assistant"})
    adk_db.seed(second_user.id, session_id=str(uuid4()), when=base + timedelta(hours=2),
                state={"surface": "posts", "session_name": "Someone else"})

    first = client.get("/api/studio/projects?limit=2", headers=as_user)
    assert first.status_code == 200
    assert [item["id"] for item in first.json()["projects"]] == [ids[2], ids[1]]
    assert {item["type"] for item in first.json()["projects"]} == {"ai"}
    assert first.json()["has_more"] is True

    second = client.get("/api/studio/projects", headers=as_user,
                        params={"limit": 2, "cursor": first.json()["next_cursor"]})
    assert [item["id"] for item in second.json()["projects"]] == [ids[0]]
    assert second.json()["has_more"] is False

    search = client.get("/api/studio/projects", headers=as_user, params={"search": "100%"})
    assert [item["id"] for item in search.json()["projects"]] == [ids[1]]
    assert client.get("/api/studio/projects?cursor=not-a-cursor", headers=as_user).status_code == 400

    # A cursor a client minted on a Formatter row before the page went still pages on.
    old = _cursor((base + timedelta(minutes=1, seconds=30)).isoformat(timespec="microseconds"),
                  "formatter", "00000000-0000-4000-8000-000000000000")
    paged = client.get("/api/studio/projects", headers=as_user, params={"cursor": old})
    assert paged.status_code == 200
    assert [item["id"] for item in paged.json()["projects"]] == [ids[1], ids[0]]


def test_the_formatter_routes_are_gone(client, as_user):
    assert client.post("/api/studio/formatter-projects", headers=as_user, json={"content": "x"}).status_code in (404, 405)
    assert client.get("/api/studio/formatter-projects/00000000-0000-4000-8000-000000000000",
                      headers=as_user).status_code in (404, 405)


def test_ai_project_rename_is_owner_scoped(client, fake_adk, fake_redis, user, as_user, second_user):
    session_id = fake_adk.seed(
        user.id,
        state={"session_name": "Old name", "studio_source": "idea"},
    )
    renamed = client.patch(
        f"/api/studio/ai-projects/{session_id}/title",
        headers=as_user,
        json={"title": "New name"},
    )
    assert renamed.status_code == 200
    assert renamed.json() == {"id": session_id, "type": "ai", "title": "New name"}
    assert fake_adk.raw_state(user.id, session_id)["session_name"] == "New name"
    # The chat's own read carries the stored name: its header never depends on the list's page or search.
    assert client.get(f"/api/sessions/{session_id}", headers=as_user).json()["title"] == "New name"

    foreign = client.patch(
        f"/api/studio/ai-projects/{session_id}/title",
        headers=auth_headers(second_user),
        json={"title": "Stolen"},
    )
    assert foreign.status_code == 404


def test_chat_list_shows_each_chat_accounts_main_first(client, db, user, as_user, second_user, adk_db, fake_redis):
    """The chat list shows a chat's accounts as avatars: its ``social_connection_ids``
    with the main one first; another user's connection never shows."""
    from app.services.studio_projects import _row_account_ids

    main = make_x_connection(db, user, platform_username="main", platform_display_name="Main")
    extra = make_x_connection(db, user, platform_username="extra")
    foreign = make_x_connection(db, second_user)
    sid = adk_db.seed(user.id, session_id=str(uuid4()), state={
        "surface": "posts", "session_name": "Two accounts",
        "social_connection_id": str(main.id),
        "social_connection_ids": [str(extra.id), str(main.id), str(foreign.id)],
    })
    from tests.support.assertions import count_queries

    with count_queries(db) as queries:
        listed = client.get("/api/studio/projects", headers=as_user).json()["projects"]
    # The poll reads the five shown columns, never the account mirrors or tokens.
    assert queries.matching("from social_connections") and not queries.matching("last_posts"), queries.report()
    row = next(item for item in listed if item["id"] == sid)
    assert [a["id"] for a in row["accounts"]] == [str(main.id), str(extra.id)]
    assert row["accounts"][0] == {
        "id": str(main.id), "platform": "x", "username": "main",
        "display_name": "Main", "avatar_url": main.platform_avatar_url,
    }

    # An older chat holds only its main one; a chat with no main has none.
    assert _row_account_ids({"social_connection_id": str(main.id), "social_connection_ids": None}) == [str(main.id)]
    assert _row_account_ids({"social_connection_id": None, "social_connection_ids": f'["{extra.id}"]'}) == []


def test_chat_activity_tracks_durable_media_owned_by_session_or_board_and_clears_on_finish(
    client, db, user, as_user, second_user, adk_db, fake_redis,
):
    """Image/video work outlives the turn and API process; terminal jobs remove the spinner."""
    from decimal import Decimal
    from datetime import timezone
    from app.models.image_generation import ImageGeneration
    from app.models.video_generation import VideoGeneration
    from tests.factories.posts import make_post

    post = make_post(db, user)
    board = adk_db.seed(user.id, session_id=str(uuid4()), state={"posts": [{"id": "1", "db_post_id": str(post.id)}]})
    chat = adk_db.seed(user.id, session_id=str(uuid4()), state={})
    idle = adk_db.seed(user.id, session_id=str(uuid4()), state={})
    draw = ImageGeneration(user_id=user.id, model="m", prompt="", aspect="1:1", status="running",
                           post_id=post.id, started_at=datetime.now(timezone.utc),
                           price_credits=Decimal("4"), idempotency_key=uuid4())
    clip = VideoGeneration(user_id=user.id, model="x-ai/grok-imagine-video-1.5-lite", aspect="9:16",
                           duration_s=6, resolution="720p", status="queued", target="chat", session_id=chat,
                           price_credits=Decimal("4"), idempotency_key=uuid4())
    foreign = ImageGeneration(user_id=second_user.id, model="m", prompt="", aspect="1:1", status="queued",
                              session_id=idle, price_credits=Decimal("4"), idempotency_key=uuid4())
    db.add_all([draw, clip, foreign])
    db.commit()

    def activities():
        rows = client.get("/api/studio/projects", headers=as_user).json()["projects"]
        return {r["id"]: r["activity_state"] for r in rows}

    assert activities() == {board: "processing", chat: "processing", idle: "idle"}
    # The next list is a fresh server read; no browser turn/context or Redis task key.
    fake_redis.flushall()
    assert activities()[chat] == "processing"
    clip.status, clip.error_code = "failed", "timeout"
    draw.status = "succeeded"
    db.commit()
    assert set(activities().values()) == {"idle"}

    # A worker lost during an image draw closes via the same stale policy used by its card.
    draw.status, draw.started_at = "running", datetime.now(timezone.utc) - timedelta(minutes=6)
    db.commit()
    assert activities()[board] == "idle"
    db.refresh(draw)
    assert (draw.status, draw.error_code, draw.credits_charged) == ("failed", "timeout", 0)


def test_chat_activity_keeps_regular_turns_and_video_offer_library_work(
    client, db, user, as_user, adk_db, fake_redis,
):
    from decimal import Decimal
    from app.models.video_generation import VideoGeneration

    offer = uuid4()
    sid = adk_db.seed(user.id, session_id=str(uuid4()), state={
        "_action_cards_log": [{"cards": [{"kind": "video_offer", "offer_id": str(offer)}]}],
    })
    turn = adk_db.seed(user.id, session_id=str(uuid4()), state={})
    fake_redis.sadd(f"task:user:{user.id}", turn)
    db.add(VideoGeneration(user_id=user.id, model="x-ai/grok-imagine-video-1.5-lite", aspect="1:1",
                           duration_s=1, resolution="480p", target="library", status="queued", offer_id=offer,
                           price_credits=Decimal("4"), idempotency_key=uuid4()))
    db.commit()
    rows = client.get("/api/studio/projects", headers=as_user).json()["projects"]
    assert {r["id"]: r["activity_state"] for r in rows} == {sid: "processing", turn: "processing"}
