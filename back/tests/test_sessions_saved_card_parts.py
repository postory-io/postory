"""A saved board card's thread parts and their media live on its saved draft.

Studio fix round 3: after a card's first save, an image added to thread part 2
uploaded to the session shadow and the parts save re-homed it there, so it never
reached the draft /drafts and Edit & Schedule read (only the first save copies the
shadow's media across). Now the card's parts save writes the draft — text, each
part's media, its segment ids — and the shadow takes the text only.
"""

from __future__ import annotations

import pytest

from app.models.post_media import PostMedia
from tests.factories import (
    make_post,
    make_post_media,
    make_post_segment,
    make_scheduled_post,
    make_x_connection,
)
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _seed(fake_adk, user, post):
    return fake_adk.seed(user.id, state=make_session_state(posts=[post], selected_post_id=post["id"]))


def _segments(post):
    return sorted(post.segments, key=lambda s: s.position)


def test_a_saved_thread_cards_part_media_goes_onto_its_draft(client, db, fake_adk, user, as_user, fake_redis):
    shadow = make_post(db, user, content="one", status="session_shadow", is_thread=True)
    shadow_seg = make_post_segment(db, shadow, content="two", position=1)
    shadow_media = make_post_media(db, shadow, segment_id=shadow_seg.id)
    draft = make_post(db, user, content="one", status="draft", is_thread=True)
    draft_seg = make_post_segment(db, draft, content="two", position=1)
    # The card's upload went to its draft (post level until the parts save places it).
    image = make_post_media(db, draft)
    db.commit()
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id),
        saved_draft_id=str(draft.id), saved_revision="2026-11-15T08:00:00+00:00",
    )
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [
            {"content": "one"},
            {"id": str(draft_seg.id), "content": "two!", "media_ids": [str(image.id)]},
        ]},
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert [s.content for s in _segments(draft)] == ["two!"]
    assert _segments(draft)[0].id == draft_seg.id
    assert db.get(PostMedia, image.id).segment_id == draft_seg.id
    # The shadow follows the text and keeps its own media; nothing of the draft's.
    assert [s.content for s in _segments(shadow)] == ["two!"]
    assert db.get(PostMedia, shadow_media.id) is not None
    assert {m.post_id for m in db.query(PostMedia).filter(PostMedia.id == image.id)} == {draft.id}
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["parts"] == ["one", "two!"]


def test_a_saved_single_post_turned_into_a_thread_keeps_its_draft_media(
    client, db, fake_adk, user, as_user, fake_redis,
):
    shadow = make_post(db, user, content="one", status="session_shadow")
    draft = make_post(db, user, content="one", status="draft")
    first = make_post_media(db, draft, position=0)
    second = make_post_media(db, draft, position=1)
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [
            {"content": "one", "media_ids": [str(first.id)]},
            {"content": "two", "media_ids": [str(second.id)]},
        ]},
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert draft.is_thread is True
    segments = _segments(draft)
    assert [s.content for s in segments] == ["two"]
    assert db.get(PostMedia, first.id).segment_id is None
    assert db.get(PostMedia, second.id).segment_id == segments[0].id
    assert [s.content for s in _segments(shadow)] == ["two"]
    # A media change on the draft is a content change: History keeps the old copy.
    assert len(fake_adk.raw_state(user.id, sid)["archived_posts"]) == 1


def test_a_published_cards_parts_stay_on_its_shadow(client, db, fake_adk, user, as_user, fake_redis):
    shadow = make_post(db, user, content="one", status="session_shadow")
    draft = make_post(db, user, content="one", status="published")
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "one"}, {"content": "two"}]},
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text

    db.expire_all()
    assert [s.content for s in _segments(shadow)] == ["two"]
    assert _segments(draft) == []


def test_a_saved_card_mid_publish_refuses_the_parts_save(client, db, fake_adk, user, as_user, fake_redis):
    x = make_x_connection(db, user)
    shadow = make_post(db, user, content="one", status="session_shadow")
    draft = make_post(db, user, content="one", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="publishing")
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "one"}, {"content": "two"}]},
        headers=as_user,
    )
    assert resp.status_code == 409, resp.text

    db.expire_all()
    assert _segments(draft) == [] and _segments(shadow) == []
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["parts"] is None


def test_a_queued_saved_cards_parts_over_its_accounts_limit_are_refused(
    client, db, fake_adk, user, as_user, fake_redis,
):
    """The saved card's parts save checks its queued deliveries as update_post
    does — a free X account's 281-character part is refused (400), never accepted
    only to fail at publish time."""
    x = make_x_connection(db, user, subscription_type="None")  # X told us: free, 280
    shadow = make_post(db, user, content="one", status="session_shadow")
    draft = make_post(db, user, content="one", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="pending")
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "one"}, {"content": "a" * 281}]},
        headers=as_user,
    )
    assert resp.status_code == 400, resp.text

    db.expire_all()
    assert _segments(draft) == [] and _segments(shadow) == []
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["parts"] is None
