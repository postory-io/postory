"""An approved delivery's frozen attachments are read by id (Codex F).

The publisher sends a frozen snapshot's media by id, whatever the draft holds
now (``publish/media_selection``); the row's ``approved_delivery`` carries
those attachments themselves, so the calendar's peek shows one the draft no
longer has — never only what the draft's own pool still holds.
"""

import uuid

from app.models.post import Post
from app.models.post_media import PostMedia
from tests.test_calendar_move_preconditions import _approved
from tests.test_scheduled_delivery_plan import (  # noqa: F401  (fixtures)
    _future,
    _headers,
    _row,
    connections,
    test_post,
    test_user,
    user_token,
)


def _media(db, user, post, name: str, status: str = "uploaded") -> PostMedia:
    m = PostMedia(
        id=uuid.uuid4(),
        post_id=post.id,
        user_id=user.id,
        r2_key=f"test/{name}",
        public_url=f"https://cdn.test/{name}",
        media_type="image",
        mime_type="image/png",
        file_size=10,
        file_name=name,
        status=status,
    )
    db.add(m)
    db.flush()
    return m


def test_a_frozen_attachment_the_draft_no_longer_holds_is_still_answered(
    client, db, user_token, test_user, test_post, connections
):
    # The image the approval froze now sits outside this draft (swapped out);
    # one id no longer stored is simply absent.
    elsewhere = Post(id=uuid.uuid4(), user_id=test_user.id, content="other", status="draft")
    db.add(elsewhere)
    db.flush()
    swapped = _media(db, test_user, elsewhere, "swapped.png")
    kept = _media(db, test_user, test_post, "kept.png")
    row = _row(db, test_user, test_post, connections[0], scheduled_at=_future(4))
    _approved(db, row)
    gone = str(uuid.uuid4())
    row.resolved_parts = [{"text": "approved copy", "media_ids": [str(swapped.id), gone, str(kept.id)]}]
    db.commit()

    resp = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=_headers(user_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert str(swapped.id) not in [m["id"] for m in body["post_media"]]
    [part] = body["approved_delivery"]["parts"]
    assert part["media_ids"] == [str(swapped.id), gone, str(kept.id)]
    assert [m["id"] for m in part["media"]] == [str(swapped.id), str(kept.id)]
    assert part["media"][0]["public_url"] == "https://cdn.test/swapped.png"


def test_a_published_frozen_row_still_answers_the_order_it_sent(
    client, db, user_token, test_user, test_post, connections
):
    # A TikTok photo delivery confirmed with its photos reordered (dusk before warm), as the
    # publisher leaves it once published: status published, parts_confirmed_at and resolved_parts
    # kept. The card of a delivery that went out draws what it sent, not the draft.
    warm = _media(db, test_user, test_post, "warm.png")
    warm.position = 0
    dusk = _media(db, test_user, test_post, "dusk.png")
    dusk.position = 1
    row = _row(db, test_user, test_post, connections[0], scheduled_at=_future(4), status="published")
    _approved(db, row)
    row.resolved_parts = [{"text": "approved copy", "media_ids": [str(dusk.id), str(warm.id)]}]
    db.commit()

    resp = client.get(f"/api/v1/scheduled-posts/{row.id}", headers=_headers(user_token))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "published"
    assert [m["id"] for m in body["post_media"]] == [str(warm.id), str(dusk.id)]
    [part] = body["approved_delivery"]["parts"]
    assert part["media_ids"] == [str(dusk.id), str(warm.id)]
    assert [m["id"] for m in part["media"]] == [str(dusk.id), str(warm.id)]
