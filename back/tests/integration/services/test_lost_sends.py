"""A post whose answer was lost goes out once on Threads, Bluesky and LinkedIn
(``send_note``). X has its own file, ``test_x_lost_send``."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.services.bluesky import send as bluesky_send
from app.services.bluesky.publish import publish_to_bluesky
from app.services.connectors import publish_to_threads
from app.services.linkedin_connector import LINKEDIN_POSTS_URL, publish_to_linkedin
from tests.factories import make_connection, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration

GRAPH = "https://graph.threads.net/v1.0"
LOST = httpx.ReadTimeout("lost")
TEXT = "Only once"


@pytest.fixture(autouse=True)
def _env(client, fake_redis, monkeypatch):  # noqa: F811
    async def fresh(*a, **k):
        return True

    async def no_sleep(*a, **k):
        return None

    for name in ("ensure_threads_token_fresh", "ensure_bluesky_token_fresh", "ensure_linkedin_token_fresh"):
        monkeypatch.setattr(f"app.services.token_refresh.{name}", fresh)
    monkeypatch.setattr("asyncio.sleep", no_sleep)


def _notes(redis):
    return redis.keys("publish:send:*")


# ─── Threads ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def threads(db, user, mock_http):
    conn = make_threads_connection(db, user, platform_user_id="77", reply_permission=True)

    class Threads:
        create = mock_http.post(f"{GRAPH}/77/threads").mock(return_value=httpx.Response(200, json={"id": "c1"}))
        publish = mock_http.post(f"{GRAPH}/77/threads_publish")
        container = mock_http.get(f"{GRAPH}/c1")
        own = mock_http.get(f"{GRAPH}/me/threads")
        replies = mock_http.get(f"{GRAPH}/me/replies")
        permalink = mock_http.get(url__regex=rf"^{GRAPH}/t\d").mock(
            return_value=httpx.Response(200, json={"permalink": "https://threads.com/t"}))

        @staticmethod
        async def send(**kw):
            return await publish_to_threads(db, user.id, TEXT, conn.id, **kw)

    return Threads


def _thread(post_id, text=TEXT, at=None, **more):
    stamp = datetime.fromtimestamp(at or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    return {"id": post_id, "text": text, "timestamp": stamp, "permalink": f"https://threads.com/{post_id}", **more}


def _state(status):
    return httpx.Response(200, json={"status": status})


@pytest.mark.parametrize("lost", [LOST, httpx.Response(500, json={"error": {"code": 1}})])
async def test_threads_a_published_container_is_found_not_replaced(threads, fake_redis, lost):  # noqa: F811
    threads.publish.mock(side_effect=[lost])
    with pytest.raises((httpx.ReadTimeout, HTTPException)):
        await threads.send()

    threads.container.mock(return_value=_state("PUBLISHED"))
    threads.own.mock(return_value=httpx.Response(200, json={"data": [
        _thread("t3", "Another"), _thread("t2"), _thread("t1", at=time.time() - 3600)]}))
    assert await threads.send() == {"thread_id": "t2", "permalink": "https://threads.com/t2"}
    assert threads.create.call_count == threads.publish.call_count == 1 and _notes(fake_redis) == []


async def test_threads_an_unpublished_container_is_published_itself(threads, fake_redis):  # noqa: F811
    threads.publish.mock(side_effect=[LOST, httpx.Response(200, json={"id": "t5"})])
    with pytest.raises(httpx.ReadTimeout):
        await threads.send()
    threads.container.mock(return_value=_state("FINISHED"))
    assert (await threads.send())["thread_id"] == "t5"
    assert threads.create.call_count == 1 and _notes(fake_redis) == []


async def test_threads_a_dead_container_is_made_again(threads):
    threads.publish.mock(side_effect=[LOST, httpx.Response(200, json={"id": "t5"})])
    with pytest.raises(httpx.ReadTimeout):
        await threads.send()
    threads.container.mock(return_value=_state("EXPIRED"))
    assert (await threads.send())["thread_id"] == "t5"
    assert threads.create.call_count == 2


@pytest.mark.parametrize("answer", [
    httpx.Response(500, text="oops"), _state("IN_PROGRESS"), _state("PUBLISHED"), LOST,
])
async def test_threads_unknown_is_retried_never_sent_twice(threads, answer):
    threads.publish.mock(side_effect=[LOST])
    threads.own.mock(return_value=httpx.Response(200, json={"data": []}))  # published, not listed yet
    with pytest.raises(httpx.ReadTimeout):
        await threads.send()
    threads.container.mock(side_effect=[answer])
    with pytest.raises(HTTPException) as ei:
        await threads.send()
    assert ei.value.status_code == 502
    assert threads.create.call_count == threads.publish.call_count == 1


async def test_threads_a_reply_is_matched_to_its_parent(threads):
    threads.publish.mock(side_effect=[LOST])
    with pytest.raises(httpx.ReadTimeout):
        await threads.send(reply_to_id="10")
    threads.container.mock(return_value=_state("PUBLISHED"))
    threads.replies.mock(return_value=httpx.Response(200, json={"data": [
        _thread("t3", replied_to={"id": "11"}), _thread("t2", replied_to={"id": "10"})]}))
    assert (await threads.send(reply_to_id="10"))["thread_id"] == "t2"


async def test_threads_a_container_never_visible_gets_a_fresh_one(threads, fake_redis):  # noqa: F811
    threads.publish.mock(return_value=httpx.Response(400, json={"error": {"code": 24}}))
    with pytest.raises(HTTPException):
        await threads.send()
    assert threads.publish.call_count == 4 and _notes(fake_redis) == []


# ─── Bluesky ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def bluesky(db, user, monkeypatch):
    """A repo as a PDS keeps one: a record per key. ``lose`` loses the next
    write's answer, after the write (``"after"``) or before it (``"before"``)."""
    conn = make_connection(db, user, platform="bluesky", platform_user_id="did:plc:a", platform_username="me.test",
                           access_token="t")

    class Repo:
        def __init__(self):
            self.posts, self.writes, self.lose, self.read_error = {}, [], None, None

    repo = Repo()

    async def pds(connection, db, method, path, *, body=None, params=None, **_kw):
        if path.endswith("getRecord"):
            if repo.read_error:
                raise repo.read_error
            if params["rkey"] not in repo.posts:
                exc = HTTPException(502, detail="Bluesky API error (400)")
                exc.upstream_status, exc.xrpc_error = 400, "RecordNotFound"
                raise exc
            return {"uri": f"at://did:plc:a/app.bsky.feed.post/{params['rkey']}", "cid": "c", "value": {}}
        rkey = body["rkey"] if path.endswith("createRecord") else body["writes"][0]["rkey"]
        lose, repo.lose = repo.lose, None
        repo.writes.append(path.rsplit(".", 1)[-1])
        if lose != "before":
            assert rkey not in repo.posts
            repo.posts[rkey] = body
        if lose:
            raise LOST
        made = {"uri": f"at://did:plc:a/app.bsky.feed.post/{rkey}", "cid": "c"}
        return {"results": [made]} if path.endswith("applyWrites") else made

    monkeypatch.setattr(bluesky_send, "_pds_req", pds)
    monkeypatch.setattr("app.services.bluesky.reply_parent._pds_req", pds)

    async def send(**kw):
        return await publish_to_bluesky(db, user.id, TEXT, conn.id, **kw)

    repo.send = send
    return repo


@pytest.mark.parametrize("gates", [None, {"reply_gate": "nobody"}])
@pytest.mark.parametrize("lose, writes", [("after", 1), ("before", 2)])
async def test_bluesky_holds_one_post_after_a_lost_answer(bluesky, fake_redis, gates, lose, writes):  # noqa: F811
    bluesky.lose = lose
    with pytest.raises(httpx.ReadTimeout):
        await bluesky.send(gates=gates)
    result = await bluesky.send(gates=gates)

    (rkey,) = bluesky.posts
    assert result["uri"].endswith(rkey) and result["permalink"].endswith(rkey)
    assert len(bluesky.writes) == writes and _notes(fake_redis) == []


async def test_bluesky_a_lookup_that_fails_writes_nothing(bluesky):
    bluesky.lose = "after"
    with pytest.raises(httpx.ReadTimeout):
        await bluesky.send()
    bluesky.read_error = HTTPException(502, detail="Bluesky API error (500)")
    with pytest.raises(HTTPException) as ei:
        await bluesky.send()
    assert ei.value.status_code == 502 and len(bluesky.writes) == 1


async def test_bluesky_a_deliberate_second_post_still_goes_out(bluesky):
    first, second = await bluesky.send(), await bluesky.send()
    assert first["uri"] != second["uri"] and len(bluesky.posts) == 2


# ─── LinkedIn ────────────────────────────────────────────────────────────────

#: LinkedIn's answer to an equal second post, 2026-12-20 (the URN changes on every call).
DUPLICATE = httpx.Response(422, json={
    "errorDetailType": "com.linkedin.common.error.BadRequest",
    "message": "com.linkedin.content.common.exception.BadRequestResponseException: "
               "Content is a duplicate of urn:li:share:7540442333033619456",
    "errorDetails": {"inputErrors": [{"input": {}, "description": "Duplicate post is detected",
                                      "code": "DUPLICATE_POST"}]},
    "status": 422,
})


@pytest.fixture()
def linkedin(db, user, mock_http):
    conn = make_connection(db, user, platform="linkedin", platform_user_id="m1", access_token="t")

    class LinkedIn:
        post = mock_http.post(LINKEDIN_POSTS_URL)

        @staticmethod
        async def send():
            return await publish_to_linkedin(db, user.id, TEXT, conn.id)

    return LinkedIn


@pytest.mark.parametrize("lost", [LOST, httpx.Response(504, text="gateway")])
async def test_linkedin_a_duplicate_after_a_lost_answer_is_the_landed_post(linkedin, fake_redis, lost):  # noqa: F811
    linkedin.post.mock(side_effect=[lost, DUPLICATE])
    with pytest.raises((httpx.ReadTimeout, HTTPException)):
        await linkedin.send()
    assert await linkedin.send() == {"post_id": "", "permalink": None}
    first, second = (json.loads(call.request.content) for call in linkedin.post.calls)
    assert first == second and _notes(fake_redis) == []


async def test_linkedin_a_post_that_never_landed_goes_out(linkedin, fake_redis):  # noqa: F811
    linkedin.post.mock(side_effect=[LOST, httpx.Response(201, headers={"x-restli-id": "urn:li:share:1"})])
    with pytest.raises(httpx.ReadTimeout):
        await linkedin.send()
    assert (await linkedin.send())["post_id"] == "urn:li:share:1" and _notes(fake_redis) == []


async def test_linkedin_a_duplicate_with_no_lost_answer_is_refused(linkedin):
    linkedin.post.mock(return_value=DUPLICATE)
    with pytest.raises(HTTPException) as ei:
        await linkedin.send()
    assert ei.value.status_code == 400


async def test_linkedin_the_retry_sends_the_assets_already_uploaded(linkedin, mock_http, monkeypatch):
    """A new upload gets a new URN, and the body would no longer be equal."""
    uploads = []

    async def upload(client, token, member, data):
        uploads.append(data)
        return f"urn:li:image:{len(uploads)}"

    item = SimpleNamespace(id="i1", r2_key="k", media_type="image", alt_text="A cat")
    monkeypatch.setattr("app.services.publish.media_selection.load_publish_media", lambda *a, **k: [item])
    monkeypatch.setattr("app.services.r2_storage.generate_presigned_get_url", lambda key: "https://r2.test/k")
    monkeypatch.setattr("app.services.linkedin_media._upload_image_to_linkedin", upload)
    mock_http.get("https://r2.test/k").mock(return_value=httpx.Response(200, content=b"img"))
    linkedin.post.mock(side_effect=[LOST, DUPLICATE])
    with pytest.raises(httpx.ReadTimeout):
        await linkedin.send()
    await linkedin.send()

    first, second = (json.loads(call.request.content) for call in linkedin.post.calls)
    assert len(uploads) == 1 and first == second
    assert first["content"]["media"] == {"title": "Media", "id": "urn:li:image:1", "altText": "A cat"}
