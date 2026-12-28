"""Both task paths must map a part to the same platform adapter contract."""

import pytest

from app.services.publish.delivery import publish_part


@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", "linkedin"])
@pytest.mark.parametrize("is_first", [True, False], ids=["first", "continuation"])
async def test_part_preserves_platform_options(monkeypatch, platform, is_first):
    adapter = {
        "x": "app.services.x_connector.publish_to_x",
        "threads": "app.services.connectors.publish_to_threads",
        "bluesky": "app.services.bluesky_connector.publish_to_bluesky",
        "linkedin": "app.services.linkedin_connector.publish_to_linkedin",
    }[platform]
    seen = []
    result = {"post_id": "provider-id", "permalink": "https://provider/post"}

    async def send(**kwargs):
        seen.append(kwargs)
        return result

    monkeypatch.setattr(adapter, send)
    # The expired-media read is the DB's (tests/integration/services/
    # test_expired_media_publish.py); this one pins the option mapping.
    monkeypatch.setattr(
        "app.services.publish_media_preflight.require_unexpired_media", lambda *a, **kw: None
    )
    session = object()
    authority_check = lambda: None
    assert await publish_part(
        session, platform=platform, user_id="owner", connection_id="account",
        text="resolved text", post_id="post", media_ids=[], reply_to="parent",
        is_first=is_first, topic_tag="topic", community_id="community",
        share_with_followers=False, is_ghost=True, before_send=authority_check,
    ) is result
    expected = {
        "db": session, "user_id": "owner", "connection_id": "account",
        "text": "resolved text", "post_id": "post" if is_first else None,
        "topic_tag": "topic" if is_first else None,
    }
    if platform == "threads":
        expected.update(reply_to_id="parent", media_ids=[], is_ghost=is_first)
    elif platform == "x":
        expected.update(
            reply_to="parent", media_ids=[], before_send=authority_check,
            community_id="community" if is_first else None,
            share_with_followers=not is_first,
        )
    elif platform == "bluesky":
        expected.update(reply_to="parent", media_ids=[])
    elif platform == "linkedin":
        expected.update(media_ids=[], cover_media_id=None)  # one post, no replies: reply_to never reaches it
    assert seen == [expected]


async def test_provider_error_reaches_task_retry_boundary(monkeypatch):
    failure = RuntimeError("provider transport failure")

    async def send(**kwargs):
        raise failure

    monkeypatch.setattr("app.services.x_connector.publish_to_x", send)
    with pytest.raises(RuntimeError) as caught:
        await publish_part(
            object(), platform="x", user_id="owner", connection_id="account",
            text="text", post_id=None, media_ids=None, reply_to=None, is_first=True,
        )
    assert caught.value is failure


async def test_unknown_platform_is_refused_before_any_send():
    with pytest.raises(ValueError, match="Unsupported publish platform: unknown"):
        await publish_part(
            object(), platform="unknown", user_id="owner", connection_id="account",
            text="text", post_id=None, media_ids=None, reply_to=None, is_first=True,
        )
