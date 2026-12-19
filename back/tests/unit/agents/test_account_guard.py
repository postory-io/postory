"""The "no account" guard, at both layers that enforce it.

When the user asks for their own past posts but no `social_connection_id` is active
in the chat session, the product must refuse rather than fabricate, and it must say
the right thing:
  - user HAS connected accounts -> tell them to SELECT one (account picker)
  - user has NO connected accounts -> tell them to CONNECT an account first

`TestToolBoundary` pins the tool itself (`get_my_posts_impl`). `TestPipelineBoundary`
pins the create pipeline, which reproduces the reported bug: "Take my last 20 posts
and create 3 new posts…" with no account selected silently generated generic posts.
Both layers read the same `SessionLocal`, so they share one fake session.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import dispatch as dispatch_mod
from app.agents.graph.pipeline.schemas import HistoryRequest, PostPlan
from app.agents.tools import historical_posts_tools as htools


class _FakeQuery:
    def __init__(self, first_result):
        self._first_result = first_result

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._first_result


class _FakeSession:
    """Stand-in for a SessionLocal() used only by the no-account guard."""

    def __init__(self, *, account_exists: bool):
        self._account_exists = account_exists
        self.closed = False

    def query(self, *args, **kwargs):
        return _FakeQuery(("some-account-row",) if self._account_exists else None)

    def close(self):
        self.closed = True


def _patch_db(monkeypatch, *, account_exists: bool) -> _FakeSession:
    session = _FakeSession(account_exists=account_exists)
    monkeypatch.setattr(htools, "SessionLocal", lambda: session)
    return session


class _FakeContext:
    def __init__(self, state):
        self.state = state
        self.session = SimpleNamespace(events=[])  # an ADK Context always has one


async def _collect(agen):
    return [ev async for ev in agen]


def _error_outputs(events):
    out = []
    for e in events:
        data = getattr(e, "output", None)
        if isinstance(data, dict) and data.get("error"):
            out.append(data)
    return out


class TestToolBoundary:
    """`get_my_posts_impl` — the tool the chat agent calls directly."""

    @pytest.mark.asyncio
    async def test_get_my_posts_asks_to_select_when_no_account_is_active(self, monkeypatch):
        session = _patch_db(monkeypatch, account_exists=True)
        state = {"_user_id": str(uuid.uuid4())}  # no social_connection_id

        result = await htools.get_my_posts_impl(state, mode="recent")

        assert result["success"] is False
        err = result["error"].lower()
        # Must steer the user to SELECT an existing account (via the picker),
        # not tell them to connect a brand new one.
        assert "select" in err
        # The control the chat really shows ("the accounts button under
        # the message box" was not there).
        assert '"write for"' in err
        assert "connect an account" not in err
        assert session.closed is True
        # Machine-readable discriminator + a user-facing message the posts pipeline
        # can surface verbatim (no "tell the user" instruction phrasing).
        assert result["needs_account"] == "select"
        user_msg = result["user_message"].lower()
        assert "select" in user_msg
        assert "tell the user" not in user_msg

    @pytest.mark.asyncio
    async def test_get_my_posts_asks_to_connect_when_user_has_no_accounts(self, monkeypatch):
        session = _patch_db(monkeypatch, account_exists=False)
        state = {"_user_id": str(uuid.uuid4())}  # no social_connection_id

        result = await htools.get_my_posts_impl(state, mode="recent")

        assert result["success"] is False
        err = result["error"].lower()
        # Must tell the user to CONNECT an account first — there is nothing to pick.
        assert "no connected social accounts" in err
        assert "connect an account" in err
        assert "channels" in err  # the page it connects on, named as the nav names it
        assert "write for" not in err
        assert session.closed is True
        assert result["needs_account"] == "connect"
        user_msg = result["user_message"].lower()
        assert "connect" in user_msg and "channels" in user_msg
        assert "tell them" not in user_msg

    @pytest.mark.asyncio
    async def test_get_my_posts_reports_missing_user_id_before_account_checks(self, monkeypatch):
        # Guard order is preserved: no user id is reported before account checks.
        _patch_db(monkeypatch, account_exists=True)
        state = {}  # no _user_id, no social_connection_id

        result = await htools.get_my_posts_impl(state, mode="recent")

        assert result["success"] is False
        assert "user" in result["error"].lower()


class TestPipelineBoundary:
    """`create_dispatch_node` — the layer that must refuse instead of fabricating."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "account_exists,needle",
        [(True, "select"), (False, "connect")],
    )
    async def test_create_pipeline_refuses_when_history_requested_without_account(
        self, monkeypatch, account_exists, needle
    ):
        _patch_db(monkeypatch, account_exists=account_exists)
        # Keep the test off the model registry and guarantee the writer never runs.
        monkeypatch.setattr(dispatch_mod, "_resolve_writer_slug", lambda state: "x")

        def _boom(*args, **kwargs):
            raise AssertionError("writer fan-out must not run when the account guard fires")

        monkeypatch.setattr(dispatch_mod, "run_one_post", _boom)

        state = {
            "mode": {"name": "Auto", "slug": "auto"},
            "posts": [],
            "_user_id": str(uuid.uuid4()),  # no social_connection_id
        }
        plan = PostPlan(
            brief="take my last 20 posts and write 3 similar ones",
            history_request=HistoryRequest(mode="recent", limit=20),
        )

        events = await _collect(dispatch_mod.create_dispatch_node(_FakeContext(state), plan))

        errors = _error_outputs(events)
        assert errors, "pipeline should emit a user-facing error event"
        final = errors[-1]
        assert final.get("created") == 0
        assert needle in final["error"].lower()
