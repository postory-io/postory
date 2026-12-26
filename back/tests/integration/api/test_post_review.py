"""Client review of a frozen draft (S2-A): the owner's controls,
the token-only client side behind ``/r/<token>``, and ``client_review``.

The client's answer is read by anyone with the URL, so the tests pin what it
may carry (each account's version, parts, media, comments, decision) and what
it must not (a user, post, connection or media id, the email, a schedule), the
headers on every answer, one 404 for unknown/revoked/expired, the limits, and
that ``changed_since`` follows the DRAFT — after an edit, after an API
schedule then an edit, and after moving identical text to another account
with identical display fields.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.post import Post
from app.models.post_review import PostReviewComment, PostReviewRequest
from app.services import post_review as service
from app.services.log_sanitizer import CapabilityPathFilter, redact_capability_paths, sanitize_error_text
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.factories import (
    auth_headers,
    make_connection,
    make_credit_purchase,
    make_linkedin_connection,
    make_post,
    make_post_media,
    make_threads_connection,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db

PUBLIC = "/api/public/review"
_PRIVATE_HEADERS = {"cache-control": "no-store", "x-robots-tag": "noindex, nofollow", "referrer-policy": "no-referrer"}


def _owner(post_id) -> str:
    return f"/api/posts/{post_id}/review-request"


def _token(url: str) -> str:
    return url.rsplit("/r/", 1)[1]


def _assert_private(response) -> None:
    for key, value in _PRIVATE_HEADERS.items():
        assert response.headers.get(key) == value, (key, response.status_code)


@pytest.fixture()
def drafted(db):
    """An X + Threads draft: Threads has its own text, X the shared copy with an image."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="acme_x", platform_display_name="Acme")
    threads = make_threads_connection(db, user, platform_username="acme_threads")
    post = make_post(
        db, user,
        content="Launch day copy",
        social_connection_id=x.id,
        per_connection_settings={str(threads.id): {"target": True, "parts_override": ["Threads launch copy"]}},
    )
    media = make_post_media(db, post, file_name="secret-client-plan.png")
    db.refresh(post)
    return user, x, threads, post, media


def _request(client, user, post) -> str:
    r = client.post(_owner(post.id), headers=auth_headers(user))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "waiting" and r.json()["changed_since"] is False
    return _token(r.json()["url"])


# --------------------------------------------------------------------------- #
# Create + the public read
# --------------------------------------------------------------------------- #
def test_the_client_sees_both_accounts_and_nothing_private(client, db, drafted):
    user, x, threads, post, media = drafted
    token = _request(client, user, post)

    r = client.get(f"{PUBLIC}/{token}")

    assert r.status_code == 200, r.text
    _assert_private(r)
    body = r.json()
    assert [(a["key"], a["platform"], a["handle"]) for a in body["accounts"]] == [
        ("a1", "x", "acme_x"), ("a2", "threads", "acme_threads"),
    ]
    assert [p["text"] for p in body["accounts"][0]["parts"]] == ["Launch day copy"]
    assert [p["text"] for p in body["accounts"][1]["parts"]] == ["Threads launch copy"]
    shown = body["accounts"][0]["parts"][0]["media"][0]
    assert shown["available"] is True and shown["url"] == media.public_url
    assert body["status"] == "waiting" and body["comments"] == []
    # No field carries an id, an email, a file name or a schedule. The media URL is
    # the file's own public address (it holds storage ids): outside it, nothing.
    text = r.text.replace(media.public_url, "")
    for private in (post.id, user.id, x.id, threads.id, media.id, user.email, "secret-client-plan.png", token):
        assert str(private) not in text
    for word in ('"id"', "email", "scheduled", "connection", '"ref"'):
        assert word not in text


def test_a_new_request_revokes_the_previous_one(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    first = _request(client, user, post)
    second = _request(client, user, post)

    assert first != second
    assert client.get(f"{PUBLIC}/{first}").status_code == 404
    assert client.get(f"{PUBLIC}/{second}").status_code == 200
    live = db.query(PostReviewRequest).filter(
        PostReviewRequest.post_id == post.id, PostReviewRequest.revoked_at.is_(None)
    ).count()
    assert live == 1


def test_only_a_draft_with_an_account_can_be_sent(client, db):
    user = make_user(db)
    lonely = make_post(db, user, content="No account yet")
    published = make_post(db, user, content="Gone out", status="published", social_connection_id=make_x_connection(db, user).id)

    r = client.post(_owner(lonely.id), headers=auth_headers(user))
    assert r.status_code == 409 and r.json()["code"] == "review_no_accounts"
    r = client.post(_owner(published.id), headers=auth_headers(user))
    assert r.status_code == 409 and r.json()["code"] == "review_not_a_draft"


def test_another_users_post_is_404_on_every_owner_route(client, db, drafted):
    owner, _x, _threads, post, _media = drafted
    _request(client, owner, post)
    stranger = make_user(db)

    for method in ("get", "post", "delete"):
        r = getattr(client, method)(_owner(post.id), headers=auth_headers(stranger))
        assert r.status_code == 404, (method, r.text)
    # Nothing moved: the owner's request is still live.
    assert service.live_request(db, post.id) is not None


# --------------------------------------------------------------------------- #
# Comments + decision
# --------------------------------------------------------------------------- #
def test_comment_and_decision_reach_the_owner(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    c1 = client.post(f"{PUBLIC}/{token}/comments", json={"body": "Love it", "author_name": "Dana"})
    c2 = client.post(f"{PUBLIC}/{token}/comments", json={"body": "Shorter on Threads?", "account_key": "a2"})
    decided = client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"})

    assert c1.status_code == c2.status_code == decided.status_code == 200, (c1.text, c2.text, decided.text)
    _assert_private(decided)
    assert decided.json()["status"] == "approved" and decided.json()["decided_at"]
    owner_view = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
    assert owner_view["status"] == "approved" and owner_view["changed_since"] is False
    assert [(c["body"], c["author_name"], c["account_key"], c["account_handle"]) for c in owner_view["comments"]] == [
        ("Love it", "Dana", None, None), ("Shorter on Threads?", None, "a2", "acme_threads"),
    ]
    # Changeable while live.
    again = client.post(f"{PUBLIC}/{token}/decision", json={"decision": "request_changes"})
    assert again.json()["status"] == "changes_requested"
    assert client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]["status"] == "changes_requested"


def test_a_youtube_account_is_named_as_it_is_now_and_never_kept(client, db):
    """The stored copy outlives a Disconnect and a rename (privacy §14k)."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="acme_x")
    channel = make_connection(db, user, platform="youtube", platform_user_id="UCreview", platform_username="old_handle",
                              platform_display_name="Old Title", platform_avatar_url="https://yt3.ggpht.com/old")
    post = make_post(db, user, content="Two accounts", social_connection_id=x.id,
                     per_connection_settings={str(channel.id): {"target": True}})
    token = _request(client, user, post)
    client.post(f"{PUBLIC}/{token}/comments", json={"body": "Shorter", "account_key": "a2"})

    def shown():
        db.expire_all()
        public = client.get(f"{PUBLIC}/{token}")
        mine = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
        assert str(channel_id) not in public.text and '"ref"' not in public.text
        account = public.json()["accounts"][1]
        [comment] = mine["comments"]
        return (account["platform"], account["handle"], account["display_name"], account["avatar_url"],
                comment["account_platform"], comment["account_handle"], comment["account_display_name"])

    channel_id = channel.id
    assert shown() == ("youtube", "old_handle", "Old Title", "https://yt3.ggpht.com/old", "youtube", "old_handle", "Old Title")
    channel.platform_username = "new_handle"
    db.commit()
    assert shown()[1] == "new_handle"
    stored = str(db.query(PostReviewRequest).one().snapshot)
    assert "acme_x" in stored  # another network's account stays in the frozen copy
    assert not [one for one in ("old_handle", "new_handle", "Old Title", "ggpht") if one in stored]
    db.delete(channel)
    db.commit()
    assert shown() == ("youtube", None, None, None, "youtube", None, None)


@pytest.mark.parametrize("live", [True, False])
def test_an_old_copy_loses_its_youtube_names_once_and_nothing_else_moves(client, db, live):
    """Copies from before the reference; the daily sweep clears them."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_username="same_name")
    channel = make_connection(db, user, platform="youtube", platform_user_id="UCold", platform_username="same_name")
    post = make_post(db, user, content="Two accounts", social_connection_id=x.id,
                     per_connection_settings={str(channel.id): {"target": True}})
    token = _request(client, user, post)
    client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"})
    request = db.query(PostReviewRequest).one()
    old = {"handle": "same_name" if live else "gone_name", "display_name": "Old Title",
           "avatar_url": "https://yt3.ggpht.com/old"}
    x_kept, yt_kept = request.snapshot["accounts"]
    yt_kept = {name: value for name, value in yt_kept.items() if name != "ref"}
    request.snapshot = {**request.snapshot, "accounts": [x_kept, {**yt_kept, **old}]}
    db.commit()
    before = (request.fingerprint, request.status, request.decided_at, request.expires_at)

    assert service.forget_names(db) == 1
    db.expire_all()
    request = db.query(PostReviewRequest).one()
    after = request.snapshot
    assert after["accounts"] == [x_kept, {**yt_kept, "handle": None, "display_name": None, "avatar_url": None,
                                          **({"ref": str(channel.id)} if live else {})}]
    assert (request.fingerprint, request.status, request.decided_at, request.expires_at) == before
    owner_view = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
    assert (owner_view["status"], owner_view["changed_since"]) == ("approved", False)
    assert client.get(f"{PUBLIC}/{token}").json()["accounts"][1]["handle"] == ("same_name" if live else None)

    assert service.forget_names(db) == 0
    db.expire_all()
    assert db.query(PostReviewRequest).one().snapshot == after


def test_html_is_stored_and_returned_verbatim_as_text(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)
    html = '<script>alert("x")</script> & <b>bold</b>'

    r = client.post(f"{PUBLIC}/{token}/comments", json={"body": html})

    assert r.status_code == 200, r.text
    assert r.json()["comments"][0]["body"] == html
    assert db.query(PostReviewComment.body).scalar() == html


def test_comment_limits(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    too_long = client.post(f"{PUBLIC}/{token}/comments", json={"body": "x" * 2001})
    long_name = client.post(f"{PUBLIC}/{token}/comments", json={"body": "ok", "author_name": "n" * 81})
    blank = client.post(f"{PUBLIC}/{token}/comments", json={"body": "   "})
    stranger_account = client.post(f"{PUBLIC}/{token}/comments", json={"body": "ok", "account_key": "a9"})
    assert too_long.status_code == long_name.status_code == 422
    _assert_private(too_long)
    assert blank.status_code == 422 and blank.json()["code"] == "review_empty_comment"
    assert stranger_account.status_code == 422 and stranger_account.json()["code"] == "review_unknown_account"
    assert client.post(f"{PUBLIC}/{token}/comments", json={"body": "x" * 2000}).status_code == 200

    request = service.live_request(db, post.id)
    db.add_all(PostReviewComment(request_id=request.id, body=f"c{i}") for i in range(service.MAX_COMMENTS - 1))
    db.flush()
    full = client.post(f"{PUBLIC}/{token}/comments", json={"body": "one more"})
    assert full.status_code == 409 and full.json()["code"] == "review_comment_limit"


def test_the_eleventh_write_in_a_minute_is_429(client, db, drafted, rate_limited):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    codes = [
        client.post(f"{PUBLIC}/{token}/comments", json={"body": f"c{i}"}, headers=rate_limited).status_code
        for i in range(6)
    ] + [
        client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"}, headers=rate_limited).status_code
        for _ in range(4)
    ]
    eleventh = client.post(f"{PUBLIC}/{token}/comments", json={"body": "11"}, headers=rate_limited)

    assert codes == [200] * 10
    assert eleventh.status_code == 429
    _assert_private(eleventh)


# --------------------------------------------------------------------------- #
# One 404
# --------------------------------------------------------------------------- #
def test_revoked_expired_and_unknown_are_one_404(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)
    assert client.delete(_owner(post.id), headers=auth_headers(user)).status_code == 204

    revoked = client.get(f"{PUBLIC}/{token}")
    revoked_write = client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"})
    unknown = client.get(f"{PUBLIC}/{'A' * 32}")
    state = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]

    assert revoked.status_code == revoked_write.status_code == unknown.status_code == 404
    assert revoked.json() == unknown.json()
    _assert_private(unknown)
    assert state["status"] == "revoked" and state["url"] is None

    token = _request(client, user, post)
    request = service.live_request(db, post.id)
    request.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.flush()
    assert client.get(f"{PUBLIC}/{token}").status_code == 404
    assert client.post(f"{PUBLIC}/{token}/comments", json={"body": "late"}).status_code == 404
    assert client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]["status"] == "expired"


def test_a_deleted_file_is_unavailable_never_another(client, db, drafted):
    user, _x, _threads, post, media = drafted
    token = _request(client, user, post)
    media.status = "removed"
    db.flush()

    shown = client.get(f"{PUBLIC}/{token}").json()["accounts"][0]["parts"][0]["media"][0]

    assert shown["available"] is False and shown["url"] is None


def _library_media(db, r2, post, rendition=""):
    """A library file attached to the draft: its post media shares the key, or
    has the key of the file's chat copy (``rendition``: ``.chat-safe`` or
    ``.chat-safe-<sha>``, whose retirement row names the asset)."""
    from uuid import uuid4

    from app.config import settings
    from app.models.media_asset import MediaAsset

    asset_id = uuid4()
    key = f"{post.user_id}/library/{asset_id}.png"
    r2.put_object(Bucket=settings.r2_bucket_name, Key=key, Body=b"png")
    asset = MediaAsset(
        id=asset_id, user_id=post.user_id, r2_key=key, public_url=f"https://cdn.test.postory/{key}",
        media_type="image", mime_type="image/png", file_size=3, file_name="lib.png", status="uploaded",
        content_etag="etag-1",
    )
    db.add(asset)
    db.flush()
    media_key = key + rendition
    if rendition.startswith(".chat-safe-"):
        from app.models.media_asset import MediaObjectRetirement

        db.add(MediaObjectRetirement(r2_key=media_key, legacy_asset_id=asset.id,
                                     verified_sha256=rendition.removeprefix(".chat-safe-")))
        db.flush()
    media = make_post_media(db, post, r2_key=media_key, public_url=f"https://cdn.test.postory/{media_key}",
                            asset_id=asset.id, file_size=3)
    return asset, media


@pytest.mark.parametrize("rendition", ["", ".chat-safe", ".chat-safe-" + "ab" * 32])
def test_a_file_taken_off_the_draft_stays_until_the_library_file_goes(client, db, r2, rendition):
    user = make_user(db)
    x = make_x_connection(db, user)
    post = make_post(db, user, content="With a library image", social_connection_id=x.id)
    asset, media = _library_media(db, r2, post, rendition)
    token = _request(client, user, post)

    def shown():
        return client.get(f"{PUBLIC}/{token}").json()["accounts"][0]["parts"][0]["media"][0]

    url = media.public_url
    r = client.delete(f"/api/posts/{post.id}/media/{media.id}", headers=auth_headers(user))
    assert r.status_code == 204, r.text
    assert shown() == {**shown(), "available": True, "url": url}

    r = client.delete(f"/api/media-library/{asset.id}?force=true", headers=auth_headers(user))
    assert r.status_code == 204, r.text
    assert shown()["available"] is False and shown()["url"] is None


def test_a_video_fast_start_is_no_change(client, db, r2):
    user = make_user(db)
    x = make_x_connection(db, user)
    post = make_post(db, user, content="With a video", social_connection_id=x.id)
    asset, _media = _library_media(db, r2, post)
    _request(client, user, post)

    # media_video.make_faststart: the original's ETag kept, a new content_etag.
    asset.original_etag, asset.content_etag = asset.content_etag, "etag-after-faststart"
    db.flush()

    review = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
    assert review["changed_since"] is False


# --------------------------------------------------------------------------- #
# changed_since follows the draft
# --------------------------------------------------------------------------- #
def test_changed_since_flips_after_a_text_edit_and_the_client_keeps_the_snapshot(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    post.content = "Launch day copy, edited"
    db.flush()

    state = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
    assert state["changed_since"] is True
    web = client.get(f"/api/posts/{post.id}", headers=auth_headers(user)).json()["client_review"]
    assert web == {"status": "waiting", "changed_since": True, "decided_at": None}
    listed = client.get("/api/posts", params={"status": "draft"}, headers=auth_headers(user)).json()["posts"]
    assert [p["client_review"]["changed_since"] for p in listed if p["id"] == str(post.id)] == [True]
    assert client.get(f"{PUBLIC}/{token}").json()["accounts"][0]["parts"][0]["text"] == "Launch day copy"


def test_changed_since_flips_when_identical_text_moves_to_a_lookalike_account(client, db):
    user = make_user(db)
    same = {"platform_username": "jordan", "platform_display_name": "Jordan Lee", "platform_avatar_url": "https://a/x.png"}
    first = make_linkedin_connection(db, user, **same)
    second = make_linkedin_connection(db, user, **same)
    post = make_post(db, user, content="Same words", social_connection_id=first.id)
    token = _request(client, user, post)
    before = client.get(f"{PUBLIC}/{token}").json()["accounts"]

    post.social_connection_id = second.id
    db.flush()
    db.refresh(post)

    assert client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]["changed_since"] is True
    # What the client would see is the same: only the private binding moved.
    after, _digest = service.requests.snapshots.build(db, post)
    assert after["accounts"] == before


@pytest.mark.parametrize(
    "edit, changed",
    [
        pytest.param(lambda threads: {"first_comment": "A comment the client never saw"}, True, id="first-comment"),
        pytest.param(
            lambda threads: {"connection_comment_overrides": {str(threads.id): "Threads only comment"}},
            True,
            id="account-comment",
        ),
        pytest.param(
            lambda threads: {"connection_parts_overrides": {str(threads.id): [{"content": "Threads launch copy"}, {"content": "A new part"}]}},
            True,
            id="account-thread-part",
        ),
        # Typed and erased back before the save: the same copy is no change.
        pytest.param(
            lambda threads: {
                "content": "Launch day copy",
                "connection_parts_overrides": {str(threads.id): [{"content": "Threads launch copy"}]},
            },
            False,
            id="erased-back",
        ),
    ],
)
def test_the_composers_save_before_a_send_is_what_changed_since_reads(client, db, drafted, edit, changed):
    """The web composer saves an approved post's edit before its send asks:
    the server's fingerprint is the one answer — the first
    comment and each account's own comment and parts too, and an edit typed
    back is none."""
    user, _x, threads, post, _media = drafted
    token = _request(client, user, post)
    assert client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"}).status_code == 200

    saved = client.put(f"/api/posts/{post.id}", json=edit(threads), headers=auth_headers(user))
    assert saved.status_code == 200, saved.text

    request = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
    assert (request["status"], request["changed_since"]) == ("approved", changed)


def _titled_video(db):
    """A YouTube draft with a title and a library cover."""
    user = make_user(db)
    channel = make_connection(db, user, platform="youtube", platform_username="acme")
    return user, channel, make_post(db, user, content="Description", social_connection_id=channel.id)


def test_a_settings_change_is_a_change_and_the_client_keeps_the_frozen_ones(client, db, r2):
    user, channel, post = _titled_video(db)
    cover, _media = _library_media(db, r2, post)
    chosen = {"title": "How we brew", "thumbnail_media_id": str(cover.id)}
    post.per_connection_settings = {str(channel.id): chosen}
    db.commit()
    token = _request(client, user, post)
    assert client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"}).status_code == 200

    def state():
        db.expire_all()
        account = client.get(f"{PUBLIC}/{token}").json()["accounts"][0]
        request = client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]
        return account["settings"]["title"], account["cover_url"], request["changed_since"]

    assert state() == ("How we brew", cover.public_url, False)
    post.per_connection_settings = {str(channel.id): {**chosen, "title": "Another title"}}
    db.commit()
    assert state() == ("How we brew", cover.public_url, True)
    # A setting the client never sees goes out with the post too.
    post.per_connection_settings = {str(channel.id): {**chosen, "tags": ["tea"]}}
    db.commit()
    assert state() == ("How we brew", cover.public_url, True)
    post.per_connection_settings = {str(channel.id): chosen}
    db.commit()
    assert state()[2] is False

    r = client.delete(f"/api/media-library/{cover.id}?force=true", headers=auth_headers(user))
    assert r.status_code == 204, r.text
    assert state()[:2] == ("How we brew", None)
    assert "cover_ref" not in client.get(f"{PUBLIC}/{token}").text


def test_a_copy_from_before_settings_still_shows_and_its_approval_holds(client, db):
    """A version 1 copy kept no settings: it is measured without them, by text and files alone."""
    user, channel, post = _titled_video(db)
    post.per_connection_settings = {str(channel.id): {"title": "How we brew"}}
    db.commit()
    token = _request(client, user, post)
    client.post(f"{PUBLIC}/{token}/decision", json={"decision": "approve"})
    request = db.query(PostReviewRequest).one()
    new = ("handle_prefix", "post_type", "settings", "cover_url", "cover_ref")
    request.snapshot = {"v": 1, "accounts": [
        {name: value for name, value in account.items() if name not in new} for account in request.snapshot["accounts"]]}
    request.fingerprint = service.requests.snapshots.fingerprint(db, post, 1)
    assert request.fingerprint != service.requests.snapshots.fingerprint(db, post)
    db.commit()

    account = client.get(f"{PUBLIC}/{token}").json()["accounts"][0]
    assert (account["handle_prefix"], account["post_type"], account["settings"]) == ("@", None, None)

    def changed():
        db.expire_all()
        return client.get(_owner(post.id), headers=auth_headers(user)).json()["request"]["changed_since"]

    assert changed() is False
    post.content = "Another description"
    db.commit()
    assert changed() is True


async def _rest(app, method: str, path: str, key: str, json=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
        return await http.request(method, path, headers={"Authorization": f"Bearer {key}"}, json=json)


async def test_changed_since_after_an_api_schedule_then_a_draft_edit(fastapi_app, client, db, fake_redis):
    """An API/MCP schedule queues the post; the review follows the DRAFT (not
    a queued row's snapshot, which ``/p/`` prefers), so the owner's edit after
    the schedule is a change.
    ``client_review`` rides on the REST (= MCP ``get_draft``) draft answer."""
    from app.mcp.scopes import SCOPE_PUBLISH
    from app.services import api_keys

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    make_x_connection(db, user, platform_user_id="1", platform_username="keyowner")
    _row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_PUBLISH])
    created = await _rest(fastapi_app, "POST", "/api/v1/drafts", key, {"parts": [{"text": "Scheduled copy"}]})
    assert created.status_code == 201, created.text
    post_id = created.json()["draft"]["id"]
    assert "client_review" not in created.json()["draft"]  # absent: none asked

    post = db.get(Post, post_id)
    _request(client, user, post)
    when = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    scheduled = await _rest(fastapi_app, "POST", f"/api/v1/drafts/{post_id}/schedule", key, {"scheduled_at": when})
    assert scheduled.status_code == 201, scheduled.text
    read = (await _rest(fastapi_app, "GET", f"/api/v1/drafts/{post_id}", key)).json()["draft"]["client_review"]
    assert {k: read[k] for k in ("status", "changed_since", "decided_at")} == {
        "status": "waiting", "changed_since": False, "decided_at": None,
    }
    # The full read adds the expiry and the client's comments, never the URL.
    assert (read["comments"], read["comments_total"]) == ([], 0) and read["expires_at"] and "url" not in read

    # A scheduled post is edited in the web composer (the API refuses: cancel first).
    edited = client.put(f"/api/posts/{post_id}", json={"content": "Edited after"}, headers=auth_headers(user))
    assert edited.status_code == 200, edited.text
    assert edited.json()["client_review"]["changed_since"] is True
    db.expire_all()
    read = (await _rest(fastapi_app, "GET", f"/api/v1/drafts/{post_id}", key)).json()["draft"]["client_review"]
    assert read["changed_since"] is True
    assert client.get(_owner(post_id), headers=auth_headers(user)).json()["request"]["changed_since"] is True


# --------------------------------------------------------------------------- #
# Token redaction in logs
# --------------------------------------------------------------------------- #
def test_capability_tokens_never_reach_a_log_line():
    import logging

    token = "Abc_def-123456789012345678901234"
    assert len(token) == 32
    for path in (f"/r/{token}", f"/p/{token}", f"/api/public/review/{token}/comments", f"/api/public/share/{token}"):
        assert token not in redact_capability_paths(f"GET {path} 500")
        assert token not in sanitize_error_text(f"Unhandled exception: GET {path}")
    assert redact_capability_paths("/r/python is a subreddit") == "/r/python is a subreddit"

    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:1", "GET", f"/api/public/review/{token}", "1.1", 200), None,
    )
    assert CapabilityPathFilter().filter(record) is True
    assert token not in record.getMessage() and "/api/public/review/[token]" in record.getMessage()


# --------------------------------------------------------------------------- #
# Input Postgres cannot hold, and the whole prefix's headers
# --------------------------------------------------------------------------- #
def test_nul_and_lone_surrogates_are_a_422(client, db, drafted):
    import json

    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    for payload in (
        {"body": "a\u0000b"}, {"body": "\u0000"}, {"body": "a\ud800b"}, {"body": "\ud800"},
        {"body": "ok", "author_name": "a\u0000b"}, {"body": "ok", "author_name": "a\udfffb"},
        {"body": "ok", "account_key": "a1\u0000"},
    ):
        # Raw JSON: a lone surrogate is valid JSON text but not UTF-8.
        raw = json.dumps(payload).encode()
        r = client.post(f"{PUBLIC}/{token}/comments", content=raw, headers={"content-type": "application/json"})

        assert r.status_code == 422, (raw, r.text)
        types = {item["type"] for item in r.json()["detail"]}
        # A NUL is the model's unstorable_text; a lone surrogate in a max_length
        # field is refused first by pydantic as string_unicode.
        assert types == ({"unstorable_text"} if "\\u0000" in raw.decode() else {"string_unicode"}), r.text
        _assert_private(r)
    assert db.query(PostReviewComment).count() == 0


def test_a_plain_and_an_emoji_comment_are_stored(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    for text in ("Looks good", "Ship it \U0001F680\u2764\ufe0f"):
        r = client.post(f"{PUBLIC}/{token}/comments", json={"body": text, "author_name": "Ann \U0001F600"})
        assert r.status_code == 200, r.text
        assert r.json()["comments"][-1]["body"] == text
    assert [c.body for c in db.query(PostReviewComment).order_by(PostReviewComment.created_at)] == [
        "Looks good", "Ship it \U0001F680\u2764\ufe0f"
    ]


def test_a_token_outside_its_alphabet_is_a_404(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    for path in (f"{PUBLIC}/%00abc", f"{PUBLIC}/{token}%00", f"{PUBLIC}/{token}%ED%A0%80"):
        r = client.get(path)
        assert r.status_code == 404, (path, r.text)
        _assert_private(r)
        r = client.post(f"{path}/decision", json={"decision": "approve"})
        assert r.status_code == 404, (path, r.text)
        _assert_private(r)


def test_every_answer_under_the_prefix_is_private(client, db, drafted):
    user, _x, _threads, post, _media = drafted
    token = _request(client, user, post)

    method = client.delete(f"{PUBLIC}/{token}")
    assert method.status_code == 405
    slash = client.get(f"{PUBLIC}/{token}/", follow_redirects=False)
    assert slash.status_code in (307, 404)
    unknown = client.get(f"{PUBLIC}/{token}/nothing/here")
    assert unknown.status_code == 404
    bare = client.get(PUBLIC)
    for r in (method, slash, unknown, bare):
        _assert_private(r)
    # Only this prefix: another answer keeps the app's own policy.
    assert client.get("/health").headers.get("referrer-policy") == "strict-origin-when-cross-origin"


async def test_a_500_under_the_prefix_is_private_and_logs_no_token(caplog):
    import logging

    from starlette.requests import Request

    from app.main import global_exception_handler

    token = "Abc_def-123456789012345678901234"
    request = Request({
        "type": "http", "method": "POST", "path": f"{PUBLIC}/{token}/comments", "headers": [],
        "query_string": b"", "app": None,
    })
    with caplog.at_level(logging.ERROR, logger="app.main"):
        response = await global_exception_handler(request, RuntimeError("boom"))

    assert response.status_code == 500
    _assert_private(response)
    record = next(r for r in caplog.records if r.getMessage().startswith("Unhandled exception"))
    assert token not in record.getMessage() and f"{PUBLIC}/[token]/comments" in record.getMessage()
    assert token not in record.endpoint
