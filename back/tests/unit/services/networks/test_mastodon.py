"""Mastodon: the server a user types, its limits, the
pre-schedule rules, and one part's publish and delete over a stub server."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.services import publish_failure_codes as failure_codes
from app.services.mastodon import api, instance, oauth, publish
from app.services.networks import deletion
from app.services.networks.mastodon import PROVIDER, instance_number
from app.services.networks.registry import describe
from app.services.post_length import post_length

HOST = "example-mastodon.social"


@pytest.mark.parametrize("raw, host", [
    (None, "mastodon.social"),
    ("", "mastodon.social"),
    ("Fosstodon.org", "fosstodon.org"),
    ("https://hachyderm.io/@me/123", "hachyderm.io"),
    ("@me@Mastodon.Social", "mastodon.social"),
    ("me@infosec.exchange", "infosec.exchange"),
    ("mastodon.social.", "mastodon.social"),
    ("bücher.example", "xn--bcher-kva.example"),
])
def test_normalize_instance(raw, host):
    assert instance.normalize_instance(raw) == host


@pytest.mark.parametrize("raw", ["localhost", "127.0.0.1", "10.0.0.1", "[::1]", "host:8080", "a b.social", "x"])
def test_normalize_instance_refuses(raw):
    with pytest.raises(HTTPException) as caught:
        instance.normalize_instance(raw)
    assert caught.value.code == instance.INSTANCE_INVALID


def test_scopes_and_limits():
    assert oauth.scopes_for({"scopes_supported": ["profile"]}) == "profile write:statuses write:media"
    assert oauth.scopes_for({}) == "read:accounts write:statuses write:media"
    v2 = {"configuration": {"statuses": {"max_characters": 5000, "max_media_attachments": 8,
                                         "characters_reserved_per_url": 23},
                            "media_attachments": {"image_size_limit": 10, "video_size_limit": 0}}}
    assert instance.limits_from(v2) == {"max_characters": 5000, "max_media_attachments": 8,
                                        "characters_reserved_per_url": 23, "image_size_limit": 10}
    assert instance.limits_from({"max_toot_chars": "11000"}) == {"max_characters": 11000}


def test_text_limit_is_the_servers():
    assert describe("mastodon")["release"] == "public"
    assert PROVIDER.text.publish_limit(None) == 500
    row = SimpleNamespace(platform_auth_meta=json.dumps({"max_characters": 1000}))
    assert PROVIDER.text.publish_limit(row) == 1000
    assert PROVIDER.text.advise_limit({"platform_auth_meta": {"max_characters": 2000}}) == 2000
    assert instance_number(SimpleNamespace(platform_auth_meta="not json"), "max_characters") is None


def test_post_issues():
    connection = SimpleNamespace(id=uuid4(), platform_auth_meta=json.dumps({"max_media_attachments": 2}))
    image = SimpleNamespace(media_type="image", mime_type="image/png")
    video = SimpleNamespace(media_type="video", mime_type="video/mp4")
    issues = PROVIDER.text_issues(None, connection, ["a" * 501, "ok"])
    issues += PROVIDER.post_media_issues(object(), connection, [[image, image, image], [image, video]])
    assert [(i.field, i.code) for i in issues] == [
        ("parts[0].text", "text_too_long"),
        ("media.parts[0]", "too_many_media"),
        ("media.parts[1]", "mixed_media"),
    ]


@pytest.mark.parametrize("case", json.loads((Path(__file__).parent / "mastodon_length_cases.json").read_text("utf-8")))
def test_length_is_the_servers_own_count(case):
    """The same cases as front/src/lib/postLength.test.ts."""
    account = {"platform_auth_meta": {"characters_reserved_per_url": case["url_chars"]}} if case["url_chars"] else None
    assert post_length("mastodon", case["text"], account) == case["length"]


def test_the_content_warning_counts_with_every_part():
    connection = SimpleNamespace(id=uuid4(), platform_auth_meta=None)
    post = SimpleNamespace(per_connection_settings={str(connection.id): {"spoiler_text": "Spoiler \u2728"}})
    [issue] = PROVIDER.text_issues(post, connection, ["a" * 491, "b" * 492])
    assert (issue.field, issue.code, issue.fields["limit"]) == ("parts[1].text", "text_too_long", 500)


def _connection(**overrides):
    values = dict(id=uuid4(), access_token="tok", token_status="valid", platform="mastodon",
                  platform_user_id=f"1@{HOST}", platform_auth_meta=json.dumps({"instance": HOST}))
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def server(monkeypatch):
    calls: list[httpx.Request] = []
    answers: dict[str, httpx.Response] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return answers.get(f"{request.method} {request.url.path}", httpx.Response(404))

    async def transport(host):
        assert host == HOST
        return httpx.MockTransport(handle)

    monkeypatch.setattr(instance, "_transport", transport)
    return SimpleNamespace(calls=calls, answers=answers)


def _publish_stubs(monkeypatch, connection, part="sp:abc#0"):
    import app.services.connectors.instagram_publish as instagram_publish
    import app.services.publish.media_selection as media_selection

    monkeypatch.setattr(publish, "_connection", lambda db, user_id, connection_id: connection)
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: (part, None))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: [])


def _send(**overrides):
    kwargs = dict(user_id=uuid4(), connection_id=uuid4(), text="Hello", post_id=None, delivery_post_id=uuid4(),
                  reply_to="111", media_ids=[], visibility="unlisted", spoiler_text="cw")
    kwargs.update(overrides)
    return publish.publish_to_mastodon(MagicMock(), **kwargs)


@pytest.mark.asyncio
async def test_publish_part_with_idempotency_key(monkeypatch, server):
    _publish_stubs(monkeypatch, _connection())
    server.answers["POST /api/v1/statuses"] = httpx.Response(200, json={"id": "222", "url": f"https://{HOST}/@me/222"})
    result = await _send()
    assert result == {"post_id": "222", "permalink": f"https://{HOST}/@me/222"}
    request = server.calls[-1]
    assert request.headers["Authorization"] == "Bearer tok"
    assert json.loads(request.content) == {"status": "Hello", "visibility": "unlisted", "spoiler_text": "cw",
                                           "in_reply_to_id": "111"}
    key = request.headers["Idempotency-Key"]
    await _send()
    assert server.calls[-1].headers["Idempotency-Key"] == key  # the same part again: the same key


@pytest.mark.asyncio
async def test_publish_without_delivery_row_sends_no_key(monkeypatch, server):
    _publish_stubs(monkeypatch, _connection(), part=None)
    server.answers["POST /api/v1/statuses"] = httpx.Response(200, json={"id": "3", "uri": f"https://{HOST}/3"})
    assert (await _send(reply_to=None, spoiler_text=None))["permalink"] == f"https://{HOST}/3"
    assert "Idempotency-Key" not in server.calls[-1].headers
    assert json.loads(server.calls[-1].content) == {"status": "Hello", "visibility": "unlisted"}


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://plain.example/1", {"a": 1}, None])
async def test_a_posts_link_is_an_https_address_or_none(monkeypatch, server, url):
    """The app opens it, and the server that names it is anyone's."""
    _publish_stubs(monkeypatch, _connection())
    server.answers["POST /api/v1/statuses"] = httpx.Response(200, json={"id": "3", "url": url})
    assert await _send() == {"post_id": "3", "permalink": None}


@pytest.mark.asyncio
async def test_a_servers_endless_answer_is_a_lost_one(monkeypatch, server):
    """Over 2 MB, as the app's own ``httpx.HTTPError``: the connect box says the server did not answer."""
    server.answers["GET /api/v2/instance"] = httpx.Response(200, content=b"[" + b" " * (3 * 1024 * 1024))
    server.answers["GET /api/v1/instance"] = httpx.Response(200, json={"version": "4"}, headers={"content-encoding": "br"})
    async with instance.client(HOST) as http:
        with pytest.raises(httpx.HTTPError):
            await http.get("/api/v2/instance")
        with pytest.raises(HTTPException) as caught:
            await instance.instance_facts(http)
    assert caught.value.code == instance.INSTANCE_UNREACHABLE
    assert all(call.headers["accept-encoding"] == "identity" for call in server.calls)


@pytest.mark.asyncio
async def test_publish_refusals(monkeypatch, server):
    connection = _connection()
    _publish_stubs(monkeypatch, connection)
    revoked = []
    monkeypatch.setattr(api, "mark_revoked", lambda db, conn, token: revoked.append(token))
    with pytest.raises(HTTPException) as caught:
        await _send(text="a" * 501)
    assert caught.value.failure_code == failure_codes.CLIENT_ERROR
    assert not server.calls

    server.answers["POST /api/v1/statuses"] = httpx.Response(401, json={"error": "The access token is invalid"})
    with pytest.raises(HTTPException) as caught:
        await _send()
    assert caught.value.failure_code == failure_codes.AUTH and revoked == ["tok"]

    server.answers["POST /api/v1/statuses"] = httpx.Response(422, json={"error": "Validation failed"})
    with pytest.raises(HTTPException) as caught:
        await _send()
    assert caught.value.status_code == 400 and "Validation failed" in caught.value.detail

    server.answers["POST /api/v1/statuses"] = httpx.Response(429)
    with pytest.raises(HTTPException) as caught:
        await _send()
    assert caught.value.failure_code == failure_codes.RATE_LIMITED

    _publish_stubs(monkeypatch, _connection(token_status="revoked"))
    with pytest.raises(HTTPException) as caught:
        await _send()
    assert caught.value.failure_code == failure_codes.AUTH


@pytest.mark.asyncio
async def test_media_upload_waits_for_processing(monkeypatch, server):
    import app.services.connectors.instagram_publish as instagram_publish
    import app.services.publish.media_selection as media_selection
    import app.services.r2_storage as r2_storage

    item = SimpleNamespace(id=uuid4(), r2_key="k", alt_text="A cat", mime_type="video/mp4", media_type="video")
    monkeypatch.setattr(publish, "_connection", lambda *a: _connection())
    monkeypatch.setattr(instagram_publish, "part_in_flight", lambda db, cid, post_id=None: ("sp:x#0", None))
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: [item])
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key: "https://r2.example/k")
    monkeypatch.setattr(publish, "_recall", lambda key: {})
    monkeypatch.setattr(publish, "_remember", lambda key, uploaded: None)
    monkeypatch.setattr(publish.asyncio, "sleep", lambda s: _noop())

    async def download(url):
        return b"bytes"

    monkeypatch.setattr(publish, "_download", download)
    checks = iter([httpx.Response(206, json={}), httpx.Response(200, json={"url": "https://f/v.mp4"})])
    server.answers["POST /api/v2/media"] = httpx.Response(202, json={"id": "m1"})
    server.answers["POST /api/v1/statuses"] = httpx.Response(200, json={"id": "9", "url": "p"})

    def handle(request):
        server.calls.append(request)
        if request.url.path == "/api/v1/media/m1":
            return next(checks)
        return server.answers.get(f"{request.method} {request.url.path}", httpx.Response(404))

    async def transport(host):
        return httpx.MockTransport(handle)

    monkeypatch.setattr(instance, "_transport", transport)
    await _send(media_ids=None, post_id=uuid4(), reply_to=None, spoiler_text=None)
    paths = [request.url.path for request in server.calls]
    assert paths == ["/api/v2/media", "/api/v1/media/m1", "/api/v1/media/m1", "/api/v1/statuses"]
    assert b'name="description"' in server.calls[0].content and b"A cat" in server.calls[0].content
    assert json.loads(server.calls[-1].content)["media_ids"] == ["m1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, uploads", [(422, 2), (404, 1), (500, 1)])
async def test_only_an_attachment_the_server_could_not_process_goes_up_again(monkeypatch, server, answer, uploads):
    import app.services.publish.media_selection as media_selection
    import app.services.r2_storage as r2_storage

    item = SimpleNamespace(id=uuid4(), r2_key="k", alt_text=None, mime_type="video/mp4", media_type="video")
    memory: dict = {}
    _publish_stubs(monkeypatch, _connection())
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: [item])
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key: "https://r2.example/k")
    monkeypatch.setattr(publish, "_recall", lambda key: dict(memory.get(key, {})))
    monkeypatch.setattr(publish, "_remember", lambda key, uploaded: memory.__setitem__(key, dict(uploaded)))

    async def download(url):
        return b"bytes"

    monkeypatch.setattr(publish, "_download", download)
    server.answers["POST /api/v2/media"] = httpx.Response(202, json={"id": "m1"})
    server.answers["GET /api/v1/media/m1"] = httpx.Response(answer, json={"error": "no"})
    for _ in range(2):
        with pytest.raises(HTTPException):
            await _send(media_ids=None, post_id=uuid4(), reply_to=None, spoiler_text=None)
    assert [request.url.path for request in server.calls].count("/api/v2/media") == uploads


async def _noop():
    return None


@pytest.mark.asyncio
async def test_delete(monkeypatch, server):
    db = MagicMock()
    revoked = []
    monkeypatch.setattr(api, "mark_revoked", lambda db, conn, token: revoked.append(token))
    server.answers["DELETE /api/v1/statuses/5"] = httpx.Response(200, json={})
    assert await publish.delete_from_mastodon(db, _connection(), "5") == deletion.DELETED
    server.answers["DELETE /api/v1/statuses/5"] = httpx.Response(404)
    assert await publish.delete_from_mastodon(db, _connection(), "5") == deletion.ALREADY_GONE
    server.answers["DELETE /api/v1/statuses/5"] = httpx.Response(401)
    with pytest.raises(deletion.DeleteFailed) as caught:
        await publish.delete_from_mastodon(db, _connection(), "5")
    assert caught.value.code == deletion.AUTH and revoked == ["tok"]


def test_upload_and_preflight_share_the_server_attachment_limit():
    from app.services.posts.media_url_rules import _Candidate, _check_x_rule, rule_targets
    from app.mcp.errors import McpFailure

    account = _connection(platform_username="acme", platform_auth_meta=json.dumps({"max_media_attachments": 6}))
    db = MagicMock()
    db.query.return_value.options.return_value.filter_by.return_value.first.return_value = account
    post = SimpleNamespace(social_connection_id=account.id, user_id=uuid4())
    from app.services.networks.catalog import connection_facts
    assert connection_facts(account)["media_item_limit"] == 6
    targets = rule_targets(db, post)
    images = [_Candidate()] * 6
    from app.mcp.upload_card_ops import remaining
    assert remaining("mastodon", images[:4], targets[0].max_items) == 2
    _check_x_rule(images, "", 1, targets)
    assert PROVIDER.post_media_issues(post, account, [images]) == []
    with pytest.raises(McpFailure) as caught:
        _check_x_rule(images + [_Candidate()], "", 1, targets)
    assert caught.value.fields["issues"][0]["code"] == "too_many_media"


def test_multi_draft_without_current_targets_keeps_its_owned_visible_primary(monkeypatch, meta_preview):
    from app.mcp import draft_accounts
    from app.services.networks.registry import acting_for
    from app.services.posts.media_url_rules import rule_targets

    owner = uuid4()
    account = _connection(platform_username="acme", user_id=owner,
                          platform_auth_meta=json.dumps({"max_media_attachments": 2}))
    db = MagicMock()
    query = db.query.return_value.options.return_value
    query.filter_by.return_value.first.return_value = account
    monkeypatch.setattr(draft_accounts, "is_multi", lambda _: True)
    monkeypatch.setattr(draft_accounts, "current_targets", lambda *_, **__: [])
    post = SimpleNamespace(user_id=owner, social_connection_id=account.id)
    with acting_for(None):
        target, = rule_targets(db, post)
        assert (target.platform, target.max_items) == ("mastodon", 2)
        query.filter_by.assert_called_once_with(id=account.id, user_id=owner)
        account.platform = "instagram"
        assert rule_targets(db, post)[0].platform == "x"


# --------------------------------------------------------------------------- #
# A video's cover picture (``thumbnail_media_id``): ``POST /api/v2/media`` ``thumbnail``
# --------------------------------------------------------------------------- #

COVER_ID = str(uuid4())


def _cover_stubs(monkeypatch, server, media, cover):
    """Part 1 with ``media``, the user's library answering ``cover`` (None: deleted)."""
    import app.services.networks.cover_file as cover_file
    import app.services.publish.media_selection as media_selection
    import app.services.r2_storage as r2_storage

    memory: dict = {}
    looked: list = []
    _publish_stubs(monkeypatch, _connection())
    monkeypatch.setattr(media_selection, "load_publish_media", lambda *a, **kw: list(media))
    monkeypatch.setattr(r2_storage, "generate_presigned_get_url", lambda key: f"https://r2.example/{key}")
    monkeypatch.setattr(publish, "_recall", lambda key: dict(memory.get(key, {})))
    monkeypatch.setattr(publish, "_remember", lambda key, uploaded: memory.__setitem__(key, dict(uploaded)))
    monkeypatch.setattr(cover_file, "cover_asset", lambda db, user_id, asset_id: looked.append(asset_id) or cover)

    async def download(url):
        return f"bytes of {url.rsplit('/', 1)[-1]}".encode()

    monkeypatch.setattr(publish, "_download", download)
    server.answers["POST /api/v2/media"] = httpx.Response(200, json={"id": "m1"})
    server.answers["GET /api/v1/media/m1"] = httpx.Response(200, json={"url": "https://f/m1"})
    server.answers["POST /api/v1/statuses"] = httpx.Response(200, json={"id": "9", "url": "https://x/9"})
    return looked


def _video():
    return SimpleNamespace(id=uuid4(), r2_key="video-key", alt_text=None, mime_type="video/mp4", media_type="video")


def _picture(**overrides):
    values = dict(id=uuid4(), r2_key="cover-key", media_type="image", mime_type="image/jpeg", file_size=1000)
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_a_videos_cover_goes_up_as_its_thumbnail(monkeypatch, server):
    _cover_stubs(monkeypatch, server, [_video()], _picture())
    await _send(media_ids=None, post_id=uuid4(), reply_to=None, cover_media_id=COVER_ID)
    upload = server.calls[0]
    assert upload.url.path == "/api/v2/media"
    assert b'name="thumbnail"' in upload.content and b"bytes of cover-key" in upload.content
    assert b'name="file"' in upload.content and b"bytes of video-key" in upload.content
    with_cover = server.calls[-1].headers["Idempotency-Key"]

    server.calls.clear()
    _cover_stubs(monkeypatch, server, [_video()], _picture())
    await _send(media_ids=None, post_id=uuid4(), reply_to=None)
    assert b'name="thumbnail"' not in server.calls[0].content  # none set: the upload as before
    assert server.calls[-1].headers["Idempotency-Key"] != with_cover  # another cover is another post


@pytest.mark.asyncio
async def test_a_retried_part_does_not_upload_the_covered_video_again(monkeypatch, server):
    looked = _cover_stubs(monkeypatch, server, [_video()], _picture())
    server.answers["POST /api/v1/statuses"] = httpx.Response(503)
    for _ in range(2):
        with pytest.raises(HTTPException):
            await _send(media_ids=None, post_id=uuid4(), reply_to=None, cover_media_id=COVER_ID)
    assert [c.url.path for c in server.calls].count("/api/v2/media") == 1
    assert looked == [COVER_ID]  # the retry needs no cover: its video already went up with it


@pytest.mark.asyncio
@pytest.mark.parametrize("cover, code, failure", [
    (None, "no longer in your media library", failure_codes.MEDIA_UNAVAILABLE),
    (_picture(mime_type="image/gif"), "must be a", failure_codes.CLIENT_ERROR),
])
async def test_a_cover_that_cannot_go_refuses_before_any_call(monkeypatch, server, cover, code, failure):
    _cover_stubs(monkeypatch, server, [_video()], cover)
    with pytest.raises(HTTPException) as caught:
        await _send(media_ids=None, post_id=uuid4(), reply_to=None, cover_media_id=COVER_ID)
    assert caught.value.status_code == 400 and code in caught.value.detail
    assert caught.value.failure_code == failure
    assert not server.calls


@pytest.mark.asyncio
async def test_a_photo_post_never_sends_a_cover(monkeypatch, server):
    photo = SimpleNamespace(id=uuid4(), r2_key="photo-key", alt_text=None, mime_type="image/jpeg", media_type="image")
    looked = _cover_stubs(monkeypatch, server, [photo], None)
    await _send(media_ids=None, post_id=uuid4(), reply_to=None, cover_media_id=COVER_ID)
    assert looked == [] and b'name="thumbnail"' not in server.calls[0].content


@pytest.mark.asyncio
@pytest.mark.parametrize("is_first, sent", [(True, COVER_ID), (False, None)], ids=["first-part", "later-part"])
async def test_the_provider_passes_the_cover_on_part_one_only(monkeypatch, is_first, sent):
    import app.services.mastodon.publish as connector
    from app.services.networks.base import PartRequest

    seen: dict = {}

    async def fake(db, **kwargs):
        seen.update(kwargs)
        return {"post_id": "1", "permalink": None}

    monkeypatch.setattr(connector, "publish_to_mastodon", fake)
    await PROVIDER.publish_part(MagicMock(), PartRequest(
        user_id=uuid4(), connection_id=uuid4(), text="Hi", post_id=uuid4(), media_ids=None, reply_to=None,
        is_first=is_first, settings={"network_settings": {"thumbnail_media_id": COVER_ID,
                                                          "spoiler_text": "cw"}}))
    assert seen["cover_media_id"] == sent and seen["spoiler_text"] == "cw"
