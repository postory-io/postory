"""What locks a connection's row waits off the event loop. A token refresh holds that row for as
long as the provider takes (up to 20 s): a Disconnect or a Refresh tools meanwhile froze the worker."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.models.tool_connector import ToolConnection
from app.services.tool_connectors import service, tokens
from app.services.tool_connectors.mcp_client import ServerAuth
from tests.factories import make_user
from tests.unit.tool_connectors.conftest import jsonrpc_server

MCP = "https://mcp.example.com/mcp"
READ = {"name": "read_doc", "description": "Read a doc.", "inputSchema": {"type": "object"}}


@pytest.fixture()
def held_row(engine, server, monkeypatch):
    """(a session, the user, the connection, the release): the row is locked by another session."""
    async def _auth(_connection_id, **_kw):
        return ServerAuth()

    monkeypatch.setattr(tokens, "fresh_auth", _auth)
    jsonrpc_server(server, MCP, [READ])
    factory = sessionmaker(bind=engine, autoflush=False)
    setup, holder, connection = factory(), factory(), engine.connect()
    user = make_user(setup)
    row = ToolConnection(user_id=user.id, provider_slug="custom", name="Docs", chat_slug="docs", server_url=MCP,
                         auth_kind="none")
    setup.add(row)
    setup.commit()
    user_id, row_id = user.id, row.id
    setup.close()
    holder.query(ToolConnection).filter_by(id=row_id).with_for_update().one()
    # A wait on the loop could never end here (the release needs the loop): it fails instead.
    connection.execute(text("SET lock_timeout = '3s'"))
    connection.commit()
    db = Session(bind=connection, autoflush=False)
    try:
        yield db, user_id, row_id, holder.rollback
    finally:
        holder.close()
        db.close()
        connection.invalidate()  # its lock_timeout goes with it
        connection.close()
        cleanup = factory()
        cleanup.execute(text("DELETE FROM users WHERE id = :i"), {"i": user_id})
        cleanup.commit()
        cleanup.close()


@pytest.mark.db
@pytest.mark.parametrize("act", [service.disconnect, service.refresh_tools])
async def test_the_loop_runs_on_while_the_row_is_held(held_row, act):
    db, user_id, row_id, release = held_row
    task = asyncio.create_task(act(db, user_id, row_id))
    for _ in range(10):
        await asyncio.sleep(0.05)
    assert not task.done()  # it waits for the row, and this loop still ran
    release()
    await asyncio.wait_for(task, 5)
    left = db.query(ToolConnection).filter_by(id=row_id).one_or_none()
    if act is service.disconnect:
        assert task.result() is False and left is None
    else:
        assert left.status == "review" and left.pending_snapshot[0]["name"] == "read_doc"
