"""The publish tools: the two-step handshake, and every way it must refuse.

This is the surface where money moves and posts leave the building, so each case
here is a control that would be invisible if it broke — the tool would simply
publish more than the user agreed to:

* **the token is the user's consent.** Single-use, ten minutes, bound to the
  post, the account, the kind and (for a schedule) the exact time — and bound to
  the CONTENT, so an edit between the preview and the publish is
  ``draft_changed`` rather than a post the user never saw;
* **a status check and an in-flight check are not substitutes** (step 6's
  lesson): a ``pending`` direct publish leaves the post a ``draft``, and a
  delivered post has no active row at all, so both checks exist and each catches
  what the other cannot;
* **a retry is not a second publish.** The same ``idempotency_key`` replays, and
  two dispatches that race under the advisory lock leave one delivery;
* **a refusal costs nothing.** The PUBLISH bucket is charged at dispatch, not
  at the handshake, so a preview the user declines is free.

The schedule tools, the grant binding over queued work and the read tools are
``test_mcp_schedule.py`` — same fixtures, same handshake, one file each side of
the 500-line cap.

``publish_post_task.delay`` is patched throughout: this file is about what gets
queued and charged, not about the platform call (the worker half lives in
``tests/unit/tasks/test_publish_attempt_clock.py``).

The tools open their own ``SessionLocal``; under the harness that is a savepoint
on this test's connection, so ``db.expire_all()`` is how this session sees what a
tool wrote.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.services import publish_credits
from tests.factories import (
    make_credit_purchase,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _error,
    _soon,
    _token,
    dispatched,
    solo,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# preflight
# --------------------------------------------------------------------------- #
async def test_preflight_prices_the_delivery_and_mints_one_token(
    db, fake_redis, solo
):
    from app.mcp.tools_publish import preflight_publish

    _user, connection, _grant = solo
    post = make_post(db, _user, content="ready to go")

    body = await preflight_publish(post_id=str(post.id))

    assert body["ok"] is True and body["issues"] == []
    assert body["preview"]["kind"] == "publish"
    assert body["preview"]["account"]["handle"] == "me"
    assert body["preview"]["parts"][0]["chars"] == len("ready to go")
    assert "scheduled_at" not in body["preview"]
    # The quote exposes the exact approved price; only the balance stays in
    # the confirmation record. A missing price made a paid publish look free.
    assert body["cost"]["credits_per_delivery"] == publish_credits.publish_cost(_user)
    assert "credits_available" not in body["cost"]
    assert "credits_total" not in body["cost"]
    from app.mcp import confirm_store

    approved = confirm_store.peek(body["confirmation_token"])["cost"]
    assert approved["credits_per_delivery"] == body["cost"]["credits_per_delivery"]
    # The per-account pace replaced the per-user publish count.
    assert "mcp_publishes_remaining_today" not in body["cost"]
    assert body["cost"]["account_daily_cap"] == 30
    assert body["cost"]["account_posts_in_24h"] == 0, "the previewed post is not counted"
    assert "next_allowed_at" not in body["cost"]
    assert body["expires_in"] == 600
    assert body["confirmation_token"]
    # Nothing was queued, charged or created.
    db.expire_all()
    assert db.query(PublishTask).count() == 0
    assert db.query(ScheduledPost).count() == 0
    assert db.query(Post).filter(Post.id == post.id).one().status == "draft"
    assert connection.id  # the target resolved without being named


def _sent(db, user, connection, *, ago: timedelta) -> None:
    """One Postory post already out on ``connection``, ``ago`` before now."""
    from tests.factories import make_publish_task

    earlier = make_post(
        db, user, content=f"sent {uuid.uuid4()}", social_connection_id=connection.id
    )
    make_publish_task(
        db, user, post=earlier, connection=connection, status="success",
        completed_at=datetime.now(timezone.utc) - ago,
    )
    db.commit()


async def test_preflight_counts_only_the_posts_already_on_the_account(
    db, fake_redis, solo, real_mcp_guards
):
    """``account_posts_in_24h`` is what is already there, the preview NOT
    counted: an account idle since 10-15 read 1 and ChatGPT told the user they
    had posted in the last 24 hours (call:1067-1069)."""
    from app.mcp.tools_publish import preflight_publish

    user, connection, _grant = solo
    idle = await preflight_publish(post_id=str(make_post(db, user, content="first").id))
    assert idle["ok"] is True, idle.get("issues")
    assert idle["cost"]["account_posts_in_24h"] == 0

    _sent(db, user, connection, ago=timedelta(hours=2))
    one = await preflight_publish(post_id=str(make_post(db, user, content="second").id))
    assert one["ok"] is True, one.get("issues")
    assert one["cost"]["account_posts_in_24h"] == 1


async def test_the_daily_cap_still_counts_the_previewed_post(
    db, fake_redis, solo, real_mcp_guards, monkeypatch
):
    """Only the reported number moved: the cap is still measured with the
    candidate in, so at ``cap - 1`` already out it passes and at ``cap`` it
    refuses."""
    from app.config import settings
    from app.mcp.tools_publish import preflight_publish

    monkeypatch.setattr(settings, "mcp_account_daily_cap", 2)
    user, connection, _grant = solo
    _sent(db, user, connection, ago=timedelta(hours=2))
    last = await preflight_publish(post_id=str(make_post(db, user, content="the 2nd").id))
    assert last["ok"] is True, last.get("issues")
    assert last["cost"]["account_posts_in_24h"] == 1
    assert last["cost"]["account_daily_cap"] == 2

    _sent(db, user, connection, ago=timedelta(hours=1))
    with pytest.raises(ToolError) as raised:
        await preflight_publish(post_id=str(make_post(db, user, content="the 3rd").id))
    assert _error(raised)["code"] == "daily_post_limit"


async def test_preflight_refuses_a_platform_this_surface_does_not_publish_to(
    db, fake_redis, monkeypatch, meta_preview
):
    """X, Threads, Bluesky and LinkedIn publish here; a
    user whose only account is Instagram has nothing this surface can target — the answer is
    about the account, never a publish quietly attempted. A state the user
    fixes, so a result, not a tool error (`errors.SETUP_STATES`)."""
    from app.mcp.tools_publish import preflight_publish

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    instagram = make_threads_connection(db, user, platform="instagram", platform_username="ig")
    as_caller(monkeypatch, db, user)
    post = make_post(db, user, content="hello")

    body = await preflight_publish(post_id=str(post.id), connection_id=str(instagram.id))
    assert body["code"] == "no_account"
    assert "token" not in body


async def test_preflight_holds_threads_and_bluesky_to_their_own_rules(
    db, fake_redis, monkeypatch
):
    """The shared preflight's per-platform rules reach the AI app as issues:
    Threads 500 characters and 5 links a post, Bluesky 300 graphemes."""
    from app.mcp.tools_publish import preflight_publish
    from tests.factories import make_connection

    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    # Distinct connect times: the free plan's one slot goes to the first
    # account by `(created_at, id)`, and the transaction clock ties them.
    first = datetime(2026, 1, 1, tzinfo=timezone.utc)
    threads = make_threads_connection(db, user, platform_username="th", created_at=first)
    bluesky = make_connection(db, user, platform="bluesky", platform_user_id="did:plc:b",
                              platform_username="b.bsky.social",
                              created_at=first + timedelta(days=1))
    as_caller(monkeypatch, db, user)
    links = " ".join(f"https://e{i}.com" for i in range(6))
    on_threads = make_post(db, user, content="t" * 501, social_connection_id=threads.id)
    linky = make_post(db, user, content=links, social_connection_id=threads.id)
    on_bluesky = make_post(db, user, content="b" * 301, social_connection_id=bluesky.id)
    fine = make_post(db, user, content="hello threads", social_connection_id=threads.id)

    def codes(body):
        return {issue["code"] for issue in body["issues"]}

    long_body = await preflight_publish(post_id=str(on_threads.id))
    assert "text_too_long" in codes(long_body) and "confirmation_token" not in long_body
    assert "too_many_links" in codes(await preflight_publish(post_id=str(linky.id)))
    assert "text_too_long" in codes(await preflight_publish(post_id=str(on_bluesky.id)))

    ok = await preflight_publish(post_id=str(fine.id))
    assert ok["ok"] is True and ok["confirmation_token"]
    assert ok["preview"]["account"]["platform"] == "threads"
    assert ok["acting_as"]["threads"] == "th"


async def test_preflight_carries_the_issues_instead_of_a_token(db, fake_redis, solo):
    """An empty draft is a saved draft — the publish is what refuses."""
    from app.mcp.tools_publish import preflight_publish

    user, _connection, _grant = solo
    post = make_post(db, user, content="   ")

    body = await preflight_publish(post_id=str(post.id))

    assert body["ok"] is False
    assert [issue["code"] for issue in body["issues"]] == ["empty_part"]
    assert "confirmation_token" not in body


async def test_a_content_refusal_shows_no_next_allowed_at(db, fake_redis, solo):
    """A pace refusal is raised before this body (with its own slot), so any
    slot here is a LATER post's: beside a content issue ChatGPT read it as
    "this post must wait"."""
    from app.mcp.tools_publish import preflight_publish

    user, _connection, _grant = solo
    post = make_post(db, user, content="   ")

    body = await preflight_publish(post_id=str(post.id))

    assert body["ok"] is False
    assert "empty_part" in [issue["code"] for issue in body["issues"]]
    assert "next_allowed_at" not in body["cost"]
    assert body["cost"]["account_daily_cap"] == 30
    assert "account_posts_in_24h" in body["cost"]
    assert "confirmation_token" not in body


async def test_x_root_link_preview_is_allowed_at_contextual_price(db, fake_redis, solo):  # noqa: F811
    from app.mcp.tools_publish import preflight_publish
    from app.plans import CREDIT_COST_X_ROOT_LINK_SURCHARGE

    user, _connection, _grant = solo
    post = make_post(db, user, content="Read example.pl")
    body = await preflight_publish(post_id=str(post.id))
    assert body["ok"] is True
    assert body["cost"]["x_root_link_surcharge"] == CREDIT_COST_X_ROOT_LINK_SURCHARGE
    assert body["cost"]["credits_per_delivery"] == publish_credits.publish_cost(user) + CREDIT_COST_X_ROOT_LINK_SURCHARGE
    assert body["confirmation_token"]


async def test_a_funded_preflight_carries_no_billing_link(db, fake_redis, solo):
    from app.mcp.tools_publish import preflight_publish

    user, _connection, _grant = solo
    body = await preflight_publish(post_id=str(make_post(db, user).id))

    assert body["ok"] is True and "buy_url" not in body


@pytest.mark.parametrize("minutes", [1, 60 * 24 * 31])
async def test_schedule_refuses_a_time_outside_the_horizon(
    db, fake_redis, solo, minutes
):
    """At least 2 minutes out (so it stays cancellable), at most 30 days."""
    from app.mcp.tools_publish import schedule_draft

    user, _connection, _grant = solo
    post = make_post(db, user)

    with pytest.raises(ToolError) as raised:
        await schedule_draft(post_id=str(post.id), scheduled_at=_soon(minutes))
    # The agent's own mistake about WHEN, not about the draft.
    assert _error(raised)["code"] == "invalid_argument"


# --------------------------------------------------------------------------- #
# publish — the token
# --------------------------------------------------------------------------- #
async def test_publish_queues_one_delivery_and_spends_the_token(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_publish import publish_draft

    user, connection, grant_id = solo
    post = make_post(db, user, content="ready")
    token = await _token(post)

    body = await publish_draft(post_id=str(post.id), confirmation_token=token)

    assert body["status"] == "pending"
    assert body["connection_id"] == str(connection.id)
    assert "replayed" not in body
    db.expire_all()
    row = db.query(PublishTask).one()
    assert str(row.id) == body["task_id"]
    assert row.created_via == "mcp"
    assert row.mcp_grant_id == grant_id
    assert row.attempt_started_at is not None
    assert dispatched == [str(row.id)]

    # Single use: the very same token cannot publish again. The delivery is
    # settled first — while it is still pending, the in-flight guard answers
    # `already_publishing` before the token is even looked at (`publish_guards`).
    row.status = "failed"
    db.commit()
    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_expired"


async def test_the_stored_snapshot_is_the_parts_the_token_was_bound_to(
    db, fake_redis, solo, dispatched, monkeypatch
):
    """A draft that changes between the fingerprint compare and the insert must
    not change what goes out.

    The compare in `reconfirm` and the row's snapshot used to be two separate
    resolves of a mutable draft with nothing holding the draft still between
    them: a `remove_media` or an `update_draft` landing in that window passed
    the compare and then got published — precisely the post the user's preview
    never showed. The dispatch now stores the parts the compare was made over
    and does not resolve again.

    Flip the resolver only after the dispatch's successful fingerprint compare.
    Preflight and browser approval may resolve any number of times beforehand;
    any resolution after that boundary is the vulnerable second resolve.
    """
    from app.mcp import publish_ops
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user, content="the copy the user approved")

    approved = [("the copy the user approved", [])]
    edited = [("something else entirely", [])]
    state = {"comparison_completed": False, "late_resolves": 0}

    def resolver(_db, _post, _connection_id, canonical=None):
        if state["comparison_completed"]:
            state["late_resolves"] += 1
            return edited
        return approved

    monkeypatch.setattr(
        "app.services.threads_util.get_effective_parts_media", resolver
    )
    token = await _token(post)
    original_reconfirm = publish_ops.reconfirm

    def finish_compare(*args, **kwargs):
        result = original_reconfirm(*args, **kwargs)
        state["comparison_completed"] = True
        return result

    monkeypatch.setattr(publish_ops, "reconfirm", finish_compare)
    body = await publish_draft(post_id=str(post.id), confirmation_token=token)

    db.expire_all()
    row = db.query(PublishTask).one()
    assert str(row.id) == body["task_id"]
    assert [part["text"] for part in row.resolved_parts] == [
        "the copy the user approved"
    ]
    assert state["comparison_completed"] is True
    assert state["late_resolves"] == 0


async def test_publish_refuses_an_expired_token(db, fake_redis, solo, dispatched):
    """The Redis key IS the expiry — a lapsed token is indistinguishable from a
    spent one, on purpose."""
    from app.mcp import confirm_store
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    token = await _token(post)
    # Let the key lapse the way it does in production.
    confirm_store.consume(token)

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_expired"
    db.expire_all()
    assert db.query(PublishTask).count() == 0
    assert dispatched == []


async def test_publish_refuses_a_token_minted_for_another_post(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    mine = make_post(db, user, content="mine")
    other = make_post(db, user, content="other")
    token = await _token(other)

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(mine.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_mismatch"
    db.expire_all()
    assert db.query(PublishTask).count() == 0


async def test_preflight_with_scheduled_at_points_to_schedule_draft(db, fake_redis, solo):
    """A schedule needs no preflight. A cached catalog that still
    sends `scheduled_at` hears where to go, and nothing is minted."""
    from app.mcp.tools_publish import preflight_publish

    user, _connection, _grant = solo
    post = make_post(db, user)

    with pytest.raises(ToolError) as raised:
        await preflight_publish(post_id=str(post.id), scheduled_at=_soon())
    body = _error(raised)
    assert body["code"] == "parameter_retired"
    assert body["use_tool"] == "schedule_draft"


async def test_an_alt_text_changed_after_the_preview_is_not_published(
    db, fake_redis, solo, dispatched
):
    """The alt text goes out with the image, so it is bound like the copy:
    a drafts-only caller cannot swap it after the approval."""
    from app.mcp.tools_media import update_media_alt
    from app.mcp.tools_publish import publish_draft
    from tests.factories import make_post_media

    user, _connection, _grant = solo
    post = make_post(db, user, content="with a picture")
    media = make_post_media(db, post)
    db.commit()
    token = await _token(post)

    await update_media_alt(post_id=str(post.id), media_id=str(media.id), alt_text="something never approved")

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "draft_changed"


async def test_the_approved_alt_text_is_frozen_in_the_delivery_snapshot(db, fake_redis, solo):
    """A confirmed schedule stores the alt text it was bound to, as it stores the
    copy, and the publisher sends that (``test_part_chains``). Today
    no caller but the owner can edit it afterwards — MCP refuses media edits on a
    scheduled post, the owner's web edit releases the freeze — so
    the snapshot holds the rule by construction rather than by those guards."""
    from app.mcp.tools_publish import schedule_draft
    from tests.factories import make_post_media

    user, _connection, _grant = solo
    post = make_post(db, user, content="with pictures")
    described = make_post_media(db, post, position=0, alt_text="the approved alt")
    bare = make_post_media(db, post, position=1)
    db.commit()

    await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60))

    db.expire_all()
    row = db.query(ScheduledPost).one()
    assert row.parts_confirmed_at is not None
    (part,) = row.resolved_parts
    assert part["alt_texts"] == {str(described.id): "the approved alt", str(bare.id): None}


async def test_an_edit_after_the_preview_is_not_published(
    db, fake_redis, solo, dispatched
):
    """The fingerprint is over the RESOLVED parts, so the text the user approved
    is the text that goes out — or nothing does."""
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user, content="the approved copy")
    token = await _token(post)

    post.content = "something the user never saw"
    db.flush()
    db.commit()

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    body = _error(raised)
    assert body["code"] == "draft_changed"
    # The single-post remedy; answer_replies' batch says its own.
    assert "Call preflight_publish again" in body["message"]
    db.expire_all()
    assert db.query(PublishTask).count() == 0
    assert dispatched == []


# --------------------------------------------------------------------------- #
# publish — the double-post guards
# --------------------------------------------------------------------------- #
async def test_a_replayed_idempotency_key_returns_the_same_delivery(
    db, fake_redis, solo, dispatched
):
    """A retry of a call whose response was lost must not be told its
    confirmation is spent — the replay is answered before the token is touched."""
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    key = str(uuid.uuid4())

    first = await publish_draft(
        post_id=str(post.id),
        confirmation_token=await _token(post),
        idempotency_key=key,
    )
    second = await publish_draft(
        post_id=str(post.id),
        confirmation_token="a token that was never minted",
        idempotency_key=key,
    )

    assert second["task_id"] == first["task_id"]
    assert second["replayed"] is True
    db.expire_all()
    assert db.query(PublishTask).count() == 1
    assert dispatched == [first["task_id"]]


async def test_two_dispatches_with_different_keys_leave_one_delivery(
    db, fake_redis, solo, dispatched
):
    """Different keys are not a replay, so the in-flight guard is what stops the
    second one — the same guard the partial unique index backs.

    Both tokens are minted BEFORE the first dispatch: a preflight after it is
    itself refused (`publish_guards`), and the case here is the publish-side
    guard refusing a token that was already approved."""
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user)
    first_token, second_token = await _token(post), await _token(post)

    first = await publish_draft(
        post_id=str(post.id),
        confirmation_token=first_token,
        idempotency_key=str(uuid.uuid4()),
    )
    with pytest.raises(ToolError) as raised:
        await publish_draft(
            post_id=str(post.id),
            confirmation_token=second_token,
            idempotency_key=str(uuid.uuid4()),
        )

    body = _error(raised)
    assert body["code"] == "already_publishing"
    assert body["task_id"] == first["task_id"]
    db.expire_all()
    assert db.query(PublishTask).count() == 1
    assert dispatched == [first["task_id"]]


async def test_a_delivered_post_is_not_published_again_unless_asked(
    db, fake_redis, solo, dispatched
):
    """The status half of the guard: a delivered post is `archived` and has no
    active row, so the in-flight check cannot see it."""
    from app.mcp.tools_publish import publish_draft

    user, connection, _grant = solo
    post = make_post(db, user, content="already out")
    token = await _token(post)
    # What a completed delivery leaves behind.
    post.status = "archived"
    db.flush()
    db.commit()

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "already_published"
    assert dispatched == []

    # Deliberate republish: a fresh token, and the post goes out again.
    body = await publish_draft(
        post_id=str(post.id),
        confirmation_token=await _token(post),
        allow_republish=True,
    )
    db.expire_all()
    assert body["status"] == "pending"
    assert db.query(PublishTask).count() == 1
    assert connection.id


async def test_publish_replaces_the_accounts_queued_schedule_and_says_so_first(
    db, fake_redis, solo, dispatched
):
    """No "cancel it first" — the preview says it, the publish does it."""
    from app.mcp.tools_publish import preflight_publish, publish_draft

    user, connection, _grant = solo
    post = make_post(db, user, status="scheduled")
    queued = make_scheduled_post(db, user, post=post, connection=connection, status="pending")
    db.commit()

    preview = await preflight_publish(post_id=str(post.id))
    [warning] = preview["warnings"]
    assert warning["code"] == "replaces_schedule"
    assert warning["scheduled_post_id"] == str(queued.id)
    db.expire_all()
    assert db.query(ScheduledPost).count() == 1  # a preview cancels nothing

    body = await publish_draft(
        post_id=str(post.id), confirmation_token=preview["confirmation_token"]
    )
    assert dispatched == [body["task_id"]]
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0


async def test_publish_refuses_while_the_schedule_is_being_sent(
    db, fake_redis, solo, dispatched
):
    from app.mcp.tools_publish import publish_draft

    user, connection, _grant = solo
    post = make_post(db, user, status="scheduled")
    token = await _token(post)
    sending = make_scheduled_post(db, user, post=post, connection=connection, status="publishing")
    db.commit()

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    body = _error(raised)
    assert body["code"] == "already_publishing"
    assert body["scheduled_post_id"] == str(sending.id)
    assert dispatched == []


# --------------------------------------------------------------------------- #
# publish — the account, the caps
# --------------------------------------------------------------------------- #
async def test_a_dead_token_is_an_issue_and_never_a_token(
    db, fake_redis, solo, dispatched
):
    """A dead account is a preflight ISSUE, not an exception: the agent is told
    which account to reconnect and gets no confirmation to publish with, instead
    of a delivery that fails minutes later."""
    from app.mcp.tools_publish import preflight_publish

    user, connection, _grant = solo
    post = make_post(db, user)
    connection.token_status = "expired"
    db.flush()
    db.commit()

    body = await preflight_publish(post_id=str(post.id))

    assert body["ok"] is False
    assert [issue["code"] for issue in body["issues"]] == ["reconnect_required"]
    assert [issue["field"] for issue in body["issues"]] == ["connection_id"]
    assert "confirmation_token" not in body
    assert dispatched == []


async def test_the_publish_bucket_is_charged_per_dispatch_not_per_handshake(
    db, fake_redis, solo, dispatched
):
    """A preflight is a WRITE; the PUBLISH slot is spent at dispatch, so a
    refused handshake costs nothing and a full one costs exactly one."""
    from app.mcp import ratelimit
    from app.mcp.ratelimit import RateClass
    from app.mcp.tools_publish import publish_draft

    user, _connection, _grant = solo
    post = make_post(db, user)

    token = await _token(post)
    assert ratelimit.peek(user.id, RateClass.PUBLISH).get("day") in (None, 0)

    await publish_draft(post_id=str(post.id), confirmation_token=token)
    # PUBLISH is a daily bucket only; the per-account pace spaces posts out.
    assert ratelimit.peek(user.id, RateClass.PUBLISH)["day"] == 1


# --------------------------------------------------------------------------- #
# What the delivery cost
# --------------------------------------------------------------------------- #
# `publish_draft`'s own price is reported only once the delivery landed (the
# settlement charges on success only), so its test needs the worker's
# transition: `test_mcp_publish_outcome.py`.


def test_a_schedule_prices_only_the_delivery_it_queued():
    """``schedule_ops.schedule_body``, the direct twin of the above.

    The price is the schedule's own preflight cost (no token),
    reported only when this call created the row.
    """
    from types import SimpleNamespace

    from app.mcp.publish_ops import approved_credits
    from app.mcp.schedule_ops import schedule_body

    row = SimpleNamespace(
        id=uuid.uuid4(),
        status="scheduled",
        scheduled_at=None,
        post_id=uuid.uuid4(),
        social_connection_id=uuid.uuid4(),
    )
    price = approved_credits({"cost": {"credits_per_delivery": 1.5}})

    assert schedule_body(row, created=True, credits=price)["credits"] == 1.5
    # This call queued nothing — it found the delivery already there — so it
    # cost nothing.
    assert "credits" not in schedule_body(row, created=False, credits=price)
    assert "credits" not in schedule_body(row, created=False, replayed=True)
    # An account publishing does not cost credits on publishes nothing either:
    # an absent key is the default, and 0 would read as a real charge.
    free = approved_credits({"cost": {"credits_per_delivery": 0}})
    assert "credits" not in schedule_body(row, created=True, credits=free)


async def test_an_import_token_handed_to_publish_is_refused_but_not_burnt(
    db, fake_redis, solo, dispatched
):
    """The kind is checked before the token is spent, so an
    import approval mis-sent to publish_draft stays usable for start_import."""
    from app.mcp import confirm_store
    from app.mcp.tools_publish import publish_draft

    user, connection, grant = solo
    post = make_post(db, user)
    token = confirm_store.mint_chat_approved(
        {
            "user_id": str(user.id),
            "grant_id": str(grant),
            "kind": confirm_store.KIND_IMPORT,
        }
    )

    with pytest.raises(ToolError) as raised:
        await publish_draft(post_id=str(post.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_mismatch"
    # `consume` flips the record to "consumed" rather than deleting it.
    assert confirm_store.peek(token)["state"] == "approved"
    assert confirm_store.consume(token)["kind"] == confirm_store.KIND_IMPORT
