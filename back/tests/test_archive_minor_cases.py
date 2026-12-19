"""The archive's smaller cases.

The archive reads what it cancels after the post's lock, so a delivery added between is named.
A Remove whose session write fails leaves no post archived and no publish cancelled.
A card's in-flight refusal answers "archived" only when it archived the post.
The archive offer's calendar entry for a board card cancels the card's shadow delivery too.
Two posts the archive offer left for the same reason are each named.
/04/05: a copy of a post that went out — a part-2 redraw, a photo already there, a failure part-way.
An image for a post that went out since the board was read goes on a new draft, unrefused.
/04: "keep it under N" is a cap, not a length to reach; a refusal still reports the turn's media changes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_post, make_publish_task, make_scheduled_post, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post, make_session_state  # noqa: F401
from tests.factories.credits import make_credit_purchase
from tests.factories.posts import make_post_media, make_post_segment
from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.images import image_bytes
from app.agents.graph.reply_language import unmark  # code's quote marks

pytestmark = pytest.mark.integration

LATER = timedelta(days=1)


def _card(db, user, *, link: str, post_status: str = "scheduled", row_status: str | None = "pending"):
    x = make_x_connection(db, user)
    make_credit_purchase(db, user, credits=50)
    post = make_post(db, user, content="hello", status=post_status, social_connection_id=x.id)
    row = make_scheduled_post(db, user, post, x, status=row_status,
                              scheduled_at=datetime.now(timezone.utc) + LATER) if row_status else None
    db.commit()
    card = make_session_post(post="hello", social_connection_id=str(x.id), **{link: str(post.id)})
    return card, post, row, x



def test_the_archive_holds_the_posts_lock_when_it_reads_what_it_cancels(db, user, monkeypatch):
    from app.services import studio_archive
    from app.services.posts import locking

    _card_, draft, row, _x = _card(db, user, link="saved_draft_id")
    order = []
    real_lock, real_queued = locking.lock_post, studio_archive._queued
    monkeypatch.setattr(locking, "lock_post", lambda *a, **k: order.append("lock") or real_lock(*a, **k))
    monkeypatch.setattr(studio_archive, "_queued", lambda *a, **k: order.append("read") or real_queued(*a, **k))

    result = studio_archive.archive_post(db, user, draft.id)

    assert result.ok and order[:2] == ["lock", "read"]
    assert [q["scheduled_post_id"] for q in result.params["cancelled"]] == [str(row.id)]



def test_a_remove_whose_session_write_fails_puts_its_publish_back(client, db, fake_adk, user, as_user, fake_redis,
                                                                  monkeypatch):
    from app.services.sessions import post_archive

    card, draft, row, _x = _card(db, user, link="saved_draft_id")
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], _user_id=str(user.id)))

    async def lost(**_kw):
        return None

    monkeypatch.setattr(post_archive, "update_session_state", lost)
    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 500
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "pending"  # was: cancelled, the card still on the board
    assert db.get(Post, draft.id).status == "scheduled"



def test_a_card_whose_archived_post_is_publishing_now_is_refused(client, db, fake_adk, user, as_user, fake_redis):
    card, draft, _row, x = _card(db, user, link="saved_draft_id", post_status="archived", row_status=None)
    make_publish_task(db, user, post=draft, connection=x, status="pending")
    db.commit()
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[card], _user_id=str(user.id)))

    resp = client.delete(f"/api/sessions/{sid}/posts/{card['id']}", headers=as_user)

    assert resp.status_code == 409, resp.text  # was: 200, the card archived while it went out
    assert [p["id"] for p in fake_adk.raw_state(user.id, sid)["posts"]] == [card["id"]]



def test_the_offers_calendar_entry_for_a_card_cancels_its_shadows_delivery_and_restore_rearms(db, user, fake_redis):
    from app.agents.graph.pipeline.archive_offer import archive_confirmed_node, calendar_entry
    from app.agents.graph.pipeline.manage_archive import restore_saved
    from app.agents.shared.constants import PREV_ARCHIVE_OFFER_KEY, TURN_OFFER_ID_KEY

    card, shadow, shadow_row, x = _card(db, user, link="db_post_id")
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    card["saved_draft_id"] = str(draft.id)
    entry = calendar_entry({"post_id": str(draft.id), "preview": "hello", "kind": "draft"})
    state = {"posts": [card], "archived_posts": [], "_session_id": "s", "_user_id": str(user.id),
             TURN_OFFER_ID_KEY: "o1", PREV_ARCHIVE_OFFER_KEY: {"offer_id": "o1", "kind": "manage", "posts": [entry]}}

    asyncio.run(archive_confirmed_node(FakeCtx(state), None))

    db.expire_all()
    assert db.get(Post, draft.id).status == "archived"
    assert db.get(ScheduledPost, shadow_row.id).status == "cancelled"  # was: pending — it went out
    archived = state["archived_posts"][0]
    assert archived["cancelled_delivery_ids"] == [str(shadow_row.id)]
    assert archived["cancelled_delivery_post_ids"] == [str(draft.id), str(shadow.id)]

    state["posts"], state["archived_posts"] = [archived], []  # "restore it"
    asyncio.run(restore_saved(state, [card["id"]]))
    db.expire_all()
    assert db.get(ScheduledPost, shadow_row.id).status == "pending"
    assert db.get(Post, draft.id).status == "draft"



def test_two_posts_the_offer_left_are_each_named():
    from app.agents.graph.schedule_refusals import refusal_line

    lines = {unmark(refusal_line({}, {"op": "delete", "ok": False, "code": "post_archived", "params": {"preview": p}}, False))
             for p in ("Launch day", "Pricing notes")}

    assert lines == {"“Launch day” is already in your Archive, so I left it alone.",
                     "“Pricing notes” is already in your Archive, so I left it alone."}



def _stored_media(db, post: Post, **kw) -> PostMedia:
    """A post image whose bytes are in (fake) storage, so a copy of the post copies it."""
    from app.services import r2_storage

    media = make_post_media(db, post, **kw)
    r2_storage.upload_bytes(media.r2_key, image_bytes(media.id.hex), media.mime_type)
    return media


def _went_out(db, user, post: Post) -> None:
    make_scheduled_post(db, user, post, make_x_connection(db, user), status="published")
    post.status = "archived"
    db.commit()


def test_a_part_2_redraw_on_a_copy_takes_that_images_place_and_keeps_part_1(db, user, r2):
    from app.services.chat_attachments.new_draft import copy_with_room
    from app.services.posts.media_from_url import _existing_part_media

    shadow = make_post(db, user, content="part one", status="session_shadow", is_thread=True)
    segment = make_post_segment(db, shadow, content="part two", position=1)
    for i in range(4):  # X's limit on part 1
        _stored_media(db, shadow, position=i)
    redrawn = _stored_media(db, shadow, segment_id=segment.id)
    _went_out(db, user, shadow)
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x", parts=["part one", "part two"])

    _board, target, swap = copy_with_room(db, user, {"posts": [card]}, card, platform="x", replacing=redrawn.id)

    assert swap is not None and db.get(PostMedia, swap).copied_from_id == redrawn.id  # was: None
    db.refresh(target)
    assert len(_existing_part_media(db, target, 1)) == 4  # was: 3 — part 1 lost an image for nothing


def test_a_photo_the_copy_already_holds_takes_no_image_off_it(db, user, r2):
    from app.services.chat_attachments.attach import attach_photos
    from app.services.chat_attachments.post_attach import _attach
    from tests.unit.agents.test_chat_photos_on_posts import SID, _photos, _registry

    rows = _photos(db, user, 4)
    shadow = make_post(db, user, content="went out", status="session_shadow")
    db.commit()
    attach_photos(db, user, {}, make_session_post(db_post_id=str(shadow.id)), list(enumerate(rows, 1)), platform="x")
    _went_out(db, user, shadow)
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    state = {**_registry(rows), "_user_id": str(user.id), "posts": [card]}

    target_id, _created, added, made, _why = _attach(db, user, state, SID, card, rows[0].id, 1)

    assert made is not None and not added
    assert db.query(PostMedia).filter(PostMedia.post_id == target_id).count() == 4  # was: 3


def test_a_copy_that_fails_part_way_leaves_no_draft_behind(db, user, r2, monkeypatch):
    from app.services.chat_attachments import attach, new_draft

    shadow = make_post(db, user, content="went out", status="session_shadow")
    _stored_media(db, shadow)
    _went_out(db, user, shadow)
    card = make_session_post(id="a", db_post_id=str(shadow.id), content_platform="x")
    before = db.query(Post).filter(Post.user_id == user.id).count()

    def broken(*_a, **_k):
        raise RuntimeError("storage down")

    monkeypatch.setattr(attach, "card_target", broken)  # after the copy is made
    with pytest.raises(RuntimeError):
        new_draft.copy_with_room(db, user, {"posts": [card]}, card, platform="x")

    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == before  # was: a stray copy



def test_the_planner_draws_for_a_full_post_that_went_out_since_the_board_was_read(monkeypatch):
    from app.agents.graph.pipeline import image_offer_card, post_media
    from app.services.chat_attachments import attach, new_draft

    post = {"id": "a", "db_post_id": "00000000-0000-0000-0000-000000000001", "content_platform": "x",
            "placement": {"state": "scheduled"}}  # stale: it went out since
    state = {"_user_id": "00000000-0000-0000-0000-000000000002", "social_connection_platform": "x", "posts": [post]}
    full = attach.photo_limit("x")
    monkeypatch.setattr(post_media, "stashed", lambda _s: {"a": [{"id": f"m{i}", "type": "image"} for i in range(full)]})

    monkeypatch.setattr(new_draft, "closed_why", lambda *_a: None)
    assert image_offer_card.room_on(state, post, None)[2] is True  # still on the board: full, refused
    monkeypatch.setattr(new_draft, "closed_why", lambda *_a: new_draft.PUBLISHED)
    assert image_offer_card.room_on(state, post, None) == (None, None, False)  # was: refused



@pytest.mark.parametrize("is_max", [False, True])
def test_a_ceiling_is_no_length_to_reach_and_a_refusal_says_the_media_change(monkeypatch, is_max):
    from app.agents.graph.pipeline import edits
    from app.agents.graph.pipeline.post_photos import ATTACH_NOTES_KEY
    from app.agents.graph.pipeline.schemas import EditOperation, EditPlan

    plan = EditPlan(operations=[EditOperation(post_id="p1", op="rewrite", instruction="Keep it short")],
                    user_char_limit=1000, char_limit_quote="1000", char_limit_is_max=is_max)
    state = {"posts": [{"id": "p1", "post": "x" * 290, "parts": None, "content_platform": "bluesky"}],
             "social_connection_platform": "bluesky"}
    asked = []

    async def resolved(ctx, _input):
        ctx.state[ATTACH_NOTES_KEY] = ["Photo 1 is on post 1."]
        return plan, None

    def refuse(_state, requested, _ops):
        asked.append(requested)
        return "Bluesky allows 300 characters. Nothing was changed."

    monkeypatch.setattr(edits, "resolve_edit_plan", resolved)
    monkeypatch.setattr(edits, "unreachable_length", lambda s, r, o: refuse(s, r, o) if r else None)
    monkeypatch.setattr(edits, "run_in_post_order", _stop)

    if is_max:  # "under 1000" on a 290-character Bluesky post was refused as "can't be made 1,000"
        with pytest.raises(_Stopped):
            asyncio.run(edits.edit_dispatch_node(FakeCtx(state), plan))
        assert asked == []
        return
    error = asyncio.run(edits.edit_dispatch_node(FakeCtx(state), plan)).output["error"]
    assert asked == [1000]
    # The photo the turn put on is said, and only the text is unchanged (was: "Nothing was changed.")
    assert error == "Photo 1 is on post 1. Bluesky allows 300 characters. Its text was not changed."


class _Stopped(Exception):
    pass


async def _stop(*_a, **_k):
    raise _Stopped()
