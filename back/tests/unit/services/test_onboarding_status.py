"""Onboarding checklist — DB-driven `get_onboarding_status` (`app.services.onboarding`).

Every item is decided by an `EXISTS` query in `_evaluate_items`, each against a different
table and each scoped by `user_id`. Stubbing `db.query(...).scalar()` to a constant (the
shape this file replaced) made all those queries answer identically, so a dropped
`user_id` filter, a swapped checklist key or a missing `status`/`is_admin_run`/`deleted_at`
predicate all still passed. These run against a real savepoint-isolated session with real
rows, and assert relatively so they never depend on other tenants' data.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.user import User
from app.models.mcp_oauth import McpOAuthGrant
from uuid import uuid4
from app.services.onboarding import (
    ONBOARDING_ITEMS,
    get_onboarding_status,
    show_onboarding,
    skip_all_onboarding,
)
from tests.factories import (
    make_post,
    make_scheduled_post,
    make_x_connection,
)
from tests.support.time import NOW

pytestmark = pytest.mark.db

ALL_KEYS = [item["key"] for item in ONBOARDING_ITEMS]


# ─── seeders: one per checklist item ─────────────────────────────────────────


def _seed_connect_account(db, user):
    make_x_connection(db, user)


def _seed_schedule_post(db, user):
    connection = make_x_connection(db, user)
    make_scheduled_post(db, user, make_post(db, user, status="draft"), connection)


def _seed_publish_post(db, user):
    make_post(db, user, status="archived")


# id -> (seeder, the full set of item keys that seeder legitimately ticks).
# A schedule needs a connection, so
# `connect_account` spills over — that is the product's rule, not slack.
SEEDERS: dict[str, tuple] = {
    "connect_account": (_seed_connect_account, {"connect_account"}),
    "first_post_via_schedule": (
        _seed_schedule_post,
        {"connect_account", "first_post"},
    ),
    # Publishing is the other half of the merged step — an archived post ticks
    # it without any scheduled row, and needs no connection.
    "first_post_via_publish": (_seed_publish_post, {"first_post"}),
}


def _seed_every_item(db, user, *, skip: str | None = None) -> None:
    """Create a qualifying row for every item, optionally omitting one."""
    connection = make_x_connection(db, user)
    if skip != "connect_ai":
        db.add(McpOAuthGrant(user_id=user.id, client_id=str(uuid4()), scopes=["postory"], token_version=user.token_version or 0))
        db.flush()
    if skip != "first_post":
        make_post(db, user, status="archived")


def _persisted_completed_at(db, user):
    """Read `onboarding_completed_at` straight out of the row, past the identity map."""
    return db.execute(
        select(User.onboarding_completed_at).where(User.id == user.id)
    ).scalar_one()


def _by_key(result):
    return {item.key: item for item in result.items}


# ─── get_onboarding_status — real session, real rows ─────────────────────────


class TestGetOnboardingStatusAgainstDatabase:
    def test_fresh_user_has_four_items_all_pending(self, db, user):
        result = get_onboarding_status(db, user)

        assert result.completed is False
        assert result.completed_count == 0
        assert result.skipped_count == 0
        assert result.total == 3
        assert [item.key for item in result.items] == ALL_KEYS
        assert all(not item.done for item in result.items)
        assert all(not item.skipped for item in result.items)
        assert _persisted_completed_at(db, user) is None

    @pytest.mark.parametrize("case", list(SEEDERS))
    def test_item_done_only_when_its_own_row_exists(self, db, user, case):
        seeder, expected_done = SEEDERS[case]
        seeder(db, user)

        result = get_onboarding_status(db, user)

        assert {item.key for item in result.items if item.done} == expected_done
        assert result.completed_count == len(expected_done)

    def test_a_chat_session_alone_no_longer_ticks_first_post(self, db, user):
        """The old `first_post` was "opened the Studio". The merged step is a post
        that actually shipped, so the counter alone must not tick it."""
        user.onboarding_checklist = {"sessions_created": 3}

        result = get_onboarding_status(db, user)

        assert _by_key(result)["first_post"].done is False

    # ─── isolation, counts, completion ──────────────────────────────────────

    def test_draft_alone_ticks_nothing(self, db, user):
        make_post(db, user, status="draft")

        result = get_onboarding_status(db, user)

        assert result.completed_count == 0

    def test_checklist_stays_pending_when_the_rows_belong_to_another_user(
        self, db, user, second_user
    ):
        _seed_every_item(db, second_user)

        mine = get_onboarding_status(db, user)
        theirs = get_onboarding_status(db, second_user)

        # The seed is real — the owner sees a finished checklist ...
        assert theirs.completed_count == theirs.total
        # ... and none of it leaks to the peer tenant.
        assert [item.key for item in mine.items if item.done] == []
        assert mine.completed is False
        assert _persisted_completed_at(db, user) is None

    def test_skipped_items_are_counted_without_completing_onboarding(self, db, user):
        skipped = [key for key in ALL_KEYS if key != "connect_account"]
        user.onboarding_checklist = {key: "skipped" for key in skipped}

        result = get_onboarding_status(db, user)

        assert result.skipped_count == len(skipped)
        assert {item.key for item in result.items if item.skipped} == set(skipped)
        assert result.completed_count == 0
        assert result.completed is False


    def test_completion_is_persisted_when_every_item_resolves(self, db, user):
        _seed_every_item(db, user)

        result = get_onboarding_status(db, user)

        assert result.completed is True
        assert result.completed_count == result.total
        assert _persisted_completed_at(db, user) is not None


# ─── "Skip all" is not a one-way door ────────────────────────────────────────


class TestSkipAllLeavesAWayBackIn:

    def test_skip_all_records_the_flag_without_losing_the_checklist(self, db, user):
        user.onboarding_checklist = {"connect_account": "skipped"}

        skip_all_onboarding(db, user)

        assert user.onboarding_checklist == {
            "connect_account": "skipped",
            "skipped_all": True,
        }

    def test_show_reopens_the_journey_as_if_never_hidden(self, db, user):
        make_x_connection(db, user)
        skip_all_onboarding(db, user)

        show_onboarding(db, user)
        result = get_onboarding_status(db, user)

        assert result.completed is False
        assert _persisted_completed_at(db, user) is None
        assert result.next_key is not None
        assert result.completed_count == 1

    def test_show_on_an_all_resolved_checklist_is_re_stamped_on_the_next_read(self, db, user):
        _seed_every_item(db, user)
        skip_all_onboarding(db, user)

        show_onboarding(db, user)
        result = get_onboarding_status(db, user)

        assert result.completed is True
        assert _persisted_completed_at(db, user) is not None

    def test_a_genuinely_finished_checklist_still_short_circuits(self, db, user):
        _seed_every_item(db, user)
        get_onboarding_status(db, user)  # stamps completed_at, no skipped_all

        result = get_onboarding_status(db, user)

        assert result.completed is True
        assert all(item.done for item in result.items)


@pytest.mark.parametrize("state", ["active", "revoked", "old_version", "other_user", "flag_only"])
def test_ai_requires_own_live_authorization(db, user, second_user, state):
    user.onboarding_checklist = {"connect_ai": "done"}
    if state != "flag_only":
        db.add(McpOAuthGrant(
            user_id=second_user.id if state == "other_user" else user.id,
            client_id=str(uuid4()), scopes=["postory"],
            token_version=(user.token_version or 0) + (1 if state == "old_version" else 0),
            revoked_at=NOW if state == "revoked" else None,
        ))
        db.flush()
    status = get_onboarding_status(db, user)
    assert _by_key(status)["connect_ai"].done is (state == "active")
    assert status.ai_connected_via == ("app" if state == "active" else None)


@pytest.mark.parametrize(
    "calls, revoked, done",
    [
        ((), False, False),  # a key nobody used yet is not a connected agent
        (("error", "denied"), False, False),  # failed calls prove nothing
        (("error", "ok"), False, True),  # its first successful call does
        (("ok",), True, False),  # a revoked key stops counting, like a revoked AI app
    ],
)
def test_ai_counts_a_key_only_after_its_first_successful_call(db, user, calls, revoked, done):
    from app.models.mcp_oauth import McpAuditEvent
    from app.services import api_keys

    row, _ = api_keys.create_key(db, user, name="n8n", scopes=[])
    grant = db.get(McpOAuthGrant, db.get(api_keys.ApiKey, row["id"]).grant_id)
    for status in calls:
        db.add(McpAuditEvent(
            user_id=user.id, grant_id=grant.id, client_id=grant.client_id, tool="list_posts",
            tool_class="READ", transport="rest", status=status,
        ))
        grant.last_used_at = NOW
    if revoked:
        api_keys.revoke_key(db, user, row["id"])
    db.flush()
    status = get_onboarding_status(db, user)
    assert _by_key(status)["connect_ai"].done is done
    # The welcome's last screen speaks to a key, not to an AI app.
    assert status.ai_connected_via == ("key" if done else None)
    # Made with no optional rows ticked: drafts only, no publish.
    assert status.ai_key_can_publish is (False if done else None)


def test_ai_key_with_publish_scope_says_it_can_publish(db, user):
    from app.mcp.scopes import SCOPE_PUBLISH
    from app.models.mcp_oauth import McpAuditEvent
    from app.services import api_keys

    row, _ = api_keys.create_key(db, user, name="n8n", scopes=[SCOPE_PUBLISH])
    grant = db.get(McpOAuthGrant, db.get(api_keys.ApiKey, row["id"]).grant_id)
    assert SCOPE_PUBLISH in grant.scopes
    db.add(McpAuditEvent(
        user_id=user.id, grant_id=grant.id, client_id=grant.client_id, tool="list_posts",
        tool_class="READ", transport="rest", status="ok",
    ))
    db.flush()
    status = get_onboarding_status(db, user)
    assert (status.ai_connected_via, status.ai_key_can_publish) == ("key", True)


def test_ai_does_not_count_another_users_key_call(db, user, second_user):
    from app.models.mcp_oauth import McpAuditEvent
    from app.services import api_keys

    row, _ = api_keys.create_key(db, second_user, name="n8n", scopes=[])
    grant = db.get(McpOAuthGrant, db.get(api_keys.ApiKey, row["id"]).grant_id)
    db.add(McpAuditEvent(
        user_id=user.id, grant_id=grant.id, tool="list_posts", tool_class="READ", status="ok",
    ))
    db.flush()
    assert _by_key(get_onboarding_status(db, user))["connect_ai"].done is False


def test_skipped_ai_becoming_connected_counts_once(db, user):
    user.onboarding_checklist = {"connect_ai": "skipped"}
    db.add(McpOAuthGrant(user_id=user.id, client_id=str(uuid4()), scopes=["postory"], token_version=user.token_version or 0))
    db.flush()
    result = get_onboarding_status(db, user)
    assert result.completed_count == 1
    assert result.skipped_count == 0
    assert result.completed is False


def test_ai_can_be_skipped_without_importing(db, user):
    _seed_every_item(db, user, skip="connect_ai")
    user.onboarding_checklist = {"connect_ai": "skipped"}
    result = get_onboarding_status(db, user)
    assert result.completed is True
    assert result.skipped_count == 1
