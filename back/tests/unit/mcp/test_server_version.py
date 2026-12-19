"""The MCP handshake identifies the shipped image, not API/framework releases."""
from pathlib import Path

import httpx
import pytest
import yaml

from app.config import settings
from app.mcp.server import build_mcp_http_app
from app.mcp.version import MCP_VERSION, server_version
from tests.factories import make_user
from tests.support.repo import REPO_ROOT
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token


def test_two_built_revisions_get_distinct_semver_metadata(tmp_path, monkeypatch):
    revision_file = tmp_path / "revision"
    versions = []
    for revision in ("a1" * 20, "0" * 40):
        revision_file.write_text(revision + "\n")
        # Runtime overrides cannot change the baked identity.
        monkeypatch.setenv("POSTORY_BUILD_REV", "f" * 40)
        versions.append(server_version(revision_file))
    assert versions == [f"{MCP_VERSION}+g{'a1' * 20}", f"{MCP_VERSION}+g{'0' * 40}"]
    assert versions[0] != versions[1]


@pytest.mark.parametrize("revision", [None, "", "not-a-sha", "a" * 39, "../revision", "é"])
def test_absent_or_invalid_build_metadata_is_dev(tmp_path, revision):
    path = tmp_path / "revision"
    if revision is not None:
        path.write_text(revision)
    assert server_version(path) == f"{MCP_VERSION}+dev"


@pytest.mark.db
async def test_actual_initialize_advertises_mcp_identity_and_leaves_api_version(db):
    user = make_user(db)
    grant = _make_grant(db, user)
    token = _mcp_token(user, grant)
    api_version = settings.app_version
    app = build_mcp_http_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
            response = await client.post("/", headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            }, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "Postory metadata test", "version": "0.0.0"}},
            })
    assert response.status_code == 200, response.text
    info = response.json()["result"]["serverInfo"]
    assert info["name"] == "Postory"
    assert info["version"] == server_version()
    assert info["version"].startswith(f"{MCP_VERSION}+")
    assert settings.app_version == api_version


async def test_saved_metadata_probe_uses_actual_protocol_without_database_or_events(monkeypatch):
    from sqlalchemy.orm import Session

    from app.mcp import telemetry
    from scripts.mcp_version_probe import probe

    def forbidden(*args, **kwargs):
        raise AssertionError("A metadata probe must not query the DB or emit analytics")

    monkeypatch.setattr(Session, "execute", forbidden)
    monkeypatch.setattr(telemetry, "capture", forbidden)
    result = await probe()
    assert result["serverInfo"] == {"name": "Postory", "version": server_version()}
    assert set(result) == {"serverInfo", "build_revision"}
