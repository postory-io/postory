"""Two X accounts: the MCP never guesses an account and never mixes two.

"when user asks something to do using mcp, he needs to
indicate account, or if not you should ask first with which account we will
work in this session.": a default account per
user, so the AI does not ask every time. So, for a user with two or more
accounts a tool reaches, reads and writes alike:

* a call that names a ``connection_id`` acts on that account, default or not;
* a call that names none acts on the user's default account and names it;
* with no default it is refused with ``account_choice_required``, one message,
  the accounts to choose from and ``can_set_default`` (the AI asks once and
  offers to make the answer the default);
* a named call returns that account's rows and none of the other's;
* a tool addressed by a post or delivery id needs no ``connection_id`` — the id
  fixes the account, and it is never silently swapped for the first one;
* ``list_accounts`` is the question "which accounts can you access?" and is
  never refused for there being several.

A user with ONE account a tool reaches names nothing, exactly as before. Since
drafts, deliveries and the calendar also reach
Threads and Bluesky accounts, and since S2 the archive reads do too
(``MULTI_PLATFORM_READS``), so for those an X account beside a Threads one is
two accounts; an X-only read would answer a Threads id with
``unsupported_platform``. Setting and clearing the default:
``test_mcp_default_account.py``.
"""

from __future__ import annotations

import inspect
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.mcp.common import ACCOUNT_CHOICE_MESSAGE
from app.mcp.registry import TOOL_MANIFEST
from app.mcp.server import MCP_INSTRUCTIONS
from app.models.x_import import XImportedPost, XImportedReply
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

pytestmark = pytest.mark.db

#: Distinct connect times: account order is ``(created_at, id)`` and the
#: transaction clock would tie every row this file creates (backend standards).
_CONNECTED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
_POSTED_AT = datetime(2026, 8, 10, tzinfo=timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


# --------------------------------------------------------------------------- #
# Seeding — every row's text starts with the handle of the account it is on
# --------------------------------------------------------------------------- #
def _seed(db, user, conn, handle: str) -> None:
    """A post, a reply, a draft and a delivery on ``conn``."""
    db.add(XImportedPost(
        user_id=user.id, social_connection_id=conn.id,
        platform_post_id=uuid.uuid4().hex[:12], text=f"{handle} post",
        posted_at=_POSTED_AT,
    ))
    db.add(XImportedReply(
        user_id=user.id, social_connection_id=conn.id,
        platform_post_id=uuid.uuid4().hex[:12], text=f"{handle} reply",
        posted_at=_POSTED_AT, parent_post_id=f"{handle}-parent",
        parent_text="a parent",
    ))
    make_post(db, user, content=f"{handle} draft", social_connection_id=conn.id)
    # No primary account, delivered to `conn` — the web's multi-account shape.
    # It must not leak into the OTHER account's `list_drafts` as "unassigned".
    scheduled = make_post(db, user, content=f"{handle} scheduled", status="scheduled")
    make_scheduled_post(
        db, user, scheduled, conn,
        scheduled_at=datetime.now(timezone.utc) + timedelta(days=3),
    )
    db.flush()


def _seed_user_wide(db, user, threads) -> None:
    make_post(db, user, content="nobody draft")  # never aimed at any account
    make_post(db, user, content="threads draft", social_connection_id=threads.id)
    db.flush()


@pytest.fixture()
def pair(db, monkeypatch):
    """A user with X accounts ``alpha`` and ``beta``, a Threads account, and a
    stranger with an X account of their own."""
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    alpha = make_x_connection(
        db, user, platform_user_id="1", platform_username="alpha",
        created_at=_CONNECTED_AT,
    )
    beta = make_x_connection(
        db, user, platform_user_id="2", platform_username="beta",
        created_at=_CONNECTED_AT + timedelta(days=1),
    )
    threads = make_threads_connection(
        db, user, platform_user_id="t1", created_at=_CONNECTED_AT + timedelta(days=2)
    )
    stranger = make_user(db)
    theirs = make_x_connection(
        db, stranger, platform_user_id="9", platform_username="stranger",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, user)
    return user, alpha, beta, threads, theirs


@pytest.fixture()
def solo(db, monkeypatch):
    """A user with ONE X account (``alpha``) and a Threads account."""
    user = make_user(db)
    alpha = make_x_connection(
        db, user, platform_user_id="1", platform_username="alpha",
        created_at=_CONNECTED_AT,
    )
    threads = make_threads_connection(
        db, user, platform_user_id="t1", created_at=_CONNECTED_AT + timedelta(days=1)
    )
    as_caller(monkeypatch, db, user)
    return user, alpha, threads


@pytest.fixture()
def no_embeddings():
    """Kept for the signatures: the searches match words now."""


# --------------------------------------------------------------------------- #
# The listing reads, driven through the real tools
# --------------------------------------------------------------------------- #
def _tool(name: str):
    return TOOL_MANIFEST[name].fn


#: Every account-scoped listing read, with the arguments it needs besides
#: ``connection_id``. A new one joins here.
READS = {
    "list_posts": {},
    "list_replies": {},
    "search_posts": {"query": "post reply parent"},
    "search_replies": {"query": "post reply parent"},
    "search_replies_by_parent": {"query": "post reply parent"},
    "get_archive_summary": {},
    "list_scheduled": {"status": "all"},
    "list_drafts": {"status": "all"},
}


#: The reads over X, Threads and Bluesky accounts; the rest read X's alone.
MULTI_PLATFORM_READS = {
    "list_drafts", "list_scheduled",
    # The archive reads.
    "list_posts", "list_replies", "search_posts", "search_replies",
    "search_replies_by_parent", "get_archive_summary",
}


def _marks(name: str, body: dict) -> set[str]:
    """Which accounts' rows came back: the handle every seeded text starts with."""
    if name == "get_archive_summary":
        texts = [account["handle"] for account in body["accounts"]]
    elif name == "search_replies_by_parent":
        texts = [reply["text"] for group in body["items"] for reply in group["replies"]]
    else:
        texts = [item["text"] for item in body["items"]]
    return {re.match(r"[a-z]+", text).group() for text in texts}


def _set_default(user, conn) -> None:
    """What ``set_default_account`` stores, written straight to the column."""
    user.mcp_default_connection_id = conn.id if conn is not None else None


def _expected(name: str, handle: str) -> set[str]:
    # A named `list_drafts` also carries drafts never aimed at any account.
    return {handle, "nobody"} if name == "list_drafts" else {handle}


#: The reads that answer every account, merged, where the others ask
#: (``accounts.merged_read_connections``:, the searches,
#: the archive listings, the drafts and the data summary 2026-12-12; the
#: comments and the numbers: ``test_every_account_reads.py``). One account's
#: own facts still ask: its post profile.
ASKING_READS = {"get_voice_profile": {}}


async def test_list_drafts_naming_no_account_with_no_default_lists_every_accounts(db, fake_redis, pair):
    """"Post my latest draft" (Claude): asked which account, the model guessed one and took an old draft.
    With a default the list stays that account's."""
    user, alpha, beta, threads, _ = pair
    _seed(db, user, alpha, "alpha")
    _seed(db, user, beta, "beta")
    _seed_user_wide(db, user, threads)

    body = await _tool("list_drafts")(status="all")
    assert _marks("list_drafts", body) == {"alpha", "beta", "threads", "nobody"}
    assert "connection_id" not in body["acting_as"]

    _set_default(user, beta)
    db.flush()
    body = await _tool("list_drafts")(status="all")
    assert _marks("list_drafts", body) == {"beta", "nobody"}


async def test_the_data_summary_naming_no_account_lists_every_one(db, fake_redis, pair):
    """The daily brief's first step asked which account."""
    user, alpha, beta, threads, theirs = pair
    body = await _tool("get_archive_summary")()
    assert [a["id"] for a in body["accounts"]] == [str(alpha.id), str(beta.id), str(threads.id)]


@pytest.mark.parametrize("name", sorted(ASKING_READS))
async def test_a_read_naming_no_account_asks_when_there_is_no_default(
    name, db, fake_redis, no_embeddings, pair
):
    """A read with 2+ accounts, none named and no default asks.

    It once answered from the most recently imported account; the user gets the
    question instead, once, answered for good by a default.
    """
    user, alpha, beta, threads, _ = pair
    _seed(db, user, alpha, "alpha")
    _seed(db, user, beta, "beta")
    _seed_user_wide(db, user, threads)

    with pytest.raises(ToolError) as raised:
        await _tool(name)(**ASKING_READS[name])
    body = _error(raised)
    assert body["code"] == "account_choice_required", name
    assert body["can_set_default"] is True
    offered = [a["connection_id"] for a in body["accounts"]]
    assert offered[:2] == [str(alpha.id), str(beta.id)]


async def test_the_calendar_naming_no_account_lists_every_account_when_there_is_no_default(
    db, fake_redis, no_embeddings, pair
):
    """"show my calendar" asked which account first (and a daily
    brief read it once per account). With no default, every account's
    deliveries come back in one list, each row naming its account; the
    included drafts of every account too, a shared one once."""
    user, alpha, beta, threads, theirs = pair
    _seed(db, user, alpha, "alpha")
    _seed(db, user, beta, "beta")
    _seed_user_wide(db, user, threads)
    from app.models.user import User

    _seed(db, db.get(User, theirs.user_id), theirs, "stranger")
    queued = make_post(db, user, content="threads scheduled", status="scheduled")
    make_scheduled_post(db, user, queued, threads, scheduled_at=datetime.now(timezone.utc) + timedelta(days=4))
    db.flush()

    body = await _tool("list_scheduled")(include=["drafts"])
    assert _marks("list_scheduled", body) == {"alpha", "beta", "threads"}
    by_handle = {item["text"].split()[0]: item for item in body["items"]}
    assert by_handle["alpha"]["connection_id"] == str(alpha.id) and by_handle["alpha"]["handle"] == "alpha"
    assert by_handle["beta"]["connection_id"] == str(beta.id) and by_handle["beta"]["platform"] == "x"
    assert by_handle["threads"]["connection_id"] == str(threads.id)
    assert [a["connection_id"] for a in body["accounts"]] == [str(alpha.id), str(beta.id), str(threads.id)]
    assert all(a["label"] for a in body["accounts"]) and "account" not in body
    # Soonest first across the accounts.
    times = [item["scheduled_at"] for item in body["items"]]
    assert times == sorted(times)
    drafts = [d["text"] for d in body["drafts"]]
    assert sorted(drafts) == ["alpha draft", "beta draft", "nobody draft", "threads draft"]
    # No one account answered: acting_as names none.
    assert not {"x", "threads", "bluesky"} & set(body.get("acting_as") or {})
    # A named account and the default still win.
    named = await _tool("list_scheduled")(connection_id=str(beta.id))
    assert _marks("list_scheduled", named) == {"beta"} and "accounts" not in named
    _set_default(user, alpha)
    db.flush()
    assert _marks("list_scheduled", await _tool("list_scheduled")()) == {"alpha"}


async def test_every_write_naming_no_account_still_asks(db, fake_redis, no_embeddings, pair):
    """The merge is the calendar's alone: a write never guesses an account."""
    user, alpha, beta, threads, _ = pair
    with pytest.raises(ToolError) as raised:
        await _tool("create_draft")(parts=[{"text": "which account?"}])
    assert _error(raised)["code"] == "account_choice_required"


@pytest.mark.parametrize("name", sorted(READS))
async def test_a_read_naming_no_account_answers_from_the_default(
    name, db, fake_redis, no_embeddings, pair
):
    """The default answers, and an account the call names still wins over it."""
    user, alpha, beta, threads, _ = pair
    _seed(db, user, alpha, "alpha")
    _seed(db, user, beta, "beta")
    _seed_user_wide(db, user, threads)
    _set_default(user, beta)
    db.flush()

    body = await _tool(name)(**READS[name])
    assert _marks(name, body) == _expected(name, "beta"), name
    assert body["acting_as"]["x"] == "beta"

    named = await _tool(name)(connection_id=str(alpha.id), **READS[name])
    assert _marks(name, named) == _expected(name, "alpha"), name


@pytest.mark.parametrize("name", sorted(READS))
async def test_a_named_read_returns_only_that_accounts_rows(
    name, db, fake_redis, no_embeddings, pair
):
    user, alpha, beta, threads, _ = pair
    _seed(db, user, alpha, "alpha")
    _seed(db, user, beta, "beta")
    _seed_user_wide(db, user, threads)

    for conn, handle in ((alpha, "alpha"), (beta, "beta")):
        body = await _tool(name)(connection_id=str(conn.id), **READS[name])
        assert _marks(name, body) == _expected(name, handle), (name, handle)


@pytest.mark.parametrize("name", sorted(READS))
async def test_a_single_account_user_names_nothing(
    name, db, fake_redis, no_embeddings, solo
):
    """One account the tool reaches: never asked, no default needed."""
    user, alpha, threads = solo
    _seed(db, user, alpha, "alpha")
    make_post(db, user, content="nobody draft")
    if name in MULTI_PLATFORM_READS:
        # X beside Threads is two accounts for these reads: make it one.
        db.delete(threads)
    db.flush()

    body = await _tool(name)(**READS[name])
    assert _marks(name, body) == _expected(name, "alpha")


@pytest.mark.parametrize("name", sorted(READS))
async def test_a_foreign_or_non_x_account_is_refused(
    name, db, fake_redis, no_embeddings, pair
):
    user, _, _, threads, theirs = pair
    _seed_user_wide(db, user, threads)

    with pytest.raises(ToolError) as raised:
        await _tool(name)(connection_id=str(theirs.id), **READS[name])
    assert _error(raised)["code"] == "not_found"
    assert "list_accounts" in _error(raised)["hint"]

    body = await _tool(name)(connection_id=str(threads.id), **READS[name])
    if name in MULTI_PLATFORM_READS:
        # Threads is a publishing and archive account: its own rows, nothing refused.
        assert "code" not in body
        assert body["acting_as"]["threads"] == threads.platform_username
    else:
        # A fact about the tool, answered as a result (`errors.SETUP_STATES`).
        assert body["code"] == "unsupported_platform"
        assert body["platform"] == "threads"
        assert body["message"].startswith(f"{name} reads X accounts' data")


async def test_list_drafts_still_serves_a_user_with_no_x_account(
    db, monkeypatch, fake_redis
):
    """A draft needs no account, so the several-accounts rule never turns an
    empty-handed user away."""
    from app.mcp.tools_drafts import list_drafts

    user = make_user(db)
    make_threads_connection(db, user, platform_user_id="t9")
    draft = make_post(db, user, content="nobody draft")
    db.flush()
    as_caller(monkeypatch, db, user)

    assert [item["id"] for item in (await list_drafts())["items"]] == [str(draft.id)]


# --------------------------------------------------------------------------- #
# list_accounts — "which accounts can you access?"
# --------------------------------------------------------------------------- #
async def test_list_accounts_answers_with_every_account_and_takes_no_arguments(
    db, fake_redis, pair
):
    from app.mcp.tools_accounts import list_accounts

    _, alpha, beta, threads, theirs = pair
    assert inspect.signature(TOOL_MANIFEST["list_accounts"].fn).parameters == {}

    accounts = (await list_accounts())["accounts"]
    assert [(a["id"], a["platform"], a["handle"]) for a in accounts] == [
        (str(alpha.id), "x", "alpha"),
        (str(beta.id), "x", "beta"),
        (str(threads.id), "threads", threads.platform_username),
    ]
    assert str(theirs.id) not in {a["id"] for a in accounts}


async def test_list_accounts_publishes_the_id_under_the_name_every_tool_takes(
    db, fake_redis, pair
):
    """`connection_id`, not only `id`.

    This listing is where an agent gets the id it then passes as
    `connection_id` on every other call, and it published the value under a
    different name — a rename the model has to perform, and one it gets wrong
    by passing the handle instead. Both keys, same value.
    """
    from app.mcp.tools_accounts import list_accounts

    accounts = (await list_accounts())["accounts"]

    assert accounts, "the fixture has two X accounts"
    for account in accounts:
        assert account["connection_id"] == account["id"]


async def test_a_channel_paused_until_paid_for_is_not_listed(db, fake_redis, pair, monkeypatch):
    """A channel paused until paid for does not exist to an AI app:
    not listed, and the rest say `suspended` false."""
    from app.mcp import tools_accounts
    from app.services import plan_limits

    _, alpha, beta, _, _ = pair
    # `owned_connections` imports `paused_connection_ids` from the package at call time.
    monkeypatch.setattr(plan_limits, "paused_connection_ids", lambda _db, _user_id: {beta.id})

    accounts = {a["handle"]: a for a in (await tools_accounts.list_accounts())["accounts"]}

    assert "beta" not in accounts
    assert accounts["alpha"]["suspended"] is False and "accounts_url" not in accounts["alpha"]


# --------------------------------------------------------------------------- #
# Writes and id-addressed tools
# --------------------------------------------------------------------------- #
async def test_create_draft_asks_then_targets_the_named_account(db, fake_redis, pair):
    from app.mcp.tools_drafts import create_draft

    _, alpha, beta, threads, _ = pair
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    body = _error(raised)
    # THE refusal, for reads and writes alike.
    assert body["code"] == "account_choice_required"
    assert body["message"] == ACCOUNT_CHOICE_MESSAGE
    # Two X accounts read apart — each by its own label.
    assert body["accounts"] == [
        {"connection_id": str(alpha.id), "platform": "x", "handle": "alpha",
         "label": "@alpha · X"},
        {"connection_id": str(beta.id), "platform": "x", "handle": "beta",
         "label": "@beta · X"},
        {"connection_id": str(threads.id), "platform": "threads",
         "handle": threads.platform_username,
         "label": f"@{threads.platform_username} · Threads"},
    ]
    assert body["can_set_default"] is True
    assert body["hint"] == (
        "Ask the user which account, one option per account, each named by its "
        'exact label from accounts ("all of them" only as an extra option), and '
        "offer to make the pick their default (set_default_account). Act only "
        "for the picked account(s), all only if the user says so; pass its "
        "connection_id (a draft: every pick in one connection_ids, one draft)."
    )

    draft = (
        await create_draft(parts=[{"text": "one"}], connection_id=str(beta.id))
    )["draft"]
    assert (draft["connection_id"], draft["handle"]) == (str(beta.id), "beta")


async def test_a_single_account_user_creates_a_draft_without_naming_it(
    db, fake_redis, solo
):
    from app.mcp.tools_drafts import create_draft

    _, alpha, threads = solo
    # X beside Threads is two accounts a draft can go to: the write asks.
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}])
    assert _error(raised)["code"] == "account_choice_required"

    db.delete(threads)
    db.flush()
    draft = (await create_draft(parts=[{"text": "one"}]))["draft"]
    assert draft["connection_id"] == str(alpha.id)


async def test_tools_addressed_by_id_act_on_the_rows_own_account(
    db, fake_redis, pair
):
    """The id fixes the account: nothing here names one, and nothing falls back
    to ``alpha`` (the older account) for a draft that is on ``beta``."""
    from app.mcp.tools_drafts import get_draft, update_draft
    from app.mcp.tools_publish import get_publish_status, preflight_publish

    user, alpha, beta, _, _ = pair
    on_beta = make_post(db, user, content="beta draft", social_connection_id=beta.id)
    queued = make_post(db, user, content="beta queued", status="scheduled")
    delivery = make_scheduled_post(
        db, user, queued, beta,
        scheduled_at=datetime.now(timezone.utc) + timedelta(days=3),
    )
    db.flush()

    got = (await get_draft(post_id=str(on_beta.id)))["draft"]
    assert got["connection_id"] == str(beta.id)

    edited = (
        await update_draft(post_id=str(on_beta.id), parts=[{"text": "beta edited"}])
    )["draft"]
    assert edited["connection_id"] == str(beta.id)
    # A write echoes the LEAN draft — chars, not text — so the text that landed
    # is read back through `get_draft`, on the same id, and it is still beta's.
    assert edited["parts"][0]["chars"] == len("beta edited")
    reread = (await get_draft(post_id=str(on_beta.id)))["draft"]
    assert reread["parts"][0]["text"] == "beta edited"
    assert reread["connection_id"] == str(beta.id)

    preflight = await preflight_publish(post_id=str(on_beta.id))
    assert preflight["preview"]["account"] == {
        "connection_id": str(beta.id),
        "platform": "x",
        "handle": "beta",
        "display_name": beta.platform_display_name,
    }

    # A delivery row's own account is an ownership check, not a listing scope.
    status = await get_publish_status(task_id=str(delivery.id))
    assert status is not None

    # Retargeting is the one place an id-addressed tool takes connection_id.
    moved = (
        await update_draft(post_id=str(on_beta.id), connection_id=str(alpha.id))
    )["draft"]
    assert moved["connection_id"] == str(alpha.id)


async def test_an_untargeted_draft_asks_before_preflight(db, fake_redis, pair):
    """A draft with no account has no account to fall back to, so publishing
    it is a choice the user makes — never "the first X account"."""
    from app.mcp.tools_publish import preflight_publish

    user, _, beta, _, _ = pair
    untargeted = make_post(db, user, content="nobody draft")
    db.flush()

    with pytest.raises(ToolError) as raised:
        await preflight_publish(post_id=str(untargeted.id))
    assert _error(raised)["code"] == "account_choice_required"

    named = await preflight_publish(
        post_id=str(untargeted.id), connection_id=str(beta.id)
    )
    assert named["preview"]["account"]["connection_id"] == str(beta.id)


# --------------------------------------------------------------------------- #
# What every connected agent reads first
# --------------------------------------------------------------------------- #
def test_the_instructions_tell_the_agent_to_ask_which_account():
    # The default first, then the question,
    # with the offer to save the answer as the default.
    assert "None named: the default." in MCP_INSTRUCTIONS
    # By each account's label, one option per account — never a
    # bare network list ("X, Threads, Bluesky or all").
    assert "one option per label" in MCP_INSTRUCTIONS
    assert "Threads, Bluesky or all" not in MCP_INSTRUCTIONS
    assert "offer `set_default_account`" in MCP_INSTRUCTIONS
    # "all" is the user's word, never the agent's default.
    # QA of: offered as an extra option, never read as "do not offer".
    assert "(all of them: extra, done if picked)" in MCP_INSTRUCTIONS
    # Several accounts are one draft, never one call per account.
    assert "Several accounts: ONE `create_draft`" in MCP_INSTRUCTIONS
    # Separate drafts (one call per account) when asked.
    assert "separate drafts if asked" in MCP_INSTRUCTIONS
    # And how the agent CHECKS the choice instead of only remembering it: every
    # result names the account it acted on (`mcp/identity.py`).
    assert "See acting_as." in MCP_INSTRUCTIONS
    assert "span all accounts" not in MCP_INSTRUCTIONS
