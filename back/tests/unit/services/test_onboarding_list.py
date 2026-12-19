"""The one onboarding list (`app.services.onboarding`).

/welcome asks the user nothing about themselves, so every account gets the
same three counted steps as Home's "Get Postory ready": connect an account,
a first post, an AI app. Pinned here:

* the keys, their order and stages;
* a goal stored by the old question changes nothing (it is inert JSON);
* ``first_value_reached`` fires once, when the first of first_post / connect_ai
  is done, with its ``key`` and no track;
* no navigate step points into an in-app page that moved.
"""

from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

import pytest

from app.models.mcp_oauth import McpOAuthGrant
from app.services.onboarding import (
    ALL_ITEM_KEYS,
    CONNECT_AI_TARGET,
    ONBOARDING_ITEMS,
    get_onboarding_status,
)
from tests.factories import make_post, make_x_connection

pytestmark = pytest.mark.db


def _first_value_calls(capture):
    return [c for c in capture.call_args_list if c.kwargs.get("event") == "first_value_reached"]


class TestTheList:
    def test_three_steps_in_homes_order_with_their_stages(self):
        assert [(i["key"], i["stage"]) for i in ONBOARDING_ITEMS] == [
            ("connect_account", "setup"),
            ("first_post", "value"),
            ("connect_ai", "value"),
        ]
        assert ALL_ITEM_KEYS == {"connect_account", "first_post", "connect_ai"}

    def test_connect_ai_opens_the_connect_tab(self):
        item = next(i for i in ONBOARDING_ITEMS if i["key"] == "connect_ai")
        assert CONNECT_AI_TARGET == "/ai-apps?tab=connect"
        assert item["action_target"] == CONNECT_AI_TARGET
        assert item["action_type"] == "navigate"

    def test_a_stored_goal_from_the_old_question_changes_nothing(self, db, user):
        user.onboarding_checklist = {"intent": "schedule", "intents": ["schedule", "ai"], "lifecycle_goal": "manage"}
        db.commit()

        status = get_onboarding_status(db, user)

        assert [i.key for i in status.items] == [i["key"] for i in ONBOARDING_ITEMS]
        assert status.next_key == "connect_account"
        assert not hasattr(status, "intent") and not hasattr(status, "suggested_intent")
        # Read-only for the lifecycle scheduler: left as it was.
        assert user.onboarding_checklist["lifecycle_goal"] == "manage"

    def test_any_network_completes_connect_account(self, db, user):
        make_x_connection(db, user)
        items = {i.key: i for i in get_onboarding_status(db, user).items}
        assert items["connect_account"].done is True
        assert items["first_post"].done is False


class TestFirstValueReached:
    def test_fires_once_on_the_first_post_with_its_key_and_no_track(self, db, user):
        make_x_connection(db, user)
        make_post(db, user, status="archived")

        with patch("app.services.analytics.capture") as capture:
            get_onboarding_status(db, user)
            get_onboarding_status(db, user)

        calls = _first_value_calls(capture)
        assert len(calls) == 1
        assert calls[0].kwargs["properties"] == {"key": "first_post"}
        assert user.onboarding_checklist["first_value_key"] == "first_post"
        assert user.onboarding_checklist["first_value_at"]

    def test_a_linked_ai_app_is_a_first_value_too(self, db, user):
        db.add(McpOAuthGrant(user_id=user.id, client_id=str(uuid4()), scopes=["postory"], token_version=user.token_version or 0))
        db.commit()

        with patch("app.services.analytics.capture") as capture:
            status = get_onboarding_status(db, user)

        assert status.ai_connected_via == "app"
        assert [c.kwargs["properties"] for c in _first_value_calls(capture)] == [{"key": "connect_ai"}]

    def test_a_connected_account_alone_is_no_first_value(self, db, user):
        make_x_connection(db, user)
        with patch("app.services.analytics.capture") as capture:
            get_onboarding_status(db, user)

        assert not _first_value_calls(capture)


# ── Guard: no step points into an in-app page that moved ─────────────────────

#: front/redirects.ts REMOVED_APP_PATHS — the in-app pages that left with
#: account health; each now only redirects to the moved modal.
REMOVED_APP_PATHS = (
    "/shadowban-recovery",
    "/ban-assistant",
    "/account-assistant",
    "/following",
    "/followers",
    "/following-cleanup",
    "/following-cleaner",
    "/social-shield",
    "/app/shadowban-check",
    "/app/threads-shadowban-check",
)


def _removed_prefix(target: str):
    path = target.split("?", 1)[0].split("#", 1)[0]
    return next((p for p in REMOVED_APP_PATHS if path == p or path.startswith(p + "/")), None)


class TestNoStepIntoARemovedPage:
    def test_the_guard_catches_a_removed_path_and_its_sub_paths(self):
        assert _removed_prefix("/following?claim=1") == "/following"
        assert _removed_prefix("/account-assistant/cases/c1") == "/account-assistant"
        assert _removed_prefix("/followingx") is None

    def test_the_list_matches_the_front_redirects(self):
        import re
        from pathlib import Path

        redirects = Path(__file__).resolve().parents[4] / "front" / "redirects.ts"
        if not redirects.exists():  # the back container mounts back/ only
            pytest.skip("front/redirects.ts is not in this container")
        block = re.search(r"REMOVED_APP_PATHS = \[(.*?)\]", redirects.read_text(), re.S)
        assert tuple(re.findall(r'"([^"]+)"', block.group(1))) == REMOVED_APP_PATHS

    @pytest.mark.parametrize(
        "key,target",
        [(i["key"], i["action_target"]) for i in ONBOARDING_ITEMS if i["action_type"] == "navigate"],
    )
    def test_no_navigate_step_targets_a_removed_app_path(self, key, target):
        assert target.startswith("/"), key
        assert _removed_prefix(target) is None, f"{key} -> {target}"

    def test_a_retired_step_key_is_no_step_the_list_accepts(self):
        assert not {"paid_analysis", "assistant_question", "appeal_case", "first_draft", "account_created"} & ALL_ITEM_KEYS
