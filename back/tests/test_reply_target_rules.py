"""A post may answer a received reply — and only when every rule says so.

Package 6-P1. Two halves, deliberately separate:

* the PURE rules (``post_delivery_validation``) — X only, no community, one
  part — which touch no database and run on every delivery path already;
* the DB rules (``publish/reply_target``) — the target is a received reply of
  THIS account, still there, not low-quality, not answered and not already
  taken by another live post. HOW MANY replies an account may send is no rule
  of this gate's: the budget moved to ``publish/reply_pacing.py`` when replies
  got their own lane, so its 50-per-24h cap is proven in
  ``tests/unit/mcp/test_reply_pacing.py`` and nothing here counts deliveries.

Plus the three places the target must NOT leak: a duplicated post never copies
it, the legacy ``/api/accounts/x/publish`` route refuses it outright, and a post
WITHOUT one has to behave exactly as it did before this package existed — which
is what the fingerprint test pins byte for byte.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.post import Post
from app.models.x_import import XImportedReply
from app.models.x_received_reply import XReceivedReply
from app.services import post_delivery_validation as pdv
from app.services.publish import preflight, reply_target
from tests.factories import (
    make_linkedin_connection,
    make_post,
    make_publish_task,
    make_threads_connection,
    make_user,
    make_x_connection,
)

NOW = datetime(2026, 9, 19, 12, 0, tzinfo=timezone.utc)
TARGET = "5001"


# --------------------------------------------------------------------------- #
# Harness
# --------------------------------------------------------------------------- #
@pytest.fixture()
def account(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="7", platform_username="owner")
    return SimpleNamespace(user=user, conn=conn)


def _received(db, conn, pid: str = TARGET, **kw) -> XReceivedReply:
    """One reply somebody left on this account's post."""
    row = XReceivedReply(
        user_id=conn.user_id,
        social_connection_id=conn.id,
        platform_post_id=pid,
        conversation_id=kw.pop("conversation_id", "4000"),
        parent_post_id=kw.pop("parent", "4000"),
        parent_kind="post",
        parent_text="my post",
        root_is_mine=True,
        author_id="900",
        author_username=kw.pop("author_username", "fan"),
        text=kw.pop("text", "nice one!"),
        posted_at=NOW - timedelta(hours=3),
        permalink=kw.pop("permalink", None),
        **kw,
    )
    db.add(row)
    db.flush()
    return row


def _reply_post(db, user, conn, *, target: str, status: str = "draft") -> Post:
    return make_post(
        db,
        user,
        content="thanks!",
        status=status,
        social_connection_id=conn.id,
        reply_to_platform_post_id=target,
        reply_to_author_username="fan",
        reply_to_text="nice one!",
    )


def _codes(issues) -> list[str]:
    return [issue.code for issue in issues]


# --------------------------------------------------------------------------- #
# The pure rules — no database
# --------------------------------------------------------------------------- #
def test_a_post_without_a_target_gains_no_reply_issue_at_all(db, account):
    """The byte-for-byte promise: nothing about an ordinary post changes.

    Both shapes matter — a real row whose column is NULL, and the lightweight
    stand-in some callers pass, which has no such attribute at all.
    """
    post = make_post(db, account.user, social_connection_id=account.conn.id)
    stand_in = SimpleNamespace(id=uuid.uuid4(), per_connection_settings={}, community_id=None)

    for subject in (post, stand_in):
        assert pdv._collect_reply_target_issues(subject, account.conn, ["one"]) == []

    issues = pdv.collect_part_issues(post, account.conn, ["one"])
    assert [c for c in _codes(issues) if c.startswith("reply_")] == []


def test_x_threads_and_bluesky_answer_replies_linkedin_does_not(db, account):
    """Threads and Bluesky answer the replies they received."""
    threads = make_threads_connection(db, account.user)
    post = _reply_post(db, account.user, account.conn, target=TARGET)
    assert "reply_platform_unsupported" not in _codes(
        pdv.collect_part_issues(post, threads, ["thanks!"])
    )

    issues = pdv.collect_part_issues(post, make_linkedin_connection(db, account.user), ["thanks!"])

    first = [i for i in issues if i.code == "reply_platform_unsupported"][0]
    assert first.http_status == 400
    assert "LinkedIn cannot answer a received reply" in first.message


def test_a_community_and_a_reply_cannot_be_sent_together(db, account):
    post = _reply_post(db, account.user, account.conn, target=TARGET)
    post.community_id = "c-1"
    db.flush()

    issues = pdv.collect_part_issues(post, account.conn, ["thanks!"])

    assert "reply_with_community" in _codes(issues)


def test_a_reply_is_one_part_never_a_thread(db, account):
    post = _reply_post(db, account.user, account.conn, target=TARGET)

    issues = pdv.collect_part_issues(post, account.conn, ["thanks!", "and also"])

    assert "reply_multipart" in _codes(issues)


def test_the_reply_rules_are_checked_last_so_issues_zero_is_unchanged(db, account):
    """``issues[0]`` is the exception the old raise-on-first code raised."""
    post = _reply_post(db, account.user, account.conn, target=TARGET)

    issues = pdv.collect_part_issues(
        post, account.conn, ["see https://example.com", "second"]
    )

    assert issues[0].code == "reply_multipart"
    assert "reply_multipart" in _codes(issues)


# --------------------------------------------------------------------------- #
# The DB rules
# --------------------------------------------------------------------------- #
def test_a_stored_received_reply_of_this_account_resolves(db, account):
    _received(db, account.conn)

    target = reply_target.resolve(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert target.platform_post_id == TARGET
    assert target.author_username == "fan"
    assert target.text == "nice one!"
    assert target.permalink == "https://x.com/fan/status/5001"
    assert target.to_dict() == {
        "id": TARGET,
        "url": "https://x.com/fan/status/5001",
        "author": "fan",
        "text": "nice one!",
    }


def test_a_reply_this_account_never_received_is_not_found(db, account):
    """Another user's account received it — this one may not answer it."""
    other = make_user(db)
    other_conn = make_x_connection(db, other, platform_user_id="8", platform_username="other")
    _received(db, other_conn)

    with pytest.raises(reply_target.ReplyTargetRefused) as excinfo:
        reply_target.resolve(db, account.conn, TARGET, user_id=account.user.id)

    assert excinfo.value.code == "reply_target_not_found"
    assert excinfo.value.as_http().status_code == 404


def test_a_reply_postory_holds_without_an_x_id_cannot_be_answered(db, account):
    """``upe:<uuid>`` rows (the legacy backfill) carry OUR id, not X's.

    X would refuse ``in_reply_to_tweet_id`` at delivery, after the user had
    approved it — so the refusal is here. The row is also already answered, which
    pins the ORDER: identity beats every rule about state, because "answer it on
    X instead" is the only way forward this row will ever have.
    """
    _received(db, account.conn, "upe:7f2c", answered_reply_id="9001", answered_at=NOW)

    issues = reply_target.collect_issues(
        db, account.conn, "upe:7f2c", user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_unavailable"]
    assert issues[0].http_status == 409
    assert "without its X id" in issues[0].message


def test_a_tombstoned_reply_is_refused(db, account):
    _received(db, account.conn, unavailable_at=NOW)

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_unavailable"]
    assert issues[0].http_status == 409


def test_a_low_quality_reply_is_refused(db, account):
    _received(db, account.conn, section="LowQuality")

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_low_quality"]


def test_a_reply_the_walk_saw_answered_is_refused(db, account):
    _received(db, account.conn, answered_reply_id="9001", answered_at=NOW)

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_answered"]
    assert issues[0].message == "You have already answered that reply."


def test_an_archived_answer_of_ours_also_counts_as_answered(db, account):
    """``received_read.unanswered_clause``'s second half, reused not restated."""
    _received(db, account.conn)
    db.add(
        XImportedReply(
            user_id=account.user.id,
            social_connection_id=account.conn.id,
            platform_post_id="9002",
            text="already said thanks",
            posted_at=NOW - timedelta(hours=1),
            parent_post_id=TARGET,
            parent_text="nice one!",
            parent_author_username="fan",
            permalink="https://x.com/owner/status/9002",
        )
    )
    db.flush()

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_answered"]


def test_a_draft_already_holding_the_target_takes_it(db, account):
    _received(db, account.conn)
    _reply_post(db, account.user, account.conn, target=TARGET)

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert _codes(issues) == ["reply_target_taken"]


def test_the_post_being_checked_never_collides_with_itself(db, account):
    _received(db, account.conn)
    post = _reply_post(db, account.user, account.conn, target=TARGET)

    assert reply_target.collect_post_issues(
        db, post, account.conn, user_id=account.user.id
    ) == []


def test_a_post_whose_every_delivery_died_releases_the_target(db, account):
    """A dead row must not sit on a target for ever — write a new answer."""
    _received(db, account.conn)
    dead = _reply_post(db, account.user, account.conn, target=TARGET)
    make_publish_task(
        db, account.user, post=dead, connection=account.conn, status="failed"
    )

    issues = reply_target.collect_issues(
        db, account.conn, TARGET, user_id=account.user.id
    )

    assert issues == []


def test_an_ordinary_post_never_reaches_the_db_rules(db, account):
    """The guard that keeps this whole module off every non-reply publish."""
    post = make_post(db, account.user, social_connection_id=account.conn.id)

    assert reply_target.collect_post_issues(
        db, post, account.conn, user_id=account.user.id
    ) == []
    assert reply_target.collect_issues(
        db, account.conn, None, user_id=account.user.id
    ) == []
    reply_target.require_post_target(db, post, account.conn, user_id=account.user.id)


def test_require_post_target_raises_the_first_refusal(db, account):
    _received(db, account.conn, unavailable_at=NOW)
    post = _reply_post(db, account.user, account.conn, target=TARGET)

    with pytest.raises(HTTPException) as excinfo:
        reply_target.require_post_target(
            db, post, account.conn, user_id=account.user.id
        )

    assert excinfo.value.status_code == 409
    # Still an HTTPException for every web caller, with the same detail — and it
    # carries the typed issue, which is the only thing that lets the MCP seam
    # answer `reply_target_unavailable` instead of a bare `conflict`.
    assert isinstance(excinfo.value, reply_target.ReplyTargetHTTPException)
    assert excinfo.value.issue.code == "reply_target_unavailable"
    assert excinfo.value.detail == excinfo.value.issue.message


# --------------------------------------------------------------------------- #
# attach / read
# --------------------------------------------------------------------------- #
def test_attach_writes_the_snapshot_and_read_target_gives_it_back(db, account):
    _received(db, account.conn)
    post = make_post(db, account.user, social_connection_id=account.conn.id)

    resolved = reply_target.resolve(
        db, account.conn, TARGET, user_id=account.user.id
    )
    reply_target.attach(post, resolved)
    db.flush()

    assert post.reply_to_platform_post_id == TARGET
    assert post.reply_to_author_username == "fan"
    assert post.reply_to_text == "nice one!"
    assert reply_target.read_target(post) == resolved.to_dict()
    assert reply_target.read_target(make_post(db, account.user)) is None


def test_a_target_with_no_author_still_has_a_usable_url():
    assert reply_target.permalink_for("77", None) == "https://x.com/i/web/status/77"


# --------------------------------------------------------------------------- #
# The target must not leak
# --------------------------------------------------------------------------- #
def test_a_duplicated_post_does_not_copy_the_reply_target(db, account):
    from app.services.posts.duplicate import duplicate_post

    source = _reply_post(db, account.user, account.conn, target=TARGET)
    db.commit()

    result = duplicate_post(db, account.user, source.id)

    assert result.post.reply_to_platform_post_id is None
    assert result.post.reply_to_author_username is None
    assert result.post.reply_to_text is None
    assert result.post.content == source.content


async def test_the_legacy_x_publish_route_refuses_a_reply(db, account):
    """That route calls the connector directly — none of the rules above run."""
    from app.api.routes import connectors as connector_routes
    from app.schemas.connectors import XPublishRequest

    post = _reply_post(db, account.user, account.conn, target=TARGET)
    db.flush()

    with pytest.raises(HTTPException) as excinfo:
        await connector_routes.x_publish(
            XPublishRequest(
                text="thanks!", connection_id=account.conn.id, post_id=post.id
            ),
            account.user,
            db,
        )

    assert excinfo.value.status_code == 400
    assert "answers a reply" in excinfo.value.detail


def test_the_web_post_response_exposes_the_target_read_only(db, account):
    from app.services.posts.serialize import post_to_response

    reply = _reply_post(db, account.user, account.conn, target=TARGET)
    plain = make_post(db, account.user, social_connection_id=account.conn.id)
    db.flush()

    assert post_to_response(reply, account.conn).reply_to.model_dump() == {
        "id": TARGET,
        "url": "https://x.com/fan/status/5001",
        "author": "fan",
        "text": "nice one!",
    }
    assert post_to_response(plain, account.conn).reply_to is None


# --------------------------------------------------------------------------- #
# The approval fingerprint
# --------------------------------------------------------------------------- #
def _legacy_fingerprint(parts, *, community_id, share_with_followers, kind, scheduled_at):
    """The hash exactly as it was computed before replies existed."""
    payload = [
        [
            {"text": text, "media_ids": [str(v) for v in (media_ids or [])]}
            for text, media_ids in parts
        ],
        [community_id, bool(share_with_followers), kind, scheduled_at],
    ]
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def test_a_post_without_a_target_fingerprints_exactly_as_before():
    parts = [("hello", []), ("world", ["m-1"])]

    assert preflight.fingerprint_for(
        parts,
        community_id=None,
        share_with_followers=True,
        kind="publish",
        scheduled_at=None,
    ) == _legacy_fingerprint(
        parts,
        community_id=None,
        share_with_followers=True,
        kind="publish",
        scheduled_at=None,
    )


def test_an_approval_for_a_top_level_post_cannot_be_replayed_for_a_reply():
    parts = [("hello", [])]
    common = dict(
        community_id=None, share_with_followers=True, kind="publish", scheduled_at=None
    )

    top_level = preflight.fingerprint_for(parts, **common)
    to_target = preflight.fingerprint_for(parts, reply_to=TARGET, **common)
    to_other = preflight.fingerprint_for(parts, reply_to="5002", **common)

    assert len({top_level, to_target, to_other}) == 3
