"""A post to X whose answer was lost is looked up, never sent twice (``x_connector_send``)."""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from app.services import x_connector_send
from app.services.x_connector import publish_to_x
from tests.factories import make_post, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401

pytestmark = pytest.mark.integration

X_TWEETS = "https://api.x.com/2/tweets"
LOST = httpx.ReadTimeout("lost")


def _sent(tweet_id="999"):
    return httpx.Response(201, json={"data": {"id": tweet_id}})


def _timeline(*tweets, **meta):
    return httpx.Response(200, json={"data": list(tweets), "meta": meta})


@pytest.fixture()
def x(client, db, user, mock_http, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr(x_connector_send, "SETTLE_SECONDS", (0, 0))
    monkeypatch.setattr(x_connector_send, "LISTED_SECONDS", 0)
    conn = make_x_connection(db, user, platform_user_id="42")

    class X:
        connection = conn
        post = mock_http.post(X_TWEETS)
        timeline = mock_http.get("https://api.x.com/2/users/42/tweets")

        @staticmethod
        async def send(text="Only once", **kw):
            return await publish_to_x(db, user.id, text, conn.id, **kw)

        @staticmethod
        def notes():
            return fake_redis.keys("publish:send:*")

    return X


async def test_a_lost_answer_is_settled_in_the_same_run(x):
    x.post.mock(side_effect=[LOST])
    x.timeline.mock(return_value=_timeline({"id": "8", "text": "Another"}, {"id": "7", "text": "Only once"}))

    result = await x.send()

    assert result["tweet_id"] == "7" and result["permalink"].endswith("/status/7")
    assert x.post.call_count == 1 and x.notes() == []


@pytest.mark.parametrize("first", [LOST, httpx.Response(503, text="oops")])
async def test_a_retry_finds_the_post_instead_of_sending_it_again(x, first):
    x.post.mock(side_effect=[first])
    x.timeline.mock(return_value=_timeline())
    with pytest.raises((httpx.ReadTimeout, HTTPException)):
        await x.send()
    assert len(x.notes()) == 1

    x.timeline.mock(return_value=_timeline({"id": "7", "text": "Only once"}))
    assert (await x.send())["tweet_id"] == "7"
    assert x.post.call_count == 1


async def test_a_send_that_never_landed_is_sent_again(x):
    x.post.mock(side_effect=[LOST, _sent()])
    x.timeline.mock(return_value=_timeline())
    with pytest.raises(httpx.ReadTimeout):
        await x.send()

    assert (await x.send())["tweet_id"] == "999"
    assert x.post.call_count == 2 and x.notes() == []


async def test_a_post_not_listed_yet_is_unknown_not_absent(x, monkeypatch):
    """X lists a new post seconds after it is made (live 12-20): an agent that
    publishes again at once must not send it twice."""
    monkeypatch.setattr(x_connector_send, "LISTED_SECONDS", 60)
    x.post.mock(side_effect=[LOST])
    x.timeline.mock(return_value=_timeline())
    with pytest.raises(httpx.ReadTimeout):
        await x.send()
    with pytest.raises(HTTPException) as ei:
        await x.send()
    assert ei.value.status_code == 502 and x.post.call_count == 1


async def test_a_lookup_that_fails_never_sends_twice(x):
    x.post.mock(side_effect=[LOST, _sent()])
    x.timeline.mock(return_value=httpx.Response(503, text="oops"))
    for _ in range(2):
        with pytest.raises(HTTPException) as ei:
            await x.send()
        assert ei.value.status_code == 502  # the publisher retries it
    assert x.post.call_count == 1


async def test_a_call_that_never_reached_x_needs_no_lookup(x):
    x.post.mock(side_effect=[httpx.ConnectError("down"), _sent()])
    with pytest.raises(httpx.ConnectError):
        await x.send()
    assert (await x.send())["tweet_id"] == "999"
    assert not x.timeline.called


async def test_a_duplicate_refusal_after_a_lost_send_is_the_landed_post(x):
    x.post.mock(side_effect=[LOST, httpx.Response(403, json={"detail": "duplicate"})])
    x.timeline.mock(side_effect=[_timeline(), _timeline(), _timeline(), _timeline({"id": "7", "text": "Only once"})])
    with pytest.raises(httpx.ReadTimeout):
        await x.send()
    assert (await x.send())["tweet_id"] == "7"


async def test_a_refusal_with_no_lost_send_is_terminal_and_reads_nothing(x):
    x.post.mock(return_value=httpx.Response(403, json={"detail": "no"}))
    with pytest.raises(HTTPException) as ei:
        await x.send()
    assert ei.value.status_code == 400
    assert not x.timeline.called and x.notes() == []


async def test_another_delivery_s_post_is_never_taken_for_this_one(x, db, user):
    from app.models.publish_task import PublishTask

    post = make_post(db, user)
    db.add(PublishTask(user_id=user.id, post_id=post.id, social_connection_id=x.connection.id, platform="x",
                       status="success", platform_post_ids=["6", "7"], published_part_count=2))
    db.commit()
    x.post.mock(side_effect=[LOST, _sent()])
    x.timeline.mock(return_value=_timeline({"id": "7", "text": "Only once"}))
    with pytest.raises(httpx.ReadTimeout):
        await x.send()
    assert (await x.send())["tweet_id"] == "999"


T = "https://t.co/a"


@pytest.mark.parametrize("tweet, sent, reply_to, has_media, same", [
    ({"text": f"Read {T} now &amp; then", "entities": {"urls": [{"url": T}]}}, "Read postory.io/x now  & then", None, False, True),
    ({"text": f"Pic {T}", "entities": {"urls": [{"url": T, "media_key": "3_1"}]},
      "attachments": {"media_keys": ["3_1"]}}, "Pic", None, True, True),
    ({"text": "Pic"}, "Pic", None, True, False),
    ({"text": "Long…", "note_tweet": {"text": "Long and whole"}}, "Long and whole", None, False, True),
    ({"text": "@ann yes", "referenced_tweets": [{"type": "replied_to", "id": "5"}]}, "yes", "5", False, True),
    ({"text": "@ann yes", "referenced_tweets": [{"type": "replied_to", "id": "4"}]}, "yes", "5", False, False),
    ({"text": "yes", "referenced_tweets": [{"type": "replied_to", "id": "5"}]}, "yes", None, False, False),
    ({"text": f"Read {T}", "entities": {"urls": [{"url": T}]}}, "Read postory.io and more", None, False, False),
])
def test_what_counts_as_the_same_post(tweet, sent, reply_to, has_media, same):
    assert x_connector_send._is_this_post(tweet, text=sent, reply_to=reply_to, has_media=has_media) is same
