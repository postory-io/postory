"""The draft tools: what an AI app may do to a Postory draft, and what it may not.

Every case here is a rule that would be invisible if it broke — the tool would
simply do more than it should:

* a write goes through ``gates.require_writer`` FIRST (kill switch, account
  status, email verification, the user's own pause), and a read does not;
* the target account is the user's own, X, and exactly one — ambiguity is a
  refusal that names the choice, never a guess;
* ``parts`` replaces the thread, and a part's ``id`` is what keeps its media
  across the edit (the web's ``apply_thread_parts`` rules);
* a ``media_ids`` list detaches what it leaves out and NEVER deletes a file —
  ``remove_media`` is the only tool that does; a part that would end up with
  neither text nor media is refused rather than silently dropped;
* an invalid draft SAVES, carrying its issues, because a thread built
  part by part is invalid in between;
* a replayed ``idempotency_key`` returns the draft already created.

Archive and permanent delete are ``test_mcp_draft_removal.py``.

The tools open their own ``SessionLocal`` and commit; under the test harness
that is a savepoint on this test's connection (``tests/fixtures/_support.py``),
so ``db.expire_all()`` is how this session sees what a tool wrote.

R2: the worktree stack has no credentials, so the one path that reaches storage
— dropping a thread part that holds media — runs against a patched
``delete_objects`` that records the keys instead.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.config import settings
from app.models.post import Post
from tests.factories import (
    make_post_media,
    make_scheduled_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

#: Connect order is ``(created_at, id)`` and ``created_at`` defaults to
#: ``func.now()`` — the TRANSACTION timestamp, identical for every row a test
#: creates — so a test that asserts account order sets it explicitly.
_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _error(raised) -> dict:
    """The error body an MCP client receives (``errors.to_tool_error``)."""
    return json.loads(str(raised.value))


@pytest.fixture()
def solo(db, monkeypatch):
    """A user with exactly one X account, connected as an MCP caller."""
    user = make_user(db)
    connection = make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, connection


@pytest.fixture()
def no_r2(monkeypatch):
    """``delete_objects`` without R2 credentials. Returns the keys it was asked
    to drop, so the orphan cleanup is still asserted rather than skipped."""
    dropped: list[str] = []
    monkeypatch.setattr(
        "app.services.r2_storage.delete_objects",
        lambda keys: dropped.extend(keys),
    )
    return dropped


def _post(db, draft) -> Post:
    db.expire_all()
    return db.query(Post).filter(Post.id == uuid.UUID(draft["id"])).one()


# --------------------------------------------------------------------------- #
# create → get
# --------------------------------------------------------------------------- #
async def test_create_then_get_round_trips(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft

    _user, connection = solo
    created = await create_draft(
        parts=[{"text": "part one"}, {"text": "part two"}],
        event_date="2026-09-20",
        community_id="123456",
    )
    draft = created["draft"]

    assert "replayed" not in created
    assert draft["status"] == "draft"
    assert draft["created_via"] == "mcp"
    assert draft["connection_id"] == str(connection.id)
    assert draft["handle"] == "me"
    assert draft["community_id"] == "123456"
    assert draft["share_with_followers"] is True
    assert draft["event_date"].startswith("2026-09-20T00:00:00")
    # A WRITE does not echo the copy the caller just sent: parts carry the
    # count, not the text (`drafts_ops.draft_body(lean=True)`).
    assert [part["chars"] for part in draft["parts"]] == [8, 8]
    assert all("text" not in part for part in draft["parts"])
    # Part 1 is `Post.content` and has no id; parts 2..N are segments, and their
    # ids are what `update_draft` keeps a part's media by.
    assert draft["parts"][0]["id"] is None
    assert draft["parts"][1]["id"] is not None
    assert draft["validation"]["ok"] is True
    assert draft["schedules"] == [] and draft["delivered_to"] == []

    # The envelope is the same one `get_draft` returns — only the parts differ,
    # and `get_draft` is what a docstring points at for the text.
    full = (await get_draft(post_id=draft["id"]))["draft"]
    assert [part["text"] for part in full["parts"]] == ["part one", "part two"]
    assert {k: v for k, v in full.items() if k != "parts"} == {
        k: v for k, v in draft.items() if k != "parts"
    }
    assert _post(db, draft).created_via == "mcp"


async def test_every_draft_echo_and_list_row_carries_its_url(
    db, fake_redis, solo
):
    """A summary gives the model a working editor link without another read."""
    from app.mcp.links import draft_url
    from app.mcp.tools_drafts import create_draft, get_draft, list_drafts, update_draft

    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    expected = draft_url(created["id"])

    assert expected.endswith(f"/calendar?view=list&focus={created['id']}")
    # The lean write echo carries it too — a write is exactly where the agent
    # has somewhere to send the user.
    assert created["url"] == expected
    edited = (
        await update_draft(post_id=created["id"], parts=[{"text": "two"}])
    )["draft"]
    assert edited["url"] == expected
    assert (await get_draft(post_id=created["id"]))["draft"]["url"] == expected

    rows = (await list_drafts())["items"]
    assert [row["id"] for row in rows] == [created["id"]]
    assert [row["url"] for row in rows] == [expected]


async def test_an_invalid_draft_is_saved_with_its_issues(db, fake_redis, solo):
    """Issues never block a save — they block `preflight_publish`."""
    from app.mcp.tools_drafts import create_draft, get_draft

    draft = (await create_draft(parts=[{"text": "   "}]))["draft"]
    validation = draft["validation"]
    assert validation["ok"] is False
    assert [issue["code"] for issue in validation["issues"]] == ["empty_part"]
    # Saved, not rejected: it is readable afterwards and still says why.
    reread = (await get_draft(post_id=draft["id"]))["draft"]
    assert reread["validation"]["ok"] is False


async def test_replaying_an_idempotency_key_returns_the_same_draft(
    db, fake_redis, solo
):
    from app.mcp.tools_drafts import create_draft

    user, _connection = solo
    key = str(uuid.uuid4())
    first = await create_draft(parts=[{"text": "one"}], idempotency_key=key)
    second = await create_draft(parts=[{"text": "something else"}], idempotency_key=key)

    assert second["draft"]["id"] == first["draft"]["id"]
    assert second["replayed"] is True
    # The replay returns the row that exists, and re-judges nothing: the second
    # call's copy is not applied.
    assert second["draft"]["parts"][0]["text"] == "one"
    db.expire_all()
    assert db.query(Post).filter(Post.user_id == user.id).count() == 1


async def test_media_cannot_be_attached_while_the_draft_is_created(
    db, fake_redis, solo
):
    """Every PostMedia row belongs to a post, so at create time no media id can
    be valid — and a create part does not declare the field, so pydantic would
    drop it silently."""
    from app.mcp.tools_drafts import create_draft

    with pytest.raises(ToolError) as raised:
        await create_draft(
            parts=[{"text": "one", "media_ids": [str(uuid.uuid4())]}]
        )
    assert _error(raised)["code"] == "validation_failed"
    # Unsupported fields are rejected even when empty: this create schema is
    # text-only, and silently discarding a key would conceal a caller mistake.
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one", "media_ids": []}])
    assert _error(raised)["code"] == "validation_failed"
    assert _error(raised)["issues"][0]["code"] == "extra_forbidden"


async def test_a_bad_part_is_named_by_its_index(db, fake_redis, solo):
    """`parts.text` does not tell an agent which part to shorten."""
    from app.mcp.tools_drafts import create_draft

    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "fine"}, {"text": "x" * 25_001}])
    body = _error(raised)
    assert body["code"] == "validation_failed"
    assert [issue["field"] for issue in body["issues"]] == ["parts.1.text"]


# --------------------------------------------------------------------------- #
# update
# --------------------------------------------------------------------------- #
async def test_update_keeps_a_parts_media_by_its_id(db, fake_redis, no_r2, solo):
    from app.mcp.tools_drafts import create_draft, update_draft

    user, _connection = solo
    created = (
        await create_draft(parts=[{"text": "one"}, {"text": "two"}])
    )["draft"]
    post = _post(db, created)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media = make_post_media(db, post, segment_id=segment.id, user_id=user.id)

    kept = (
        await update_draft(
            post_id=created["id"],
            parts=[
                {"text": "one"},
                {"id": created["parts"][1]["id"], "text": "two, edited"},
            ],
        )
    )["draft"]
    # A write returns the lean draft: chars and media_ids, not the copy and not
    # the rich per-part `media` block.
    assert [part["chars"] for part in kept["parts"]] == [3, 11]
    assert kept["parts"][1]["media_ids"] == [str(media.id)]
    assert no_r2 == []

    # Drop the part's id and the part goes, taking its attachment with it — and
    # the R2 object is cleaned up rather than orphaned.
    shrunk = (
        await update_draft(post_id=created["id"], parts=[{"text": "one"}])
    )["draft"]
    assert len(shrunk["parts"]) == 1
    assert no_r2 == [media.r2_key]


async def test_re_homing_a_dropped_parts_media_keeps_the_stored_file(
    db, fake_redis, no_r2, solo
):
    """Part 3 goes and its image moves to part 2: the row survives and so must
    the object.

    The orphan list was built from the vanishing segment's already-loaded
    ``media`` collection, which assigning ``segment_id`` does not update and
    ``flush()`` does not expire — so the re-homed attachment's key went to
    ``delete_objects`` and the user's image was gone for good while the draft
    still showed it.
    """
    from app.mcp.tools_drafts import create_draft, update_draft

    user, _connection = solo
    created = (
        await create_draft(
            parts=[{"text": "one"}, {"text": "two"}, {"text": "three"}]
        )
    )["draft"]
    post = _post(db, created)
    third = sorted(post.segments, key=lambda s: s.position)[1]
    media = make_post_media(db, post, segment_id=third.id, user_id=user.id)
    db.flush()

    moved = (
        await update_draft(
            post_id=created["id"],
            parts=[
                {"text": "one"},
                {
                    "id": created["parts"][1]["id"],
                    "text": "two",
                    "media_ids": [str(media.id)],
                },
            ],
        )
    )["draft"]

    assert [part["media_ids"] for part in moved["parts"]] == [[], [str(media.id)]]
    assert no_r2 == []


async def test_the_documented_round_trip_keeps_a_media_only_part(
    db, fake_redis, no_r2, solo
):
    """Read the draft, edit some text, send the parts back — the round trip the
    tool docstrings promise — must not destroy anything.

    ``media_ids`` used to default to ``[]``, which cannot be told from "leave it
    alone": a part whose caption the edit removed then had no text and no media,
    was dropped by ``resolve_thread_parts``, and took its segment, its PostMedia
    row and its stored file with it. Omitted now means unchanged.
    """
    from app.mcp.tools_drafts import create_draft, get_draft, update_draft

    user, _connection = solo
    created = (
        await create_draft(parts=[{"text": "one"}, {"text": "a caption"}])
    )["draft"]
    post = _post(db, created)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media = make_post_media(db, post, segment_id=segment.id, user_id=user.id)
    db.flush()

    read = (await get_draft(post_id=created["id"]))["draft"]
    # `get_draft` is the full shape, and it is what a part sends back.
    assert read["parts"][0]["id"] is None
    assert read["parts"][1]["media_ids"] == [str(media.id)]
    assert [item["id"] for item in read["parts"][1]["media"]] == [str(media.id)]

    edited = (
        await update_draft(
            post_id=created["id"],
            parts=[
                {"id": read["parts"][0]["id"], "text": "one, edited"},
                {"id": read["parts"][1]["id"], "text": ""},
            ],
        )
    )["draft"]

    assert [part["chars"] for part in edited["parts"]] == [11, 0]
    assert edited["parts"][1]["media_ids"] == [str(media.id)]
    assert no_r2 == []


async def test_an_empty_media_list_on_a_media_only_part_is_refused(
    db, fake_redis, no_r2, solo
):
    """``media_ids: []`` means "this part keeps nothing", and a part left with
    neither text nor media would be DROPPED by the shared save path — taking
    its segment, its PostMedia row and its stored file with it.

    So it is refused, by part number, with nothing written: an explicit ``[]``
    is the one thing that used to destroy media while the docstring promised
    only ``remove_media`` could.
    """
    from app.mcp.tools_drafts import create_draft, get_draft, update_draft

    user, _connection = solo
    created = (
        await create_draft(parts=[{"text": "one"}, {"text": "a caption"}])
    )["draft"]
    post = _post(db, created)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media = make_post_media(db, post, segment_id=segment.id, user_id=user.id)
    db.flush()

    with pytest.raises(ToolError) as raised:
        await update_draft(
            post_id=created["id"],
            parts=[
                {"text": "one"},
                {"id": created["parts"][1]["id"], "text": "", "media_ids": []},
            ],
        )
    body = _error(raised)
    assert body["code"] == "invalid_argument"
    assert "Part 2" in body["message"]
    assert "remove_media" in body["hint"]

    # Nothing was written: the part, its attachment and the stored file are all
    # exactly as they were.
    assert no_r2 == []
    reread = (await get_draft(post_id=created["id"]))["draft"]
    assert [part["text"] for part in reread["parts"]] == ["one", "a caption"]
    assert reread["parts"][1]["media_ids"] == [str(media.id)]


async def test_an_empty_media_list_detaches_the_media_and_keeps_the_file(
    db, fake_redis, no_r2, solo
):
    """On a part that still has text, ``[]`` clears the attachment link and
    hands the media back to part 1 — the post-level pool the user can re-attach
    from. The row and the stored object survive.

    Before, ``[]`` on a texted part was a silent no-op (the unlisted media was
    not in the assignment map, so it simply stayed attached), which is the other
    half of a list that did not mean what the docstring said.
    """
    from app.mcp.tools_drafts import create_draft, update_draft
    from app.models.post_media import PostMedia

    user, _connection = solo
    created = (
        await create_draft(parts=[{"text": "one"}, {"text": "two"}])
    )["draft"]
    post = _post(db, created)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media = make_post_media(db, post, segment_id=segment.id, user_id=user.id)
    db.flush()
    media_id = media.id

    cleared = (
        await update_draft(
            post_id=created["id"],
            parts=[
                {"text": "one"},
                {"id": created["parts"][1]["id"], "text": "two", "media_ids": []},
            ],
        )
    )["draft"]

    assert cleared["parts"][1]["media_ids"] == []
    # Detached, not deleted: part 1 is where unattached media lives.
    assert cleared["parts"][0]["media_ids"] == [str(media_id)]
    assert no_r2 == []
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.id == media_id).one()
    assert row.segment_id is None


async def test_promoting_a_part_to_the_top_keeps_its_media(
    db, fake_redis, no_r2, solo
):
    """Part 2 becomes part 1 and its ``media_ids`` are omitted — "leave this
    part's attachments alone".

    The MCP resolver read part 1's media for index 0 whatever the part's id
    said, and ``apply_thread_parts`` read the kept ids from ``parts[1:]`` only,
    so the promoted segment was a vanished part: its PostMedia row cascaded away
    and its R2 object went to ``delete_objects``. Both halves are fixed — an id
    at index 0 is a promotion, and a promotion moves media to post level.
    """
    from app.mcp.tools_drafts import create_draft, update_draft
    from app.models.post_media import PostMedia

    user, _connection = solo
    created = (
        await create_draft(parts=[{"text": "one"}, {"text": "two"}])
    )["draft"]
    post = _post(db, created)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    media = make_post_media(db, post, segment_id=segment.id, user_id=user.id)
    db.flush()
    media_id = media.id

    promoted = (
        await update_draft(
            post_id=created["id"],
            parts=[{"id": created["parts"][1]["id"], "text": "two"}],
        )
    )["draft"]

    assert [part["chars"] for part in promoted["parts"]] == [3]
    assert promoted["parts"][0]["media_ids"] == [str(media_id)]
    assert no_r2 == []
    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.id == media_id).one()
    assert row.segment_id is None


async def test_a_draft_records_which_ai_app_wrote_it(db, fake_redis, monkeypatch):
    """``created_via='mcp'`` says an AI app did; two connected apps stamp the
    same value. The grant is which one — and a draft that is never published
    has no publish task and no schedule to carry it."""
    from app.mcp.tools_drafts import create_draft

    user = make_user(db)
    make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    grant_id = as_caller(monkeypatch, db, user)

    draft = (await create_draft(parts=[{"text": "one"}]))["draft"]
    post = _post(db, draft)
    assert post.created_via == "mcp"
    assert str(post.mcp_grant_id) == str(grant_id)


async def test_update_applies_only_what_was_passed(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, update_draft

    created = (
        await create_draft(parts=[{"text": "one"}], community_id="42")
    )["draft"]
    edited = (
        await update_draft(post_id=created["id"], share_with_followers=False)
    )["draft"]

    assert edited["parts"][0]["chars"] == 3
    assert edited["community_id"] == "42"
    assert edited["share_with_followers"] is False
    # An empty string is how a community is cleared; omitting it changes nothing.
    cleared = (await update_draft(post_id=created["id"], community_id=""))["draft"]
    assert cleared["community_id"] is None


async def test_update_refuses_a_scheduled_post(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, update_draft

    user, connection = solo
    created = (await create_draft(parts=[{"text": "one"}]))["draft"]
    post = _post(db, created)
    make_scheduled_post(db, user, post, connection, status="pending")
    post.status = "scheduled"
    db.flush()

    with pytest.raises(ToolError) as raised:
        await update_draft(post_id=created["id"], parts=[{"text": "edited"}])
    body = _error(raised)
    assert body["code"] == "conflict"
    # The way out is named: the publisher owns the transition, not this tool.
    assert "cancel_scheduled" in body["hint"]


# --------------------------------------------------------------------------- #
# Target resolution
# --------------------------------------------------------------------------- #
async def test_two_x_accounts_make_the_target_explicit(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft

    user, _first = solo
    second = make_x_connection(
        db, user, platform_user_id="2", platform_username="second",
        created_at=_CONNECTED_AT,
    )

    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    body = _error(raised)
    assert body["code"] == "account_choice_required"
    assert {account["handle"] for account in body["accounts"]} == {"me", "second"}

    named = (
        await create_draft(parts=[{"text": "one"}], connection_id=str(second.id))
    )["draft"]
    assert named["handle"] == "second"


async def test_a_threads_account_drafts_and_an_instagram_one_is_a_fact(db, fake_redis, solo):
    """Drafts reach X, Threads, Bluesky and LinkedIn accounts.
    Any other platform's account is answered with the fact (a
    result, not an error)."""
    from app.mcp.tools_drafts import create_draft

    user, _connection = solo
    threads = make_threads_connection(db, user)
    linkedin = make_threads_connection(db, user, platform="linkedin", platform_user_id="li")
    # A network with no provider (each new network has one now; a preview one answers
    # ``network_not_available``): a made-up platform.
    instagram = make_threads_connection(db, user, platform="myspace", platform_user_id="ig")

    made = await create_draft(
        parts=[{"text": "one"}, {"text": "two"}], connection_id=str(threads.id),
        topic_tag="Postory",
    )
    assert made["draft"]["platform"] == "threads"
    assert made["draft"]["topic_tag"] == "Postory"
    assert made["acting_as"]["threads"] == threads.platform_username

    made = await create_draft(parts=[{"text": "one"}], connection_id=str(linkedin.id))
    assert made["draft"]["platform"] == "linkedin"

    body = await create_draft(parts=[{"text": "one"}], connection_id=str(instagram.id))
    assert body["code"] == "unsupported_platform"
    assert body["message"] == (
        "create_draft works with X, Threads, Bluesky, LinkedIn, Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon, "
        "Telegram and Discord "
        "accounts; this connection is a Myspace account."
    )

    # A topic is a Threads setting: refused, not dropped, on an X draft.
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}], connection_id=str(_connection.id),
                           topic_tag="Postory")
    assert _error(raised)["code"] == "invalid_argument"


async def test_no_x_account_is_its_own_code(db, monkeypatch, fake_redis, meta_preview):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db)
    make_threads_connection(db, user, platform="instagram")
    as_caller(monkeypatch, db, user)

    # A state the user fixes, not a failed call: a normal result with the same
    # body (`errors.SETUP_STATES`), and still audited under its code. An
    # Instagram account is none of the four a draft can go to. A plain draft saves
    # without one (test_view_mode.py); one to schedule needs it.
    body = await create_draft(parts=[{"text": "one"}], scheduled_at="next_slot")
    assert body["code"] == "no_account"
    assert "acting_as" in body
    # Only the user can connect one, so the answer names the page
    # (`accounts._require_connections`).
    from app.mcp.links import accounts_url

    assert body["connect_url"] == accounts_url()
    assert accounts_url() in body["hint"]
    assert db.query(Post).count() == 0


async def test_another_users_draft_is_not_found(db, monkeypatch, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft

    mine = (await create_draft(parts=[{"text": "one"}]))["draft"]

    stranger = make_user(db)
    make_x_connection(
        db, stranger, platform_user_id="9", platform_username="stranger",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, stranger)
    with pytest.raises(ToolError) as raised:
        await get_draft(post_id=mine["id"])
    assert _error(raised)["code"] == "not_found"


# --------------------------------------------------------------------------- #
# The write gate
# --------------------------------------------------------------------------- #
async def test_the_gate_refuses_an_unverified_account(db, monkeypatch, fake_redis):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db, is_email_verified=False)
    make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    assert _error(raised)["code"] == "email_unverified"


async def test_the_gate_refuses_a_paused_account(db, monkeypatch, fake_redis):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db, mcp_access_paused_at=datetime.now(timezone.utc))
    make_x_connection(
        db, user, platform_user_id="1", platform_username="me",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)

    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    assert _error(raised)["code"] == "access_paused"


async def test_the_kill_switch_stops_writes_and_leaves_reads_alone(
    db, monkeypatch, fake_redis, solo
):
    from app.mcp.tools_drafts import create_draft, list_drafts

    monkeypatch.setattr(settings, "mcp_writes_enabled", False)
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    assert _error(raised)["code"] == "writes_disabled"
    # A switch named "writes" must never turn reading off.
    assert (await list_drafts())["items"] == []


# --------------------------------------------------------------------------- #
# list_drafts
# --------------------------------------------------------------------------- #
async def test_list_drafts_summarises_pages_and_filters(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, list_drafts

    user, connection = solo
    long_text = "x" * 200
    older = (
        await create_draft(
            parts=[{"text": long_text}, {"text": "two"}], event_date="2026-09-20"
        )
    )["draft"]
    newer = (await create_draft(parts=[{"text": "new"}], event_date="2026-09-21"))[
        "draft"
    ]
    make_post_media(db, _post(db, older), user_id=user.id)
    # One transaction's clock ties every row: the older draft was made earlier.
    _post(db, older).created_at = _CONNECTED_AT
    db.flush()

    page = await list_drafts(limit=1)
    assert [item["id"] for item in page["items"]] == [newer["id"]]
    assert page["has_more"] is True

    rest = await list_drafts(limit=1, cursor=page["next_cursor"])
    assert rest["has_more"] is False and "next_cursor" not in rest
    summary = rest["items"][0]
    assert summary["id"] == older["id"]
    assert summary["part_count"] == 2
    assert summary["media_count"] == 1
    assert summary["created_via"] == "mcp"
    assert summary["status"] == "draft"
    assert summary["event_date"].startswith("2026-09-20")
    assert summary["target"] == {
        "connection_id": str(connection.id),
        "platform": "x",
        "handle": "me",
    }
    # A summary is a summary: part-1 text is cut, and it says so.
    assert summary["text"] == "x" * 140 and summary["text_truncated"] is True

    with_media = await list_drafts(has_media=True)
    assert [item["id"] for item in with_media["items"]] == [older["id"]]
    assert (await list_drafts(created_via="web"))["items"] == []


async def test_the_latest_draft_is_the_one_made_last_on_every_page(db, fake_redis, solo):
    """"post my latest draft" took a draft planned for next month,
    made long ago: drafts come newest made first, and pages keep that order."""
    from app.mcp.tools_drafts import create_draft, list_drafts

    made = []
    for day, planned in ((1, "2027-03-01"), (2, None), (3, "2027-01-10")):
        extra = {"event_date": planned} if planned else {}
        draft = (await create_draft(parts=[{"text": f"made on day {day}"}], **extra))["draft"]
        _post(db, draft).created_at = datetime(2026, 12, day, tzinfo=timezone.utc)
        db.flush()
        made.append(draft["id"])

    seen, cursor = [], None
    while True:
        page = await list_drafts(limit=1, cursor=cursor)
        seen += page["items"]
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    assert [i["id"] for i in seen] == made[::-1]
    assert [i["created_at"][:10] for i in seen] == ["2026-12-03", "2026-12-02", "2026-12-01"]
    # A date range still filters by the planned day.
    assert [i["id"] for i in (await list_drafts(date_from="2027-02-01"))["items"]] == [made[0]]


async def test_a_forged_draft_cursor_is_refused(db, fake_redis, solo):
    """A cursor is opaque, so anything we would not have issued is one error —
    never a silent page 1, which an agent would read as page 5."""
    from app.mcp.common import encode_cursor
    from app.mcp.tools_drafts import list_drafts

    forged = [
        "not a cursor at all",
        encode_cursor({"x": 1}),  # our encoding, not our shape
        encode_cursor({"i": "not-a-uuid"}),
        encode_cursor({"i": 12}),
        # Well-formed, and a post that is not this caller's: `list_posts` scopes
        # the lookup and then ignores the miss, which would be page 1 dressed up
        # as page 5.
        encode_cursor({"i": str(uuid.uuid4())}),
    ]
    for cursor in forged:
        with pytest.raises(ToolError) as raised:
            await list_drafts(cursor=cursor)
        assert "bad_cursor" in str(raised.value), cursor


async def test_another_users_post_is_not_a_cursor(db, monkeypatch, fake_redis, solo):
    from app.mcp.common import encode_cursor
    from app.mcp.tools_drafts import create_draft, list_drafts

    mine = (await create_draft(parts=[{"text": "one"}]))["draft"]

    stranger = make_user(db)
    make_x_connection(
        db, stranger, platform_user_id="9", platform_username="stranger",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, stranger)
    with pytest.raises(ToolError) as raised:
        await list_drafts(cursor=encode_cursor({"i": mine["id"]}))
    assert "bad_cursor" in str(raised.value)
