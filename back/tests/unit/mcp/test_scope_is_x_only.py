"""An MCP caller reaches its OWN accounts, and nothing else.

Since drafts, publishing and the calendar reach X,
Threads and Bluesky accounts (``accounts.publish_platforms()``), and since S2 so
do the archive, search and insights (``accounts.ARCHIVE_PLATFORMS``); the
X-only reads keep the X scope this file was written for, and the refusals
below are theirs.

This is the security half of step 5. There is no admin cross-user override, so there is no code path left that takes a user id from
a call — but "there is no path" is exactly the kind of claim that rots, so the
four refusals are pinned here:

* another user's connection id → ``not_found``, never their data;
* the caller's own NON-X connection on an X-only tool → ``unsupported_platform``
  (answered as a result, ``errors.SETUP_STATES``), not an empty page (the old
  behaviour, which reads to an agent as "your archive is empty");
* no X account at all → ``no_x_account``;
* two X accounts, no default, and a call that names none →
  ``account_choice_required``, with the accounts to choose from. Never a guess
  (reads and writes alike; the user's default answers when set — the
  tool-level cases are ``test_multi_account.py`` and
  ``test_mcp_default_account.py``).

The last tests drive the real tools end to end, because the scoping only
matters if a tool actually goes through it — and the DRAFT tools are pinned
here too: scoping the accounts left them listing, rewriting and deleting the
user's Threads and Bluesky drafts, which no user of an "X (Twitter)" AI-app
connector could have expected. A draft with no account at all stays in scope.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.accounts import ACCOUNT_CHOICE_HINT
from app.mcp.auth import McpCaller
from app.mcp.common import (
    read_connections,
    resolve_read_scope,
    resolve_write_target,
)
from app.mcp.draft_accounts import send_target
from app.mcp.errors import McpFailure, error_body
from app.mcp.registry import SCOPE_READ
from app.models.x_import import XImportedPost
from tests.factories import (
    make_post,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

#: Connect order is ``(created_at, id)`` and ``created_at`` defaults to
#: ``func.now()`` — the TRANSACTION timestamp, identical for every row a test
#: creates — so every connection here is stamped explicitly. It has to be
#: DISTINCT, not merely set: the plan cap suspends by connect order, and two
#: rows sharing a timestamp fall back to a random uuid, which would make "the
#: first account is the active one" true only half the time.
_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _caller(user, scopes=(SCOPE_READ,)) -> McpCaller:
    return McpCaller(user_id=user.id, is_admin=False, scopes=frozenset(scopes))


@pytest.fixture()
def accounts(db):
    """One user with an X account, a Threads account, and a stranger."""
    user = make_user(db)
    stranger = make_user(db)
    x_conn = make_x_connection(
        db, user, platform_user_id="1", platform_username="mine",
        created_at=_CONNECTED_AT,
    )
    threads = make_threads_connection(
        db, user, platform_user_id="t1", created_at=_CONNECTED_AT + timedelta(days=1)
    )
    theirs = make_x_connection(
        db, stranger, platform_user_id="9", platform_username="stranger",
        created_at=_CONNECTED_AT,
    )
    return user, x_conn, threads, theirs


def _second_account(db, user):
    """A later X account of the same user (see ``_CONNECTED_AT``)."""
    return make_x_connection(
        db, user, platform_user_id="2", platform_username="second",
        created_at=_CONNECTED_AT + timedelta(days=2),
        # The factory defaults these to 1000/100; this test asserts what the
        # tool reports, so leave X's own numbers unknown unless one is set.
        followers_count=None,
        following_count=None,
    )


def _post(db, conn, user, *, text, posted_at):
    row = XImportedPost(
        user_id=user.id,
        social_connection_id=conn.id,
        platform_post_id=uuid.uuid4().hex[:12],
        text=text,
        posted_at=posted_at,
    )
    db.add(row)
    db.flush()
    return row


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #
def test_the_default_read_scope_is_the_one_x_account_never_another_platform(
    db, accounts
):
    user, x_conn, threads, theirs = accounts
    assert resolve_read_scope(db, _caller(user)) == [x_conn.id]


def test_two_x_accounts_and_a_read_naming_none_asks_or_takes_the_default(db, accounts):
    """A read covers exactly ONE account — two archives in one answer is the
    mix we ruled out. With no default it asks which;
    with one, the default answers, and a named account still wins."""
    user, x_conn, _, _ = accounts
    second = _second_account(db, user)

    with pytest.raises(McpFailure) as raised:
        resolve_read_scope(db, _caller(user))
    assert raised.value.code == "account_choice_required"

    user.mcp_default_connection_id = second.id
    db.flush()
    assert resolve_read_scope(db, _caller(user)) == [second.id]
    assert resolve_read_scope(db, _caller(user), x_conn.id) == [x_conn.id]


def test_a_write_naming_no_account_still_asks(db, accounts):
    """Picking the handle a post goes out from is never a guess: without the
    user's own default it asks."""
    user, x_conn, _, _ = accounts
    second = _second_account(db, user)

    with pytest.raises(McpFailure) as raised:
        resolve_write_target(db, _caller(user))
    assert raised.value.code == "account_choice_required"
    assert [a["connection_id"] for a in raised.value.fields["accounts"]] == [
        str(x_conn.id),
        str(second.id),
    ]


def test_another_users_connection_is_not_found(db, accounts):
    user, _, _, theirs = accounts
    with pytest.raises(McpFailure) as raised:
        resolve_read_scope(db, _caller(user), theirs.id)
    assert raised.value.code == "not_found"


def test_a_non_x_connection_of_ones_own_is_refused_by_platform(db, accounts):
    """Not ``not_found``: the id is real and the user owns it. Saying "not
    found" would send an agent hunting a typo when the answer is "X only"."""
    user, _, threads, _ = accounts
    with pytest.raises(McpFailure) as raised:
        resolve_read_scope(db, _caller(user), threads.id)
    assert raised.value.code == "unsupported_platform"




def test_no_x_account_says_so(db):
    user = make_user(db)
    make_threads_connection(db, user, platform_user_id="t2")
    with pytest.raises(McpFailure) as raised:
        read_connections(db, _caller(user))
    assert raised.value.code == "no_x_account"


# --------------------------------------------------------------------------- #
# Writes — exactly one account, never a guess
# --------------------------------------------------------------------------- #
def test_a_single_x_account_is_the_write_target(db, accounts):
    user, x_conn, _, _ = accounts
    assert resolve_write_target(db, _caller(user)).id == x_conn.id


def test_two_x_accounts_and_no_choice_asks(db, accounts):
    user, x_conn, _, _ = accounts
    second = _second_account(db, user)

    with pytest.raises(McpFailure) as raised:
        resolve_write_target(db, _caller(user))
    assert raised.value.code == "account_choice_required"
    # The choice travels with the refusal, so the agent can ask one question.
    assert raised.value.fields["accounts"] == [
        {"connection_id": str(x_conn.id), "platform": "x", "handle": "mine",
         "label": "@mine · X"},
        {"connection_id": str(second.id), "platform": "x", "handle": "second",
         "label": "@second · X"},
    ]
    assert raised.value.fields["can_set_default"] is True
    # One option per account, by label — never "X only".
    assert raised.value.fields["hint"] == ACCOUNT_CHOICE_HINT


def test_the_drafts_own_connection_is_the_fallback_before_asking(db, accounts):
    """What publish/schedule pass: the draft already names an account, and
    guessing "the first one" would post to the wrong handle."""
    user, _x_conn, _, _ = accounts
    second = _second_account(db, user)

    draft = make_post(db, user, social_connection_id=second.id)
    assert send_target(db, _caller(user), draft).id == second.id
    # A draft that names no account asks, rather than silently taking the older one.
    with pytest.raises(McpFailure) as raised:
        send_target(db, _caller(user), make_post(db, user, social_connection_id=None))
    assert raised.value.code == "account_choice_required"


def test_a_named_non_x_write_target_is_refused(db, accounts):
    user, _, threads, _ = accounts
    with pytest.raises(McpFailure) as raised:
        resolve_write_target(db, _caller(user), threads.id)
    assert raised.value.code == "unsupported_platform"


# --------------------------------------------------------------------------- #
# The whole tool, through the registry wrapper
# --------------------------------------------------------------------------- #
@pytest.fixture()
def connected(db, monkeypatch, accounts):
    """Fake only the SDK's token context — everything downstream is real."""
    user, x_conn, threads, theirs = accounts
    as_caller(monkeypatch, db, user)
    return user, x_conn, threads, theirs


async def test_list_posts_reads_only_the_callers_own_x_archive(
    db, fake_redis, connected
):
    from app.mcp.tools_content import list_posts

    user, x_conn, _, theirs = connected
    _post(db, x_conn, user, text="mine",
          posted_at=datetime(2026, 8, 10, tzinfo=timezone.utc))
    _post(db, theirs, user, text="theirs",
          posted_at=datetime(2026, 8, 11, tzinfo=timezone.utc))
    db.flush()

    # X + Threads is two archive accounts: name the X one.
    page = await list_posts(connection_id=str(x_conn.id), include_total=True)
    assert [item["text"] for item in page["items"]] == ["mine"]
    assert page["total"] == 1
    # One account in scope, so no per-item handle and no cursor.
    assert "handle" not in page["items"][0]
    assert page["has_more"] is False and "next_cursor" not in page


async def test_list_posts_refuses_a_foreign_connection_id(db, fake_redis, connected):
    from app.mcp.tools_content import list_posts

    _, _, threads, theirs = connected
    with pytest.raises(ToolError) as raised:
        await list_posts(connection_id=str(theirs.id))
    assert "not_found" in str(raised.value)

    # The user's own Threads archive is in scope — its (empty)
    # page, named, never the X account's rows.
    body = await list_posts(connection_id=str(threads.id))
    assert "code" not in body and body["items"] == []
    assert body["acting_as"]["threads"] == threads.platform_username
    assert "x" not in body["acting_as"]


async def test_a_forged_cursor_is_refused(db, fake_redis, connected):
    from app.mcp.tools_content import list_posts

    _, x_conn, _, _ = connected
    with pytest.raises(ToolError) as raised:
        # X + Threads: name the account, else account_choice_required comes first.
        await list_posts(connection_id=str(x_conn.id), cursor="../../etc/passwd")
    assert "bad_cursor" in str(raised.value)


async def test_the_draft_tools_scope_to_the_publishing_platforms_posts(
    db, fake_redis, connected, meta_preview
):
    """Scoping the ACCOUNTS is not scoping the POSTS.

    ``list_drafts`` passes no connection when the caller names none, and
    ``get_draft`` / ``update_draft`` / ``delete_draft`` took any post id the
    user owned. X, Threads, Bluesky and LinkedIn drafts are this surface's
    (LinkedIn Personal); a draft aimed at any
    other platform is hidden. A draft with NO account stays in scope: one
    legitimately has none. A draft on a network in preview the user may not
    use (Instagram) is their own account, so it is refused by
    name — ``network_not_available`` (item H) — not hidden.
    """
    import app.main  # noqa: F401 — registers the REST-only operations
    from app.api.v1_invoke import run_operation
    from app.mcp.auth import resolve_caller
    from app.mcp.tools_drafts import get_draft, list_drafts, update_draft
    from app.mcp.tools_removal import archive_draft

    user, x_conn, threads, _ = connected
    linkedin = make_threads_connection(db, user, platform="linkedin", platform_user_id="li")
    instagram = make_threads_connection(db, user, platform="instagram", platform_user_id="ig")
    on_x = make_post(db, user, content="x draft", social_connection_id=x_conn.id)
    untargeted = make_post(db, user, content="no account yet")
    on_threads = make_post(
        db, user, content="threads draft", social_connection_id=threads.id
    )
    on_linkedin = make_post(
        db, user, content="linkedin draft", social_connection_id=linkedin.id
    )
    on_instagram = make_post(
        db, user, content="instagram draft", social_connection_id=instagram.id
    )
    # A network the registry does not know: off this surface for everyone.
    elsewhere = make_threads_connection(db, user, platform="myspace", platform_user_id="pin")
    on_elsewhere = make_post(db, user, content="myspace draft", social_connection_id=elsewhere.id)
    db.flush()

    for conn, own in ((x_conn, on_x), (threads, on_threads)):
        listed = {
            item["id"] for item in (await list_drafts(connection_id=str(conn.id)))["items"]
        }
        assert listed == {str(own.id), str(untargeted.id)}
    assert (await get_draft(post_id=str(on_threads.id)))["draft"]["platform"] == "threads"
    assert (await get_draft(post_id=str(on_linkedin.id)))["draft"]["platform"] == "linkedin"

    # Uniform `not_found`, like every other foreign id here: "wrong platform"
    # would say more about the account than a refusal needs to. A closed
    # preview network names itself instead. Each call is made inside its own
    # `raises`, so a failed assert leaves no coroutine un-awaited.
    calls = (
        lambda pid: get_draft(post_id=pid),
        lambda pid: update_draft(post_id=pid, parts=[{"text": "rewritten"}]),
        lambda pid: archive_draft(post_id=pid),
    )
    for post, code in ((on_elsewhere, '"code":"not_found"'),
                       (on_instagram, '"code":"network_not_available"')):
        for call in calls:
            with pytest.raises(ToolError) as raised:
                await call(str(post.id))
            assert code in str(raised.value).replace(" ", "")
        # The permanent delete is REST-only: the same scoping.
        with pytest.raises(McpFailure) as refused:
            await run_operation("delete_draft", resolve_caller(), post_id=str(post.id))
        assert code in json.dumps(error_body(refused.value)).replace(" ", "")

    db.expire_all()
    assert db.get(type(on_instagram), on_instagram.id).content == "instagram draft"
    assert db.get(type(on_elsewhere), on_elsewhere.id).content == "myspace draft"
    # …and the untargeted draft is still the surface's to edit.
    edited = await update_draft(post_id=str(untargeted.id), parts=[{"text": "kept"}])
    # A write echoes the LEAN draft — chars, not text — so what was written is
    # read back through `get_draft`, which the X-only scope still allows here.
    assert edited["draft"]["parts"][0]["chars"] == len("kept")
    reread = (await get_draft(post_id=str(untargeted.id)))["draft"]
    assert reread["parts"][0]["text"] == "kept"


async def test_list_accounts_lists_every_platform_it_may_work_with(
    db, fake_redis, connected
):
    """Every listed account is one the user may work with: a channel paused until
    paid for is not listed at all (proved in
    test_channel_plan.test_a_paused_channel_exists_only_for_settings_channels), so
    `suspended` is always false. Threads is listed with its own limits and its
    posts/replies counts, never roster ones."""
    from app.mcp.tools_accounts import list_accounts

    user, x_conn, threads, _ = connected
    second = _second_account(db, user)
    _post(db, x_conn, user, text="mine",
          posted_at=datetime(2026, 8, 10, tzinfo=timezone.utc))
    db.flush()

    accounts = (await list_accounts())["accounts"]
    assert [a["handle"] for a in accounts] == ["mine", threads.platform_username, "second"]

    first, on_threads, other = accounts
    assert on_threads["platform"] == "threads"
    assert on_threads["archive"] == {"posts": 0, "replies": 0}
    assert on_threads["limits"]["text_max"] == 500
    assert on_threads["limits"]["links_max"] == 5
    assert on_threads["limits"]["multi_part"] is True
    assert first["limits"]["text_max"] == 25000
    assert (first["can_publish"], first.get("reason")) == (True, None)
    assert first["archive"]["posts"] == 1 and first["archive"]["replies"] == 0
    assert other["id"] == str(second.id)
    assert (other["suspended"], other["can_publish"], other.get("reason")) == (False, True, None)
