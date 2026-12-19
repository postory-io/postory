"""Public post preview links: the owner's controls and the
token-only public read behind ``/p/<token>``.

The public answer is read by anyone with the URL, so the tests pin what it may
carry (each account's version, parts, comment, media) and what it must not (a
user, post, connection or media id, the email, a file name), and that a
revoked or unknown token is one 404 with ``noindex``.
"""

from __future__ import annotations

import re

import pytest

from app.models.post_share_link import PostShareLink
from app.services import post_share_links as service
from tests.factories import (
    auth_headers,
    make_post,
    make_post_media,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db

PUBLIC = "/api/public/share"


def _link(post_id) -> str:
    return f"/api/posts/{post_id}/share-link"


def _token(url: str) -> str:
    return url.rsplit("/p/", 1)[1]


@pytest.fixture()
def shared(db):
    """An X + Threads post: Threads has its own two-part version, X the shared
    two parts with an image on part 1, and a first comment."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="acme_x", platform_display_name="Acme")
    threads = make_threads_connection(db, user, platform_username="acme_threads")
    post = make_post(
        db, user,
        content="Shared part one",
        is_thread=True,
        social_connection_id=x.id,
        first_comment="Link in the comment",
        per_connection_settings={
            str(threads.id): {"target": True, "parts_override": ["Threads one", "Threads two"]},
        },
    )
    make_post_segment(db, post, content="Shared part two", position=1)
    media = make_post_media(db, post, file_name="secret-client-plan.png")
    db.refresh(post)
    return user, x, threads, post, media


def test_tokens_are_long_random_and_unique(db, shared):
    tokens = {service.new_token() for _ in range(2000)}
    assert len(tokens) == 2000
    for token in list(tokens)[:50]:
        # 24 random bytes -> 32 URL-safe characters: 192 bits.
        assert re.fullmatch(r"[A-Za-z0-9_-]{32}", token)


def test_create_is_idempotent_one_live_link_per_post(client, db, shared):
    user, _x, _threads, post, _media = shared
    headers = auth_headers(user)

    first = client.post(_link(post.id), headers=headers)
    second = client.post(_link(post.id), headers=headers)

    assert first.status_code == 200, first.text
    assert second.json()["url"] == first.json()["url"]
    assert first.json()["url"].endswith("/p/" + _token(first.json()["url"]))
    assert db.query(PostShareLink).filter(PostShareLink.post_id == post.id).count() == 1
    state = client.get(_link(post.id), headers=headers).json()
    assert state["link"]["url"] == first.json()["url"]


def test_public_read_shows_each_account_version_without_private_fields(client, db, shared):
    user, x, threads, post, media = shared
    url = client.post(_link(post.id), headers=auth_headers(user)).json()["url"]

    r = client.get(f"{PUBLIC}/{_token(url)}")

    assert r.status_code == 200, r.text
    assert r.headers["x-robots-tag"].startswith("noindex")
    assert r.headers["cache-control"] == "no-store"
    accounts = r.json()["accounts"]
    assert [(a["platform"], a["handle"]) for a in accounts] == [
        ("x", "acme_x"), ("threads", "acme_threads"),
    ]
    x_parts, threads_parts = accounts[0]["parts"], accounts[1]["parts"]
    assert [(p["kind"], p["text"]) for p in x_parts] == [
        ("thread", "Shared part one"), ("thread", "Shared part two"), ("comment", "Link in the comment"),
    ]
    assert [p["text"] for p in threads_parts] == ["Threads one", "Threads two", "Link in the comment"]
    # Media by part position, on every account's part 1.
    assert x_parts[0]["media"][0]["url"] == media.public_url
    assert threads_parts[0]["media"][0]["media_type"] == "image"
    assert accounts[0]["display_name"] == "Acme"
    # No field carries an id. The one place a storage id appears is inside a
    # media file's own public CDN address (``{user}/{post}/{media}.ext``), which
    # is what the file is served at; outside those URLs, nothing.
    text = r.text.replace(media.public_url, "")
    for private in (post.id, user.id, x.id, threads.id, media.id, user.email, "secret-client-plan.png"):
        assert str(private) not in text
    assert '"id"' not in r.text and "email" not in r.text


def test_a_confirmed_queued_delivery_previews_its_snapshot_not_the_edited_draft(client, db, shared):
    """An MCP/API schedule confirmed before it was queued sends its frozen
    snapshot, so its account's preview is that snapshot, even after the draft
    is edited; an account with no confirmed delivery still shows the draft."""
    from datetime import datetime, timezone

    from app.services.post_plan import PlannedPart, plan_to_snapshot

    user, x, _threads, post, media = shared
    make_scheduled_post(
        db, user, post, x, status="pending",
        resolved_parts=plan_to_snapshot([PlannedPart("Approved A", [media.id])]),
        parts_confirmed_at=datetime.now(timezone.utc),
    )
    post.content = "Edited B"
    db.flush()
    token = _token(service.preview_url_for(post, db=db, create=True))

    accounts = client.get(f"{PUBLIC}/{token}").json()["accounts"]

    x_parts = accounts[0]["parts"]
    assert [p["text"] for p in x_parts] == ["Approved A"]
    assert x_parts[0]["media"][0]["url"] == media.public_url
    assert [p["text"] for p in accounts[1]["parts"]] == ["Threads one", "Threads two", "Link in the comment"]


def test_revoke_makes_the_link_404_and_a_new_link_is_a_new_token(client, db, shared):
    user, _x, _threads, post, _media = shared
    headers = auth_headers(user)
    old = _token(client.post(_link(post.id), headers=headers).json()["url"])

    assert client.delete(_link(post.id), headers=headers).status_code == 204

    gone = client.get(f"{PUBLIC}/{old}")
    assert gone.status_code == 404
    assert gone.headers["x-robots-tag"].startswith("noindex")
    assert client.get(_link(post.id), headers=headers).json() == {"link": None}
    new = _token(client.post(_link(post.id), headers=headers).json()["url"])
    assert new != old
    assert client.get(f"{PUBLIC}/{old}").status_code == 404
    assert client.get(f"{PUBLIC}/{new}").status_code == 200


def test_unknown_token_and_hidden_post_are_404(client, db, shared):
    user, _x, _threads, post, _media = shared
    assert client.get(f"{PUBLIC}/{service.new_token()}").status_code == 404
    token = _token(service.preview_url_for(post, db=db, create=True))
    post.status = "session_shadow"
    db.flush()
    assert client.get(f"{PUBLIC}/{token}").status_code == 404


def test_another_user_cannot_read_make_or_revoke_the_link(client, db, shared):
    user, _x, _threads, post, _media = shared
    url = client.post(_link(post.id), headers=auth_headers(user)).json()["url"]
    stranger = auth_headers(make_user(db))

    assert client.get(_link(post.id), headers=stranger).status_code == 404
    assert client.post(_link(post.id), headers=stranger).status_code == 404
    assert client.delete(_link(post.id), headers=stranger).status_code == 404
    assert client.get(f"{PUBLIC}/{_token(url)}").status_code == 200


def test_a_draft_with_no_account_shows_its_shared_copy(client, db):
    user = make_user(db)
    post = make_post(db, user, content="No account yet")
    token = _token(service.preview_url_for(post, db=db, create=True))

    accounts = client.get(f"{PUBLIC}/{token}").json()["accounts"]

    assert accounts == [{
        "platform": None, "handle": None, "display_name": None, "avatar_url": None,
        "verified_type": None, "parts": [{"kind": "thread", "text": "No account yet", "media": []}],
    }]


def test_a_shared_video_carries_its_length_and_never_its_file_name(client, db):
    """The share page's video tile shows its length; the file name stays private."""
    user = make_user(db)
    post = make_post(db, user, content="A clip")
    video = make_post_media(db, post, media_type="video", mime_type="video/mp4", file_name="raw-take-07.mp4")
    video.duration_seconds = 6.4
    db.commit()
    token = _token(service.preview_url_for(post, db=db, create=True))

    r = client.get(f"{PUBLIC}/{token}")

    media = r.json()["accounts"][0]["parts"][0]["media"]
    assert media[0]["media_type"] == "video"
    assert media[0]["duration_seconds"] == 6.4
    assert "raw-take-07" not in r.text


def test_preview_url_for_answers_none_without_a_link(db, shared):
    _user, _x, _threads, post, _media = shared
    assert service.preview_url_for(post, db=db) is None
    url = service.preview_url_for(post, db=db, create=True)
    assert service.preview_url_for(post, db=db) == url


def test_the_public_read_limit_is_one_bucket_per_ip_not_per_token(client, rate_limited):
    """slowapi keys a plain limit on the path: with the token in it, every token
    had its own 60/minute bucket and one IP could walk unknown tokens unthrottled.
    The limit counts before the lookup, so unknown tokens are enough."""
    import uuid

    one_ip = dict(rate_limited, **{"X-Real-IP": f"198.51.100.{uuid.uuid4().hex}"})
    codes = [client.get(f"{PUBLIC}/{uuid.uuid4().hex}", headers=one_ip).status_code for _ in range(61)]

    assert codes[:60] == [404] * 60
    assert codes[60] == 429
