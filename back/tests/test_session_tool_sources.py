"""A chat tool chip's content: what a web search, a read link and a connector call
brought into the turn, read back from the session's persisted ADK events by its owner alone
(``GET /api/sessions/{id}/tool-sources/{call_id}``, ``services/sessions/tool_sources.py``)."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.services.adk_session import APP_NAME
from app.services.tool_connectors import broker_results
from app.utils.prompt_data import wrap_user_data
from tests.factories import auth_headers
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.test_adk_session_queries import adk_db  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

PAGE = "# A long read\n\n" + "Every line of the article. " * 1200  # ~32 KB: past the 20 KB a view carries
SECRET = "sk-live-do-not-show"


def _round(service, session, call_id: str, name: str, args: dict, response: dict) -> None:
    from google.adk.events import Event
    from google.genai import types

    async def _go():
        await service.append_event(session, Event(author="chat_agent", content=types.Content(role="model", parts=[
            types.Part(function_call=types.FunctionCall(id=call_id, name=name, args=args))])))
        await service.append_event(session, Event(author="chat_agent", content=types.Content(role="user", parts=[
            types.Part(function_response=types.FunctionResponse(id=call_id, name=name, response=response))])))

    asyncio.run(_go())


@pytest.fixture()
def chat(adk_db, user):
    state = {"_kb_sources": [{"source_id": "https://a.example/1", "url": "https://a.example/1", "title": "One"}],
             "_internal_note": SECRET}
    sid = adk_db.seed(user.id, session_id=str(uuid.uuid4()), state=state, messages=[("user", "read these")])
    session = asyncio.run(adk_db.service.get_session(app_name=APP_NAME, user_id=str(user.id), session_id=sid))
    notion = broker_results.wrap("Notion", "notion__notion-fetch", "Page text: plans for May")[0]
    for call_id, name, args, response in (
        ("c-search", "web_search", {"query": "coffee trends"},
         {"success": True, "content": "Cold brew grows [1].", "sources": ["https://a.example/1", "https://b.example"]}),
        ("c-link", "read_link", {"url": "https://news.example/a"},
         {"success": True, "url": "https://news.example/a", "source_type": "article", "condensed": False,
          "text": wrap_user_data(PAGE, tag="extracted_content")}),
        ("c-notion", "notion__notion-fetch", {"id": "p1", "api_key": SECRET}, {"status": "ok", "result": notion}),
        ("c-failed", "web_search", {"query": "x"}, {"success": False, "error": "credit_limit"}),
        ("c-posts", "get_my_posts", {}, {"success": True, "posts": [{"text": "mine"}]}),
    ):
        _round(adk_db.service, session, call_id, name, args, response)
    return sid


def test_the_owner_reads_what_each_call_brought_in_after_a_reload(client, user, as_user, chat, fake_redis):
    detail = client.get(f"/api/sessions/{chat}", headers=as_user).json()
    chips = {m["tool_name"] + ":" + str(m.get("source_call_id")) for m in detail["messages"] if m["type"] == "tool_call"}
    assert chips == {"web_search:c-search", "read_link:c-link", "notion__notion-fetch:c-notion",
                     "web_search:None", "get_my_posts:None"}  # a refusal or the user's own posts: nothing to open

    search = client.get(f"/api/sessions/{chat}/tool-sources/c-search", headers=as_user).json()
    assert search["kind"] == "web_search" and search["title"] == "coffee trends" and search["markdown"] is True
    assert search["text"] == "Cold brew grows [1]." and search["truncated"] is False
    assert search["sources"] == [{"url": "https://a.example/1", "title": "One"},
                                 {"url": "https://b.example", "title": None}]

    link = client.get(f"/api/sessions/{chat}/tool-sources/c-link", headers=as_user).json()
    assert link["kind"] == "link" and link["url"] == "https://news.example/a"
    assert link["text"].startswith("# A long read") and "extracted_content" not in link["text"]
    assert link["truncated"] is True and link["shown_bytes"] == len(link["text"].encode()) <= 20 * 1024

    notion = client.get(f"/api/sessions/{chat}/tool-sources/c-notion", headers=as_user).json()
    assert notion["kind"] == "connector" and notion["status"] == "ok" and notion["markdown"] is False
    assert notion["text"] == "Page text: plans for May"  # the data alone: no note, no wrapper tag
    assert json.loads(notion["args"]) == {"id": "p1", "api_key": "[redacted]"}

    for call_id in ("c-failed", "c-posts", "nope"):
        assert client.get(f"/api/sessions/{chat}/tool-sources/{call_id}", headers=as_user).status_code == 404
    shown = json.dumps([search, link, notion])
    assert SECRET not in shown and "_internal_note" not in shown and broker_results.NOTE not in shown


def test_another_user_or_an_admin_gets_404_never_the_content(client, db, chat, second_user, admin, fake_redis):
    for other in (second_user, admin):
        response = client.get(f"/api/sessions/{chat}/tool-sources/c-notion", headers=auth_headers(other))
        assert response.status_code == 404 and "plans for May" not in response.text


def test_a_custom_connector_chip_takes_its_connections_saved_name():
    from datetime import datetime, timezone

    from app.agents.shared.tool_connectors import CONNECTORS_KEY
    from app.schemas.session import ChatMessage, MessageType
    from app.services.sessions.tool_sources import attach_connector_names
    from app.services.tool_connectors import naming

    custom, other = str(uuid.uuid4()), str(uuid.uuid4())
    at = datetime.now(timezone.utc)
    chips = [ChatMessage(type=MessageType.tool_call, content=n, tool_name=n, timestamp=at) for n in (
        naming.model_tool_name("custom", custom, "ask_question"), naming.model_tool_name("notion", other, "fetch"),
        naming.model_tool_name("custom", other, "gone"), "web_search")]
    state = {CONNECTORS_KEY: [{"id": custom, "name": "DeepWiki"}, {"id": other, "name": "My Notion", "what": "Notes and docs."}]}
    named = attach_connector_names(chips, state)
    # The custom one takes our stored name; a catalog one keeps its slug's name; another custom id, none.
    assert [m.connector_name for m in named] == ["DeepWiki", None, None, None]
    assert chips[0].connector_name is None  # the cached messages are copied, never changed


def test_a_connectors_own_card_is_its_chats_owners_alone(client, db, user, as_user, second_user, adk_db, fake_redis):
    from app.agents.shared.tool_connectors import CALL_IDS_KEY
    from app.models.tool_connector import ToolConnectorCall
    from app.services.tool_connectors import widgets

    call = uuid.uuid4()
    sid = adk_db.seed(user.id, session_id=str(uuid.uuid4()), state={CALL_IDS_KEY: {"c-video": str(call)}},
                      messages=[("user", "its words")])
    session = asyncio.run(adk_db.service.get_session(app_name=APP_NAME, user_id=str(user.id), session_id=sid))
    _round(adk_db.service, session, "c-video", "socialscraper__get_transcript", {}, {"status": "ok", "result": "Hi", "card": "shown"})
    _round(adk_db.service, session, "c-plain", "socialscraper__search", {}, {"status": "ok", "result": "Hi"})
    db.add(ToolConnectorCall(user_id=user.id, call_id=call, session_id=sid, turn_id="t", tool="get_transcript", kind="read",
                             decision="auto", status="ok", result_json={"text": "Hi", "widget": {"k": {"a": 1}}, "widget_of": "socialscraper"}))
    db.commit()
    messages = client.get(f"/api/sessions/{sid}", headers=as_user).json()["messages"]
    assert [m.get("has_widget") for m in messages if m["type"] == "tool_call"] == [True, None]
    url = f"/api/sessions/{sid}/tool-sources/c-video/widget"
    assert client.get(url, headers=as_user).status_code == 404  # its document is not kept
    widgets._store("socialscraper", {"uri": "ui://a", "html": "<head></head>", "hosts": []})
    shown = client.get(url, headers=as_user).json()
    assert shown["data"] == {"k": {"a": 1}} and "Content-Security-Policy" in shown["html"]
    assert client.get(url, headers=auth_headers(second_user)).status_code == 404
    assert client.get(url.replace("c-video", "c-plain"), headers=as_user).status_code == 404
