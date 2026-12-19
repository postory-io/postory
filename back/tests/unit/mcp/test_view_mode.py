"""View mode over MCP and the public API (``mcp/gates.admit``)."""

from __future__ import annotations

import pytest

from app.api.v1_invoke import API_OPERATIONS
from app.config import settings
from app.mcp import gates, links
from app.mcp.auth import McpCaller
from app.mcp.errors import McpFailure, error_body
from app.mcp.guard import invoke
from app.mcp.registry import SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_READ, TOOL_MANIFEST, ToolClass, mcp_tool
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import connect_client

pytestmark = pytest.mark.db

NEW = dict(plan="free", plan_source="system", payg_access=False)
SCOPES = (SCOPE_READ, SCOPE_DRAFTS)


@pytest.fixture(autouse=True)
def _enforced(monkeypatch):
    monkeypatch.setattr(settings, "plan_enforcement_enabled", True)
    monkeypatch.setattr(settings, "mcp_writes_enabled", True)


@pytest.fixture()
def tool():
    """Register a probe tool of one class; its body asks for a writer, as real ones do."""
    names = []

    def _make(name: str, tool_class: ToolClass, scope: str = SCOPE_DRAFTS):
        saved = TOOL_MANIFEST.pop(name, None)
        names.append((name, saved))

        @mcp_tool(scope=scope, tool_class=tool_class, name=name)
        async def _probe() -> dict:
            return {"ok": True}

        return name

    yield _make
    for name, saved in reversed(names):
        TOOL_MANIFEST.pop(name, None)
        if saved is not None:
            TOOL_MANIFEST[name] = saved


def _caller(db, user) -> McpCaller:
    _, grant_id, scopes = connect_client(db, user, scopes=SCOPES)
    db.commit()
    return McpCaller(user_id=user.id, is_admin=False, scopes=frozenset(scopes), grant_id=grant_id, client_id="probe")


async def _code(name, db, user) -> str:
    try:
        await invoke(name, _caller(db, user))
    except McpFailure as exc:
        return error_body(exc)["code"]
    return "ok"


@pytest.mark.anyio
async def test_a_plan_is_refused_nothing(db, fake_redis, tool):  # noqa: F811
    user = make_user(db, **dict(NEW, plan="starter"))
    db.commit()
    assert await _code(tool("view_mode_new_tool", ToolClass.WRITE), db, user) == "ok"


@pytest.mark.anyio
async def test_a_draft_saves_before_the_first_channel_on_a_trial_too(db, fake_redis):  # noqa: F811
    """Someone who starts the trial from Claude's Connect and skips the channels has none yet: their first
    draft was refused ``no_account``, while an account with no plan saved it. Scheduling still needs one."""
    import app.main  # noqa: F401 — registers every tool
    from app.models.post import Post

    user = make_user(db, plan="trial", plan_source="trial", payg_access=False)
    db.commit()
    caller = _caller(db, user)
    saved = (await invoke("create_draft", caller, parts=[{"text": "First words"}], labels=["New"]))["draft"]
    assert saved["connection_id"] is None
    assert "/accounts" in saved["channel_note"]
    many = await invoke("create_draft", caller, posts=[{"parts": [{"text": "One"}]}, {"parts": [{"text": "Two"}]}])
    assert many["saved"] == 2

    scheduler = McpCaller(
        user_id=user.id, is_admin=False, scopes=caller.scopes | {SCOPE_PUBLISH}, grant_id=caller.grant_id,
        client_id="probe",
    )
    with pytest.raises(McpFailure) as refused:
        await invoke("create_draft", scheduler, parts=[{"text": "Later"}], scheduled_at="next_slot")
    assert error_body(refused.value)["code"] == "no_account"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 3


