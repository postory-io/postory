"""``post_plan.effective_delivery_plan`` — what one delivery sends, in order, and when.

Preflight, both publishers, the MCP preview and the confirmation fingerprint all
read it, so a plain post must resolve, store and
fingerprint exactly as before delays existed, and every timing, comment or
network setting must be inside what an approval covers.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.services.post_plan import (
    PlannedPart,
    delivery_texts,
    effective_delivery_plan,
    plan_from_snapshot,
    plan_to_snapshot,
    remaining_schedule,
    reply_target,
)
from app.services.publish.preflight import fingerprint_for
from tests.factories import (
    make_bluesky_connection,
    make_connection,
    make_post,
    make_post_segment,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def account(db):
    user = make_user(db)
    return user, make_x_connection(db, user, platform_username="owner")


def _thread(db, user, conn, *, delays=(None,), **kw):
    post = make_post(db, user, content="one", social_connection_id=conn.id, is_thread=bool(delays), **kw)
    for index, delay in enumerate(delays, start=1):
        make_post_segment(db, post, position=index, content=f"part {index + 1}", delay_seconds=delay)
    db.flush()
    db.refresh(post)
    return post


def _prefs(db, user, conn, **kw):
    row = ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id, finisher_enabled=True,
        finisher_text="Follow for more", finisher_min_parts=2, **kw,
    )
    db.add(row)
    db.flush()
    return row


def _fp(parts):
    return fingerprint_for(parts, community_id=None, share_with_followers=True, kind="publish", scheduled_at=None)


# --------------------------------------------------------------------------- #
# plain posts are unchanged
# --------------------------------------------------------------------------- #
def test_a_plain_thread_snapshots_and_fingerprints_as_before(db, account):
    user, conn = account
    post = _thread(db, user, conn, delays=(None,))
    plan = effective_delivery_plan(db, post, conn)

    assert plan == [("one", []), ("part 2", [])]
    assert plan_to_snapshot(plan) == [{"text": "one", "media_ids": []}, {"text": "part 2", "media_ids": []}]
    # The pre-delay fingerprint: the same payload built from plain tuples.
    assert _fp(plan) == _fp([("one", []), ("part 2", [])])


def test_delay_comment_and_network_settings_change_the_fingerprint(db, account):
    user, conn = account
    post = _thread(db, user, conn, delays=(None,))
    base = _fp(effective_delivery_plan(db, post, conn))

    post.segments[0].delay_seconds = 120
    delayed = _fp(effective_delivery_plan(db, post, conn))
    post.segments[0].delay_seconds = 180
    later = _fp(effective_delivery_plan(db, post, conn))
    assert len({base, delayed, later}) == 3

    post.segments[0].delay_seconds = None
    post.first_comment = "link in here"
    commented = _fp(effective_delivery_plan(db, post, conn))
    post.first_comment_delay_seconds = 300
    commented_later = _fp(effective_delivery_plan(db, post, conn))
    assert len({base, commented, commented_later}) == 3

    post.first_comment = None
    post.per_connection_settings = {str(conn.id): {"reply_settings": "following"}}
    gated = effective_delivery_plan(db, post, conn)
    assert gated[0].network_settings == {"reply_settings": "following"}
    assert _fp(gated) != base


# --------------------------------------------------------------------------- #
# the plan
# --------------------------------------------------------------------------- #
def test_delays_follow_the_segments_and_the_comment_answers_part_one(db, account):
    user, conn = account
    post = _thread(db, user, conn, delays=(60, None), first_comment="  more  ",
                   first_comment_delay_seconds=600)
    plan = effective_delivery_plan(db, post, conn)

    assert [p.text for p in plan] == ["one", "part 2", "part 3", "more"]
    assert [p.delay_seconds for p in plan] == [None, 60, None, 600]
    assert [p.kind for p in plan] == ["thread", "thread", "thread", "comment"]
    assert plan[-1].reply_to == "root"
    # Round trip through the stored shape.
    restored = plan_from_snapshot(plan_to_snapshot(plan))
    assert plan_to_snapshot(restored) == plan_to_snapshot(plan)
    assert delivery_texts(db, post, conn) == ["one", "part 2", "part 3", "more"]


def test_the_finisher_needs_its_minimum_parts_and_comes_before_the_comment(db, account):
    user, conn = account
    _prefs(db, user, conn, finisher_delay_seconds=120)
    single = make_post(db, user, content="solo", social_connection_id=conn.id, first_comment="c")
    assert [p.kind for p in effective_delivery_plan(db, single, conn)] == ["thread", "comment"]

    thread = _thread(db, user, conn, delays=(None,), first_comment="c")
    plan = effective_delivery_plan(db, thread, conn)
    assert [p.kind for p in plan] == ["thread", "thread", "finisher", "comment"]
    assert plan[2].text == "Follow for more" and plan[2].delay_seconds == 120
    assert plan[2].reply_to == "previous"


def test_a_disabled_or_empty_finisher_adds_nothing(db, account):
    user, conn = account
    prefs = _prefs(db, user, conn)
    thread = _thread(db, user, conn, delays=(None,))
    prefs.finisher_enabled = False
    assert len(effective_delivery_plan(db, thread, conn)) == 2
    prefs.finisher_enabled, prefs.finisher_text = True, "   "
    assert len(effective_delivery_plan(db, thread, conn)) == 2


def test_an_account_override_replaces_or_removes_the_comment(db, account):
    user, conn = account
    post = make_post(db, user, content="p", social_connection_id=conn.id, first_comment="shared")
    post.per_connection_settings = {str(conn.id): {"comment_override": "mine"}}
    assert effective_delivery_plan(db, post, conn)[-1].text == "mine"
    post.per_connection_settings = {str(conn.id): {"comment_override": ""}}
    assert len(effective_delivery_plan(db, post, conn)) == 1


def test_ghost_reply_and_non_chain_networks_get_no_extras(db, account):
    user, conn = account
    _prefs(db, user, conn)
    thread = _thread(db, user, conn, delays=(None,), first_comment="c")
    assert len(effective_delivery_plan(db, thread, conn, is_ghost=True)) == 1

    reply = _thread(db, user, conn, delays=(None,), first_comment="c", reply_to_platform_post_id="999")
    assert [p.kind for p in effective_delivery_plan(db, reply, conn)] == ["thread", "thread"]

    linkedin = make_connection(db, user, platform="linkedin")
    post = make_post(db, user, content="p", social_connection_id=linkedin.id, first_comment="c")
    assert len(effective_delivery_plan(db, post, linkedin)) == 1
    # Never silently: the content gates read the comment the plan drops, and a
    # post only for LinkedIn is refused for it.
    from app.services.post_delivery_validation import collect_part_issues

    issues = collect_part_issues(post, linkedin, delivery_texts(db, post, linkedin))
    assert [(i.code, i.fields["capability"]) for i in issues] == [("capability_unsupported", "first_comment")]


def test_network_settings_hold_only_non_defaults_of_part_one(db):
    user = make_user(db)
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, content="p", social_connection_id=conn.id, is_thread=True)
    make_post_segment(db, post, position=1, content="two")
    db.refresh(post)
    post.per_connection_settings = {str(conn.id): {
        "reply_gate": "custom", "reply_allow": ["following"], "allow_quotes": True, "is_ghost": False,
    }}
    plan = effective_delivery_plan(db, post, conn)
    assert plan[0].network_settings == {"reply_allow": ["following"], "reply_gate": "custom"}
    assert plan[1].network_settings is None
    assert plan_to_snapshot(plan)[0]["network_settings"] == plan[0].network_settings
    # All defaults: nothing frozen, the snapshot stays plain.
    post.per_connection_settings = {str(conn.id): {"reply_gate": "everyone"}}
    assert "network_settings" not in plan_to_snapshot(effective_delivery_plan(db, post, conn))[0]


def test_an_explicit_post_type_is_frozen_even_when_it_is_the_default(db):
    """An Instagram post the user set to Post keeps "post" in its frozen
    settings: dropped as a default, the send would follow its media and go out
    as a carousel. Unset, nothing is frozen."""
    user = make_user(db)
    conn = make_connection(db, user, platform="instagram", platform_username="shop")
    post = make_post(db, user, content="p", social_connection_id=conn.id)
    post.per_connection_settings = {str(conn.id): {"post_type": "post"}}
    plan = effective_delivery_plan(db, post, conn)
    assert plan[0].network_settings == {"post_type": "post"}
    post.per_connection_settings = {str(conn.id): {"collaborators": []}}
    assert effective_delivery_plan(db, post, conn)[0].network_settings is None


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #
def test_reply_target_and_remaining_schedule():
    comment = PlannedPart("c", [], kind="comment", reply_to="root")
    assert reply_target(PlannedPart("a", []), [], "777") == "777"
    assert reply_target(PlannedPart("b", []), ["1", "2"], None) == "2"
    assert reply_target(comment, ["1", "2"], None) == "1"

    at = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
    snapshot = [
        {"text": "a", "media_ids": []},
        {"text": "b", "media_ids": [], "delay_seconds": 60},
        {"text": "c", "media_ids": [], "kind": "comment", "reply_to": "root", "delay_seconds": 120},
    ]
    assert remaining_schedule(snapshot, 1, at) == [
        {"n": 2, "kind": "thread", "at": at.isoformat()},
        {"n": 3, "kind": "comment", "at": (at + timedelta(seconds=120)).isoformat()},
    ]
    assert remaining_schedule(snapshot, 3, at) == []
    assert remaining_schedule(snapshot, 1, None) == []
