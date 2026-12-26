"""``create_draft`` ``posts`` and ``scheduled_at``: several posts,
and their schedules, in ONE call.

A user's claude.ai walk: "write 3 posts and schedule them on
X, Bluesky, LinkedIn" made 3 ``create_draft`` + 3 ``schedule_draft`` calls,
six cards. What would be invisible if it broke:

* 3 posts x 3 accounts is one call: 3 drafts, 9 deliveries, the price of 9,
  each time also on the user's clock;
* a refusal found before writing (an unknown account, a time out of the
  window, the balance for every delivery, an 11th post) names its post and
  saves nothing;
* a delivery refused when it is checked (the pace) is that line alone: its
  draft is saved, the rest are queued;
* a retry with the same key creates nothing new;
* WRITE is counted per post, plus one for the schedule batch;
* one post with ``scheduled_at`` is one call too (no ``schedule_draft``).

The tools open their own ``SessionLocal`` on this test's connection, so
``db.expire_all()`` is how this session sees what they wrote.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_bluesky_connection,
    make_credit_purchase,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import _error
from tests.factories.credits import grant_channels

pytestmark = pytest.mark.db


@pytest.fixture()
def trio(db, monkeypatch):
    """X, Threads and Bluesky accounts, credits, the user's clock in Warsaw."""
    user = make_user(db)
    user.calendar_preferences = {"tz": "Europe/Warsaw"}
    db.flush()
    make_credit_purchase(db, user, credits=100)
    for _ in range(2):  # bought slots, so no account is `connection_suspended`
        grant_channels(db, user)
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x", created_at=at)
    threads = make_threads_connection(db, user, platform_username="me_threads",
                                      created_at=at + timedelta(seconds=1))
    bluesky = make_bluesky_connection(db, user, platform_username="me.bsky.social",
                                      created_at=at + timedelta(seconds=2))
    as_caller(monkeypatch, db, user)
    return SimpleNamespace(user=user, all=[str(x.id), str(threads.id), str(bluesky.id)], x=x)


def _at(days: int, hour: int = 10) -> str:
    """``days`` from now at ``hour``:00 on the user's (Warsaw, +01:00 in winter) clock."""
    day = (datetime.now(timezone.utc) + timedelta(days=days)).date()
    return f"{day.isoformat()}T{hour:02d}:00:00+01:00"


async def _create(**kw):
    from app.mcp.tools_drafts import create_draft

    return await create_draft(**kw)


async def _refused(**kw) -> dict:
    with pytest.raises(ToolError) as raised:
        await _create(**kw)
    return _error(raised)


def _rows(db, user):
    db.expire_all()
    posts = db.query(Post).filter(Post.user_id == user.id).all()
    rows = db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id).all()
    return posts, rows


async def test_posts_without_a_time_are_saved_as_drafts(db, fake_redis, trio):
    body = await _create(
        connection_ids=[str(trio.x.id)],
        posts=[{"parts": [{"text": "one"}]}, {"parts": [{"text": "two"}], "labels": ["Own"]}],
    )

    assert [d["status"] for d in body["drafts"]] == ["draft", "draft"]
    assert "deliveries" not in body and body["saved"] == 2
    assert body["drafts"][1]["labels"] == ["Own"]
    posts, rows = _rows(db, trio.user)
    assert len(posts) == 2 and rows == []


async def test_a_posts_own_connection_id_is_its_account(db, fake_redis, trio):
    """(call:3515): taken per post as the call takes it — folded into that
    post's ``connection_ids``, first (the primary) when both are sent."""
    x, threads, bluesky = trio.all
    body = await _create(
        posts=[
            {"parts": [{"text": "Alone"}], "connection_id": threads},
            {"parts": [{"text": "Both"}], "connection_ids": [x, bluesky], "connection_id": threads},
            {"parts": [{"text": "Same"}], "connection_ids": [x, bluesky], "connection_id": bluesky},
            {"parts": [{"text": "The call's"}]},
        ],
        connection_id=x,
    )
    db.expire_all()
    posts = [db.get(Post, uuid.UUID(d["id"])) for d in body["drafts"]]
    assert [str(p.social_connection_id) for p in posts] == [threads, threads, x, x]
    from app.services.post_variants import draft_target_ids

    assert draft_target_ids(posts[0]) == [threads]
    assert set(draft_target_ids(posts[1])) == {threads, x, bluesky}
    assert set(draft_target_ids(posts[2])) == {x, bluesky}


async def test_a_posts_bad_connection_id_names_its_post(db, fake_redis, trio):
    refusal = await _refused(posts=[{"parts": [{"text": "A"}], "connection_id": "nope"}])
    assert "posts[0]" in refusal["message"] and "nope" not in refusal["message"]


def test_an_unknown_field_of_a_nested_object_is_answered_with_the_fields_it_takes():
    import json

    from fastmcp.exceptions import ValidationError

    from app.mcp.input_validation import validate_tool_arguments

    def refusal(**arguments):
        with pytest.raises(ValidationError) as exc:
            validate_tool_arguments("create_draft", arguments)
        assert "sekret" not in str(exc.value)
        return json.loads(str(exc.value))

    body = refusal(posts=[{"parts": [{"text": "A"}], "sekret": 1}])
    assert body["issues"] == [{"field": "posts.0.unknown_field", "code": "extra_forbidden"}]
    # Advertised names only: the accepted `connection_id` alias is not one.
    assert body["hint"] == (
        "`posts.0` takes: parts, connection_ids, labels, first_comment, scheduled_at, post_type, network_settings, "
        "asset_ids."
    )
    assert refusal(posts=[{"parts": [{"text": "A", "sekret": 1}]}])["hint"] == (
        "`posts.0.parts.0` takes: text, delay_seconds.")
    # The top level too: the tool's advertised parameters (call:3760).
    top = refusal(sekret=1)
    assert top["issues"] == [{"field": "unknown_field", "code": "extra_forbidden"}]
    assert top["hint"].startswith("`create_draft` takes: ") and "connection_ids" in top["hint"]
    validate_tool_arguments("create_draft", {"posts": [{"parts": [{"text": "A"}], "connection_id": "x"}]})


async def test_an_unknown_account_in_one_post_refuses_the_batch_naming_it(db, fake_redis, trio):
    refused = await _refused(
        posts=[
            {"parts": [{"text": "fine"}], "connection_ids": [str(trio.x.id)], "scheduled_at": _at(2)},
            {"parts": [{"text": "bad"}], "connection_ids": [str(uuid.uuid4())], "scheduled_at": _at(3)},
        ],
    )

    assert refused["code"] == "not_found"
    assert refused["message"].startswith("posts[1]: ") and refused["post"] == 1
    assert _rows(db, trio.user) == ([], [])


async def test_a_time_out_of_the_window_refuses_before_anything_is_saved(db, fake_redis, trio):
    soon = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    refused = await _refused(
        connection_ids=[str(trio.x.id)],
        posts=[{"parts": [{"text": "a"}], "scheduled_at": _at(2)}, {"parts": [{"text": "b"}], "scheduled_at": soon}],
    )

    assert refused["code"] == "invalid_argument"
    assert refused["message"].startswith("posts[1]: scheduled_at is more than 2 hours in the past")
    assert _rows(db, trio.user) == ([], [])


async def test_more_than_ten_posts_is_refused_with_the_split_instruction(db, fake_redis, trio):
    refused = await _refused(posts=[{"parts": [{"text": f"p{i}"}]} for i in range(11)])

    assert refused["code"] == "invalid_argument" and "Split more into calls of 10" in refused["message"]
    assert _rows(db, trio.user) == ([], [])


async def test_a_delivery_the_pace_refuses_is_its_line_alone(db, fake_redis, trio, real_mcp_guards):
    same = _at(4)
    body = await _create(
        connection_ids=[str(trio.x.id)],
        posts=[{"parts": [{"text": "first"}], "scheduled_at": same},
               {"parts": [{"text": "second"}], "scheduled_at": same}],
    )

    assert [line["ok"] for line in body["deliveries"]] == [True, False]
    assert body["deliveries"][1]["error"]["code"] == "posting_too_often"
    assert (body["scheduled"], body["refused"]) == (1, 1)
    assert [d["status"] for d in body["drafts"]] == ["scheduled", "draft"]
    posts, rows = _rows(db, trio.user)
    assert len(posts) == 2 and len(rows) == 1


async def test_a_retry_with_the_same_key_creates_nothing_new(db, fake_redis, trio):
    key = str(uuid.uuid4())
    call = dict(
        connection_ids=trio.all, idempotency_key=key,
        posts=[{"parts": [{"text": f"retry {i}"}], "scheduled_at": _at(2 + i)} for i in range(2)],
    )
    first = await _create(**call)
    again = await _create(**call)

    assert again["replayed"] is True
    assert [d["id"] for d in again["drafts"]] == [d["id"] for d in first["drafts"]]
    assert [line["scheduled_post_id"] for line in again["deliveries"]] == [
        line["scheduled_post_id"] for line in first["deliveries"]
    ]
    assert "credits" not in again
    posts, rows = _rows(db, trio.user)
    assert len(posts) == 2 and len(rows) == 6


async def test_write_is_counted_per_post_and_once_for_the_schedule(db, fake_redis, trio):
    from app.mcp.ratelimit import RateClass, peek

    counts = peek(trio.user.id, RateClass.WRITE)
    await _create(
        connection_ids=[str(trio.x.id)],
        posts=[{"parts": [{"text": f"w{i}"}], "scheduled_at": _at(2 + i)} for i in range(3)],
    )
    after = peek(trio.user.id, RateClass.WRITE)

    # 3 posts and one schedule batch: 4 WRITE, the call's own (the registry's)
    # and 3 more taken inside — what 3 create_draft and 1 bulk_deliveries take.
    assert {window: after[window] - counts[window] for window in after} == dict.fromkeys(after, 4)


async def test_one_post_with_a_time_is_one_call(db, fake_redis, trio):
    body = await _create(parts=[{"text": "just one"}], connection_ids=trio.all[:2], scheduled_at=_at(2, 9))

    assert body["draft"]["status"] == "scheduled"
    assert [line["ok"] for line in body["deliveries"]] == [True, True]
    assert body["deliveries"][0]["scheduled_at_local"] == _at(2, 9)
    _posts, rows = _rows(db, trio.user)
    assert len(rows) == 2


async def test_parts_beside_posts_is_refused(db, fake_redis, trio):
    refused = await _refused(parts=[{"text": "x"}], posts=[{"parts": [{"text": "y"}]}])

    assert refused["code"] == "invalid_argument"
    assert _rows(db, trio.user) == ([], [])


async def test_the_batch_is_one_card_counting_posts_and_deliveries(db, fake_redis, trio):
    from app.mcp.widgets import payloads_post_cards

    args = dict(connection_ids=trio.all,
                posts=[{"parts": [{"text": f"card {i}"}], "scheduled_at": _at(3 + i)} for i in range(3)])
    body = await _create(**args)
    payload = payloads_post_cards.post_cards_payload("create_draft", body, args, trio.user.id)

    # The template's header for this: "3 posts · 9 deliveries scheduled".
    assert payload["mode"] == "scheduled" and payload["counts"] == {"deliveries": 9}
    assert len(payload["posts"]) == 3 and {c["state"] for c in payload["posts"]} == {"scheduled"}
    assert payload["tz"] == "Europe/Warsaw" and "refused" not in payload


async def test_a_batch_of_drafts_alone_is_a_saved_card(db, fake_redis, trio):
    from app.mcp.widgets import payloads_post_cards

    args = dict(connection_ids=[str(trio.x.id)], posts=[{"parts": [{"text": f"d{i}"}]} for i in range(2)])
    body = await _create(**args)
    payload = payloads_post_cards.post_cards_payload("create_draft", body, args, trio.user.id)

    assert payload["mode"] == "saved" and len(payload["posts"]) == 2


def _batch_call(trio, key: str) -> dict:
    return dict(connection_ids=trio.all, idempotency_key=key,
                posts=[{"parts": [{"text": f"grant {i}"}], "scheduled_at": _at(2 + i)} for i in range(3)])


async def test_a_retry_from_a_new_grant_of_the_user_answers_what_is_queued(db, fake_redis, trio, monkeypatch):
    """A client that reconnected (a new grant) and sends the same
    batch again gets its 9 queued deliveries, not 9 conflicts."""
    from app.mcp.widgets import payloads_post_cards

    call = _batch_call(trio, str(uuid.uuid4()))
    first = await _create(**call)
    as_caller(monkeypatch, db, trio.user)  # the same user, another grant
    again = await _create(**call)

    assert (again["scheduled"], again["refused"]) == (9, 0)
    assert all(line["already_scheduled"] for line in again["deliveries"])
    assert [line["scheduled_post_id"] for line in again["deliveries"]] == [
        line["scheduled_post_id"] for line in first["deliveries"]
    ]
    assert again["replayed"] is True and "credits" not in again
    payload = payloads_post_cards.post_cards_payload("create_draft", again, call, trio.user.id)
    assert payload["counts"] == {"deliveries": 9} and payload["already"] is True
    posts, rows = _rows(db, trio.user)
    assert len(posts) == 3 and len(rows) == 9


async def test_the_same_key_for_another_time_still_conflicts_from_a_new_grant(db, fake_redis, trio, monkeypatch):
    call = _batch_call(trio, str(uuid.uuid4()))
    await _create(**call)
    as_caller(monkeypatch, db, trio.user)
    call["posts"][0]["scheduled_at"] = _at(9)
    again = await _create(**call)

    assert [line["error"]["code"] for line in again["deliveries"][:3]] == ["conflict"] * 3
    assert again["scheduled"] == 6
    assert "replayed" not in again  # a mixed answer is no replay of the call
    _posts, rows = _rows(db, trio.user)
    assert len(rows) == 9


async def test_a_retry_after_its_deliveries_were_cancelled_queues_nothing_and_says_so(
    db, fake_redis, trio, monkeypatch,
):
    """A replaced grant's queued deliveries are cancelled and kept (status
    ``cancelled``, the key still theirs); the retry from the new grant must
    not count them as scheduled."""
    from app.services.publish.cancel import cancel_scheduled_post
    from app.mcp.widgets import payloads_post_cards

    call = _batch_call(trio, str(uuid.uuid4()))
    await _create(**call)
    _posts, rows = _rows(db, trio.user)
    for row in rows:
        cancel_scheduled_post(db, trio.user, row, return_to_draft=False)
    db.commit()
    as_caller(monkeypatch, db, trio.user)
    again = await _create(**call)

    assert (again["scheduled"], again["refused"]) == (0, 9) and "replayed" not in again
    assert {line["error"]["code"] for line in again["deliveries"]} == {"conflict"}
    assert "schedule this post_id with a new key" in again["deliveries"][0]["error"]["message"]
    payload = payloads_post_cards.post_cards_payload("create_draft", again, call, trio.user.id)
    assert payload["counts"] == {"deliveries": 0}
    _posts, rows = _rows(db, trio.user)
    assert {row.status for row in rows} == {"cancelled"} and len(rows) == 9


async def test_schedule_draft_on_several_accounts_does_not_count_a_cancelled_retry(
    db, fake_redis, trio, monkeypatch,
):
    """The shared schedule batch (``bulk_delivery_ops._schedule``) behind
    ``schedule_draft`` on several accounts: its retry after a replaced grant's
    cancel is refused per account, never ``all_ok`` (was: ok lines)."""
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_publish import schedule_draft
    from app.services.publish.cancel import cancel_scheduled_post

    draft = (await create_draft(parts=[{"text": "several"}], connection_ids=trio.all))["draft"]
    call = dict(post_id=draft["id"], scheduled_at=_at(3), idempotency_key=str(uuid.uuid4()))
    assert (await schedule_draft(**call))["all_ok"] is True
    _posts, rows = _rows(db, trio.user)
    for row in rows:
        cancel_scheduled_post(db, trio.user, row, return_to_draft=False)
    db.commit()
    as_caller(monkeypatch, db, trio.user)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(**call)

    body = json.loads(str(raised.value))
    assert body["code"] == "conflict" and "credits" not in body and "note" not in body
    assert {line["error"]["code"] for line in body["deliveries"]} == {"conflict"}


async def test_a_retry_after_its_deliveries_published_never_says_cancelled_or_send_again(
    db, fake_redis, trio, monkeypatch,
):
    """Money review: a retry with the call's key after its deliveries
    went out answers each as published — never "cancelled ... schedule this
    post_id with a new key", which sends the agent to queue it again (a
    schedule takes no republish guard; only the 24-hour repeated-text pace
    stands between that and a second post and charge)."""
    call = _batch_call(trio, str(uuid.uuid4()))
    await _create(**call)
    _posts, rows = _rows(db, trio.user)
    for row in rows:
        row.status = "published"
    db.commit()
    again = await _create(**call)

    assert (again["scheduled"], again["refused"]) == (0, 9) and "credits" not in again
    messages = {line["error"]["message"] for line in again["deliveries"]}
    assert len(messages) == 1
    message = messages.pop()
    assert "cancelled" not in message and "new key" not in message and "published" in message
    assert {line["status"] for line in again["deliveries"]} == {"published"}
