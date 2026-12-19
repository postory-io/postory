"""``GET /api/home/setup`` — the start page's "Get Postory ready" card.

Each flag is read from the rows that prove its step (``services/home_dashboard/setup.py``):
an X/Threads/Bluesky connection, a voice the chat agent would write in, a live
AI-app grant, a queued or published post. Real router, real DB session, rolled
back at teardown.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from app.models.element import Element
from app.models.mcp_oauth import McpOAuthGrant
from app.models.video_generation import VideoGeneration
from app.services.coded_http_error import EMAIL_NOT_VERIFIED
from app.services.x_data.voice import VOICE_MIN_POSTS
from tests.factories import (
    auth_headers,
    grant_channels,
    make_connection,
    make_post,
    make_scheduled_post,
    make_user,
    make_x_connection,
)
from tests.factories.x_archive import make_x_imported_post
from tests.support.assertions import assert_status

SETUP = "/api/home/setup"


def _get(client, user):
    resp = client.get(SETUP, headers=auth_headers(user))
    assert_status(resp, 200)
    return resp.json()


def test_a_new_account_has_every_step_open(client, db, user):
    assert _get(client, user) == {
        "account_connected": False,
        "connected_platforms": [],
        "voice_ready": False,
        "voice_connection_id": None,
        "ai_connected": False,
        "first_post": False,
        "signup_method": "email",
        "setup_client": None,
        "key_pending": False,
        "studio_scheduled": False,
        "studio_link_used": False,
        "studio_image_made": False,
        "studio_video_made": False,
        "character_made": False,
    }


def test_setup_uses_only_known_sources_and_prefers_an_explicit_choice(client, db, user):
    user.attribution = {"ft": {"path": "/integrations/n8n/"}}
    db.commit()
    assert _get(client, user)["setup_client"] == "n8n"
    for source, expected in (("mcp", "chatgpt"), ("claude-web", "claude"), ("social-media-api", "api")):
        user.signup_source = source
        db.commit()
        assert _get(client, user)["setup_client"] == expected
    user.signup_source = "other-claude"
    user.attribution = {"ft": {"path": "/other"}}
    db.commit()
    assert _get(client, user)["setup_client"] is None


def test_key_requires_a_successful_call_and_belongs_to_the_user(client, db, user, second_user):
    grant = McpOAuthGrant(user_id=user.id, client_id=str(uuid4()), kind="api_key", scopes=["postory"],
                          token_version=user.token_version or 0)
    db.add(grant)
    db.commit()
    assert _get(client, second_user)["key_pending"] is False
    body = _get(client, user)
    assert body["key_pending"] is True and body["ai_connected"] is False
    grant.revoked_at = datetime.now(timezone.utc)
    db.commit()
    assert _get(client, user)["key_pending"] is False


def test_a_connected_account_without_a_voice_points_the_voice_step_at_it(client, db, user):
    conn = make_x_connection(db, user)
    # Below the gate: the agent would not write in this voice yet.
    for i in range(VOICE_MIN_POSTS - 1):
        make_x_imported_post(db, user, conn, platform_post_id=f"p{i}")

    body = _get(client, user)

    assert body["account_connected"] is True
    assert body["voice_ready"] is False
    assert body["voice_connection_id"] == str(conn.id)


def test_the_voice_is_ready_at_the_chat_agents_own_gate(client, db, user):
    conn = make_x_connection(db, user)
    for i in range(VOICE_MIN_POSTS):
        make_x_imported_post(db, user, conn, platform_post_id=f"v{i}")

    body = _get(client, user)

    assert body["voice_ready"] is True
    assert body["voice_connection_id"] is None


def test_an_ai_app_grant_and_a_scheduled_post_finish_their_steps(client, db, user):
    db.add(McpOAuthGrant(user_id=user.id, client_id=str(uuid4()), scopes=["postory"], token_version=user.token_version or 0))
    db.flush()
    conn = make_x_connection(db, user)
    make_scheduled_post(db, user, make_post(db, user), conn)

    body = _get(client, user)

    assert body["ai_connected"] is True
    assert body["first_post"] is True


def test_a_published_post_is_a_first_post_and_a_draft_is_not(client, db, user):
    make_post(db, user, status="draft")
    assert _get(client, user)["first_post"] is False

    make_post(db, user, status="archived")
    assert _get(client, user)["first_post"] is True


def test_connected_platforms_name_each_network_once_in_the_order_first_connected(client, db, user):
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    grant_channels(db, user, 3)  # none paused: a paused channel is in no list
    make_connection(db, user, platform="threads", created_at=start)
    make_x_connection(db, user, created_at=start + timedelta(days=1))
    make_connection(db, user, platform="threads", created_at=start + timedelta(days=2))
    # Not a registered network: it counts for nothing here.
    make_connection(db, user, platform="myspace", created_at=start + timedelta(days=3))
    make_connection(db, user, platform="bluesky", created_at=start + timedelta(days=4))

    assert _get(client, user)["connected_platforms"] == ["threads", "x", "bluesky"]


def test_another_users_rows_count_for_nothing(client, db, user, second_user):
    conn = make_x_connection(db, second_user)
    make_scheduled_post(db, second_user, make_post(db, second_user), conn)

    body = _get(client, user)

    assert body["account_connected"] is False
    assert body["connected_platforms"] == []
    assert body["first_post"] is False


def test_an_unverified_email_gets_the_coded_401(client, db):
    unverified = make_user(db, is_email_verified=False)

    resp = client.get(SETUP, headers=auth_headers(unverified))

    assert_status(resp, 401)
    assert resp.json()["code"] == EMAIL_NOT_VERIFIED


def test_a_google_only_account_says_so(client, db, user):
    user.password_hash = None
    user.google_id = f"g-{uuid4().hex}"
    db.commit()

    assert _get(client, user)["signup_method"] == "google"


def test_the_studio_facts_read_what_a_chat_made(client, db, user):
    from app.models.image_generation import ImageGeneration

    conn = make_x_connection(db, user)
    web = make_post(db, user, created_via="web")
    make_scheduled_post(db, user, web, conn)
    assert _get(client, user)["studio_scheduled"] is False

    chat = make_post(db, user, created_via="chat")
    make_scheduled_post(db, user, chat, conn)
    db.add(
        ImageGeneration(
            user_id=user.id, session_id="s-1", prompt="a desk", model="m", aspect="1:1",
            status="succeeded", price_credits=1, idempotency_key=uuid4(),
        )
    )
    db.commit()

    body = _get(client, user)
    assert body["studio_scheduled"] is True
    assert body["studio_image_made"] is True


def test_video_tools_do_not_complete_the_ugc_example(client, db, user):
    for model in ("black-forest-labs/flux-video-edit", "fal-ai/bytedance-upscaler/standard"):
        db.add(VideoGeneration(
            user_id=user.id, model=model, aspect="9:16", duration_s=4, resolution="1080p",
            status="succeeded", target="library", price_credits=Decimal("5"), idempotency_key=uuid4(),
        ))
    db.commit()
    assert _get(client, user)["studio_video_made"] is False


def test_a_video_and_a_character_close_their_start_band_tiles(client, db, user):
    db.add_all([
        Element(user_id=user.id, name="Cafe", slug="cafe", category="location"),
        VideoGeneration(user_id=user.id, model="x-ai/grok-imagine-video-1.5-lite", aspect="9:16", duration_s=6,
                        resolution="720p", status="failed", error_code="provider_error", target="library",
                        price_credits=Decimal("4"), idempotency_key=uuid4()),
    ])
    db.commit()
    body = _get(client, user)
    assert (body["studio_video_made"], body["character_made"]) == (False, False)

    db.add_all([
        VideoGeneration(user_id=user.id, model="x-ai/grok-imagine-video-1.5-lite", aspect="9:16", duration_s=6,
                        resolution="720p", status="queued", target="library", price_credits=Decimal("4"),
                        idempotency_key=uuid4()),
        Element(user_id=user.id, name="Mo", slug="mo", category="character"),
    ])
    db.commit()
    body = _get(client, user)
    assert (body["studio_video_made"], body["character_made"]) == (True, True)
