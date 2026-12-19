"""Authenticated HTTP selection: one saved item, or honest compact candidates."""
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest

from app.mcp.common import encode_cursor, decode_cursor
from app.mcp.content_selection import bind, next_cursor, period_inputs
from app.mcp.server import build_mcp_http_app
from app.models.x_received_reply import XReceivedReply
from app.mcp.scopes import SCOPE_DATA, SCOPE_READ
from tests.factories import make_user, make_x_connection
from tests.factories.x_archive import make_x_imported_post
from tests.unit.mcp.test_mcp_auth import _make_grant, _mcp_token

pytestmark = pytest.mark.db
NOW = datetime.now(timezone.utc)


@pytest.fixture()
def wire(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_username="selection_owner")
    scopes = [SCOPE_READ, SCOPE_DATA]
    grant = _make_grant(db, user, scopes=scopes)
    token = _mcp_token(user, grant, extra={"scp": " ".join(scopes)})

    async def call(name="list_posts", *, error=False, **args):
        app = build_mcp_http_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
                response = await client.post("/", headers={
                    "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": name,
                }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": name, "arguments": {"connection_id": str(conn.id), "refresh": False, **args},
                    "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                              "io.modelcontextprotocol/clientCapabilities": {}},
                }})
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        call.last = {"tool": name, "args": {"connection_id": str(conn.id), "refresh": False, **args}, "result": result}
        if not error:
            assert not result.get("isError"), result
        return json.loads(result["content"][0]["text"])
    return user, conn, call


def post(db, user, conn, pid, text="Topic", at=NOW):
    return make_x_imported_post(db, user, conn, platform_post_id=pid, text=text,
                                posted_at=at,
                                permalink=f"https://x.com/selection_owner/status/{pid}")


def received(db, user, conn, pid, text="Question", author="builder_example", **kwargs):
    row = XReceivedReply(user_id=user.id, social_connection_id=conn.id,
                         platform_post_id=pid, parent_post_id="100", conversation_id="100",
                         posted_at=NOW, author_username=author, text=text,
                         permalink=f"https://x.com/i/web/status/{pid}", **kwargs)
    db.add(row)
    db.flush()
    return row


async def test_latest_and_exact_ids_do_not_return_unrelated_posts(db, wire):
    user, conn, call = wire
    post(db, user, conn, "101", "Earlier", NOW-timedelta(days=1))
    post(db, user, conn, "102", "Newest tie")
    post(db, user, conn, "103", "Deterministic latest")
    body = await call(selection="latest")
    assert [i["id"] for i in body["items"]] == ["103"]
    assert body["selection"]["status"] == "matched"
    assert not body["has_more"] and "next_cursor" not in body
    exact = await call(selection="unique", post_id="https://x.com/owner/status/101")
    assert [i["id"] for i in exact["items"]] == ["101"]
    assert (await call(selection="unique", post_id="999"))["selection"]["status"] == "not_found"
    assert (await call(selection="latest", sort="views", error=True))["code"] == "invalid_argument"
    assert (await call(selection="latest", cursor=encode_cursor({"p": NOW.isoformat(),"i":"103"}), error=True))["code"] == "invalid_argument"


async def test_unique_lookahead_and_every_cursor_page_stays_ambiguous(db, wire):
    user, conn, call = wire
    rows = [post(db, user, conn, str(i), "Long topic " + "x"*25000) for i in range(101,104)]
    body = await call(selection="unique", q="Long topic", limit=1)
    assert body["selection"]["status"] == "ambiguous" and body["has_more"]
    assert len(body["items"]) == 1 and body["items"][0]["text_truncated"]
    assert len(json.dumps(body)) < 4000
    assert "media_urls" not in body["items"][0]
    cursor = body["next_cursor"]
    for row in rows:
        if row.platform_post_id != "101":
            db.delete(row)
    db.flush()
    last = await call(selection="unique", q="Long topic", limit=1, cursor=cursor)
    assert len(last["items"]) == 1 and last["selection"]["status"] == "ambiguous"
    db.delete(rows[0]); db.flush()
    empty = await call(selection="unique", q="Long topic", limit=1, cursor=cursor)
    assert empty["items"] == [] and empty["selection"]["status"] == "ambiguous"
    fresh = await call(selection="unique", q="Long topic")
    assert fresh["selection"]["status"] == "not_found"


async def test_new_half_open_period_and_legacy_inclusive_until(db, wire):
    user, conn, call = wire
    bound = datetime(2026,11,8,tzinfo=timezone.utc)
    post(db,user,conn,"100",at=bound)
    assert (await call(selection="unique",since="2026-11-07",until="2026-11-08"))["items"] == []
    assert len((await call(until="2026-11-08"))["items"]) == 1
    body = await call(selection="unique",since=bound.isoformat(),until=(bound+timedelta(days=1)).isoformat(),include_total=True)
    assert body["total"] == 1 and body["selection"]["status"] == "matched"


@pytest.mark.parametrize("needle,stored",[("Q&A","Q&amp;A"),("<tip>","&lt;tip&gt;"),("a > b","a &gt; b"),("%_", "Literal %_ value"),("ПРИВІТ", "Привіт усім")])
async def test_shared_text_predicate_matches_visible_html_and_cyrillic(db, wire, needle, stored):
    user, conn, call = wire
    post(db,user,conn,"100",stored)
    received(db,user,conn,"200",stored)
    assert (await call(selection="unique",q=needle))["selection"]["status"] == "matched"
    body=await call("list_received_replies",selection="unique",q=needle)
    assert body["total"] == 1 and body["selection"]["status"] == "matched"


async def test_received_author_text_id_and_effective_filters_share_counts(db, wire):
    user,conn,call=wire
    received(db,user,conn,"201","Question 1",author="Builder.Example")
    answered=received(db,user,conn,"202","Question 2",author="builder.example",answered_reply_id="999")
    received(db,user,conn,"203","Question 3",author="builder",section="LowQuality")
    received(db,user,conn,"204","Question unavailable",unavailable_at=NOW)
    other=make_x_connection(db,user)
    received(db,user,other,"201","Another account")
    body=await call("list_received_replies",selection="unique",author=" @BUILDER.EXAMPLE ",q="Question")
    assert body["total"] == 1 and body["items"][0]["id"] == "201"
    assert body["selection"]["filters"]["author"] == "builder.example"
    assert body["selection"]["filters"]["include_unavailable"] is False
    allrows=await call("list_received_replies",selection="unique",author="builder.example",unanswered_only=False)
    assert allrows["total"] == 2 and allrows["unanswered_total"] == 1
    assert allrows["selection"]["status"] == "ambiguous"
    exact=await call("list_received_replies",selection="unique",reply_id=answered.platform_post_id,unanswered_only=False)
    assert exact["items"][0]["id"] == "202" and exact["items"][0]["answered"]
    assert (await call("list_received_replies",selection="unique",author="Builder"))["items"] == []


async def test_bound_cursors_reject_filter_account_and_prep_reuse(db, wire):
    user,conn,call=wire
    for i in range(101,104):
        post(db,user,conn,str(i))
        received(db,user,conn,str(i+100))
    first=await call(selection="unique",limit=1,days=7)
    window=decode_cursor(first["next_cursor"])["w"]
    second=await call(selection="unique",limit=1,days=7,cursor=first["next_cursor"])
    assert decode_cursor(second["next_cursor"])["w"] == window
    assert (await call(selection="unique",limit=1,days=8,cursor=first["next_cursor"],error=True))["code"] == "bad_cursor"
    other=make_x_connection(db,user)
    assert (await call(selection="unique",days=7,connection_id=str(other.id),cursor=first["next_cursor"],error=True))["code"] == "bad_cursor"
    inbox=await call("list_received_replies",selection="unique",limit=1)
    assert (await call("get_replies_to_answer",cursor=inbox["next_cursor"],examples_per_reply=0,error=True))["code"] == "bad_cursor"
    legacy=encode_cursor({"p":NOW.isoformat(),"i":"103"})
    assert len((await call(cursor=legacy))["items"])==2
    assert (await call(selection="unique",cursor=legacy,error=True))["code"]=="bad_cursor"
    oldreceived=encode_cursor({"p":NOW.isoformat(),"i":"203","f":"100"})
    assert len((await call("list_received_replies",cursor=oldreceived))["items"])==2
    assert (await call("list_received_replies",q="Question",cursor=oldreceived,error=True))["code"]=="bad_cursor"


def test_long_bluesky_id_and_frozen_window_cursor_roundtrip():
    pid="at://did:web:"+"x"*60+"/app.bsky.feed.post/"+"z"*32
    since,until=NOW-timedelta(days=7),NOW
    params={"selection":"unique","since":since,"until":until,"q":"ж"*200,
            "author":"x"*256,"_period_inputs":period_inputs(7,None,until.isoformat())}
    bound,_=bind(params,None,"a"*36,"received_replies")
    cursor=next_cursor(bound,{"p":NOW.isoformat(),"i":pid})
    assert len(cursor)<=1024
    replay,payload=bind(params,cursor,"a"*36,"received_replies")
    assert payload["i"]==pid and replay["since"]==since and replay["until"]==until


async def test_export_actual_http_results_for_browser_harness(db, wire, tmp_path):
    """Captured pages are real authenticated tool outputs, not hand-shaped cards."""
    user, conn, call = wire
    initial = {}
    for name in ("list_posts", "list_received_replies"):
        body = await call(name, selection="latest")
        assert body["selection"]["status"] == "not_found"
        assert body["freshness"]["stale"] is True
        initial[name] = call.last
    post(db,user,conn,"501","Solo announcement: a focused read should show only this post.")
    received(db,user,conn,"601","Solo question: what did you ship?",author="person_one")
    for i in range(502,507):
        post(db,user,conn,str(i),f"Buildlog {i}: selection candidates stay compact and can be chosen by ID.")
        received(db,user,conn,str(i+100),f"Question {i}: does this keep my chosen filters?")
    exports = {}
    for card, tool, exact, query in [("posts","list_posts","post_id","Buildlog"),
                                     ("received_replies","list_received_replies","reply_id","Question")]:
        states, pages = {"initial-empty": initial[tool]}, {}
        for label, args in [
            ("latest", {"selection":"latest"}),
            ("unique", {"selection":"unique", exact:"501" if card=="posts" else "601"}),
            ("empty", {"selection":"unique","q":"NoSavedMatch"}),
            ("ambiguous", {"selection":"unique","q":query,"limit":2}),
            ("list", {"limit":2}),
        ]:
            body = await call(tool, **args)
            expected = {"latest":"matched", "unique":"matched", "empty":"not_found", "ambiguous":"ambiguous"}
            if label in expected:
                assert body["selection"]["status"] == expected[label]
            else:
                assert "selection" not in body and len(body["items"]) == 2
            states[label] = call.last
            if label == "ambiguous":
                while body.get("next_cursor"):
                    token = body["next_cursor"]
                    body = await call(tool, **args, cursor=token)
                    assert body["selection"]["status"] == "ambiguous"
                    pages[token] = call.last
        exports[card] = {"states": states, "pages": pages}
    path=tmp_path / "actual-http-results.json"
    path.write_text(json.dumps(exports))
    print(f"\nHARNESS_EXPORT={path}")


async def test_explicit_blank_filters_are_not_silently_discarded(db, wire):
    user, conn, call = wire
    post(db,user,conn,"100")
    received(db,user,conn,"200")
    for mode in ("latest", "unique"):
        assert (await call(selection=mode,q="  ",error=True))["code"] == "invalid_argument"
    assert len((await call(selection="list",q=" "))["items"]) == 1
    for args in ({"q":" "}, {"author":"@"}, {"author":" "}, {"author":""}):
        assert (await call("list_received_replies",error=True,**args))["code"] == "invalid_argument"


def test_empty_hint_names_only_active_structured_filters():
    from app.mcp.content_selection import apply
    body=apply({"items":[],"has_more":False}, {"selection":"unique","q":"topic","since":None,"until":None}, None)
    hint=body["selection"]["hint"]
    assert "text query" in hint and "author" not in hint and "quality" not in hint
    body=apply({"items":[],"has_more":False}, {"selection":"unique","since":None,"until":None,
               "unanswered_only":False,"include_low_quality":True,"author":"person"}, None)
    hint=body["selection"]["hint"]
    assert "author" in hint and "unanswered" not in hint and "quality" not in hint


def test_widget_payload_keeps_a_full_stable_at_uri():
    from app.mcp.widgets.payloads import posts_payload
    from app.mcp.widgets.payloads_replies import received_payload
    prefix, collection, record = "at://did:web:", "/app.bsky.feed.post/", "z"*13
    pid = prefix + "x"*(100-len(prefix+collection+record)) + collection + record
    assert len(pid) == 100  # Both archive tables persist IDs as VARCHAR(100).
    body={"items":[{"id":pid,"text":"Candidate"}],"has_more":False,
          "selection":{"mode":"unique","status":"ambiguous","filters":{}}}
    assert posts_payload("list_posts",body,{})["items"][0]["id"] == pid
    assert received_payload("list_received_replies",body,{})["items"][0]["id"] == pid
