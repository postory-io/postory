"""A connected user for the broker's tests: an OAuth connection to a fake MCP server
(behind ``outbound``'s one transport seam, ``conftest.server``), its token endpoint,
a chat with the connection active in it, and a running turn of that chat."""

from __future__ import annotations

import dataclasses
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
from sqlalchemy import text

from app.models.tool_connector import ToolConnection
from app.services import turn_queue
from app.services.tool_connectors import broker, catalog, naming, snapshot
from tests.factories import make_user

MCP = "https://mcp.example.com/mcp"
TOKEN_URL = "https://as.example.com/token"
ACCESS, REFRESH = "ACCESS-TOKEN-abcdef123456", "REFRESH-TOKEN-zyxwvu987654"
SECRETS = (ACCESS, REFRESH)

READ = {"name": "read_doc", "description": "Read a doc.", "inputSchema": {"type": "object"},
        "annotations": {"readOnlyHint": True}}
WRITE = {"name": "add_doc", "description": "Add a doc.", "inputSchema": {"type": "object"}}
WIPE = {"name": "wipe_doc", "description": "Delete a doc.", "annotations": {"destructiveHint": True}}


class FakeMcp:
    """An MCP server whose tools, bearer and answers a test changes as it goes."""

    def __init__(self, server, tools=(READ, WRITE, WIPE), bearer: str | None = ACCESS, url: str = MCP) -> None:
        self.tools = [dict(t) for t in tools]
        self.bearer = bearer
        self.calls: list[dict] = []
        self.answer = lambda params: {"content": [{"type": "text", "text": f"page of {params['name']}"}]}
        self.fail: Exception | None = None
        #: After the call is counted (the server got it): a response to answer instead, or it raises.
        self.after_call = None
        self.resources: dict[str, dict] = {}
        self.reads: list[str] = []
        server.on("POST", url, self.handle)
        server.on("DELETE", url, httpx.Response(200))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.bearer is not None and request.headers.get("authorization") != f"Bearer {self.bearer}":
            return httpx.Response(401, headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
        msg = json.loads(request.content or b"{}")
        if "id" not in msg:
            return httpx.Response(202)
        if msg["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}}
        elif msg["method"] == "tools/list":
            result = {"tools": self.tools}
        elif msg["method"] == "tools/call":
            if self.fail is not None:
                raise self.fail
            self.calls.append(msg["params"])
            if self.after_call is not None:
                return self.after_call()
            result = self.answer(msg["params"])
        elif msg["method"] == "resources/read" and msg["params"]["uri"] in self.resources:
            self.reads.append(msg["params"]["uri"])
            result = {"contents": [self.resources[msg["params"]["uri"]]]}
        else:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601}})
        # ASCII JSON, as servers send it: a lone surrogate travels as its JSON escape.
        body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()
        return httpx.Response(200, content=body, headers={"Content-Type": "application/json", "Mcp-Session-Id": "s-1"})


class FakeTokens:
    """A token endpoint with Notion's rule: a refresh token works once, a reuse is invalid_grant."""

    def __init__(self, server, mcp: FakeMcp) -> None:
        self.mcp = mcp
        self.valid = REFRESH
        self.requests: list[dict] = []
        self.issued = 0
        self.delay_s = 0.0  # a slow endpoint widens the race the row lock closes
        server.on("POST", TOKEN_URL, self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.requests.append(form)
        if self.delay_s:
            time.sleep(self.delay_s)  # each refresh runs on its own thread's private loop
        if form.get("grant_type") != "refresh_token" or form.get("refresh_token") != self.valid:
            return httpx.Response(400, json={"error": "invalid_grant"})
        self.issued += 1
        access, refresh = f"ACCESS-{self.issued}-rotated-0099", f"REFRESH-{self.issued}-rotated-0099"
        self.valid, self.mcp.bearer = refresh, access
        return httpx.Response(200, json={"access_token": access, "refresh_token": refresh,
                                         "token_type": "Bearer", "expires_in": 3600})


class World:
    def __init__(self, db, server, redis) -> None:
        self.db, self.server, self.redis = db, server, redis
        # ADK makes its own tables (no migration); inside the test's transaction like the rest.
        db.execute(text(
            "CREATE TABLE IF NOT EXISTS sessions (app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, create_time TIMESTAMP NOT NULL, "
            "update_time TIMESTAMP NOT NULL, PRIMARY KEY (app_name, user_id, id))"))
        self.user = make_user(db)
        self.mcp = FakeMcp(server)
        self.tokens = FakeTokens(server, self.mcp)
        self.conn: ToolConnection | None = None

    def connect(self, *, policies: dict | None = None, expires_in: int = 3600, tools=None) -> ToolConnection:
        raw = tools if tools is not None else self.mcp.tools
        approved = snapshot.approved(snapshot.live(raw))
        if policies:
            approved = [{**t, "policy": policies.get(t["name"], t["policy"])} for t in approved]
        conn = ToolConnection(
            user_id=self.user.id, provider_slug="notion", name="Notion", chat_slug="notion", server_url=MCP,
            auth_kind="oauth",
            client_id="client-1", registration_method="dcr", access_token=ACCESS, refresh_token=REFRESH,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=expires_in), identity=uuid.uuid4().hex,
            oauth_meta={"issuer": "https://as.example.com", "token_endpoint": TOKEN_URL, "resource": MCP,
                        "token_endpoint_auth_method": "none"},
            tools_snapshot=approved,
        )
        self.db.add(conn)
        self.db.commit()
        self.conn = conn
        return conn

    def make_own(self, monkeypatch) -> None:
        """The connection is our own service's (``catalog.own_service``), its catalog address the fake server's."""
        ours = dataclasses.replace(catalog.entry(catalog.SOCIAL_READER), server_url=MCP)
        monkeypatch.setattr(catalog, "entry", lambda slug: ours if slug == ours.slug else None)
        self.conn.provider_slug = ours.slug
        self.db.commit()

    def chat(self, *, active: list[str] | None = None, user_id: uuid.UUID | None = None) -> str:
        sid = str(uuid.uuid4())
        state = {"_active_connectors": active if active is not None else [str(self.conn.id)]}
        self.db.execute(text(
            "INSERT INTO sessions (app_name, user_id, id, state, create_time, update_time) "
            "VALUES ('postory', :u, :i, CAST(:s AS JSONB), now(), now())"),
            {"u": str(user_id or self.user.id), "i": sid, "s": json.dumps(state)})
        self.db.commit()
        return sid

    def turn(self, session_id: str, *, state: str = turn_queue.RUNNING) -> str:
        task_id = str(uuid.uuid4())
        self.redis.hset(turn_queue.state_key(task_id), mapping={
            "state": state, "session_id": session_id, "user_id": str(self.user.id)})
        return task_id

    def name(self, tool: str) -> str:
        return naming.model_tool_name(self.conn.provider_slug, self.conn.id, tool)

    async def call(self, tool: str, args: dict | None = None, *, session_id: str, turn_id: str,
                   call_id: uuid.UUID | None = None, tainted: bool = False, raw_name: bool = False) -> dict:
        return await broker.call_tool(
            user_id=self.user.id, connection_id=self.conn.id, tool_name=tool if raw_name else self.name(tool),
            args=args or {}, session_id=session_id, turn_id=turn_id, call_id=call_id or uuid.uuid4(),
            turn_tainted=tainted,
        )
