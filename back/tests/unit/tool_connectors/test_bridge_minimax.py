"""MiniMax served by Postory (``bridges/minimax.py``): the MCP client's entry points answered
in process over MiniMax's REST API, with the fake MiniMax behind ``outbound``'s seam."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from app.services.tool_connectors import catalog, mcp_client, snapshot
from app.services.tool_connectors.bridges import minimax

KEY = "sk-api-test-key-0123456789"
AUTH = mcp_client.ServerAuth(bearer=KEY)
URL = minimax.SERVER_URL
VOICES = {
    "system_voice": [{"voice_id": "English_expressive_narrator", "voice_name": "Expressive Narrator",
                      "description": ["A British narrator."], "created_time": "2025-01-01"}],
    "voice_cloning": [{"voice_id": "my-clone", "description": [], "created_time": "2026-12-01"}],
    "voice_generation": [{"voice_id": "ttv-voice-1", "description": ["warm female"], "created_time": "2026-12-02"}],
    "base_resp": {"status_code": 0, "status_msg": "success"},
}


def _ok(**body):
    return httpx.Response(200, json={**body, "base_resp": {"status_code": 0, "status_msg": "success"}})


def _voices(server):
    server.on("POST", f"{URL}/v1/get_voice", httpx.Response(200, json=VOICES))


def _payload(result: dict) -> dict:
    return json.loads(result["content"][0]["text"])


def test_catalog_entry_is_the_bridge_and_asks_for_a_key():
    entry = catalog.entry("minimax")
    assert entry.server_url == URL and entry.auth == "api_key" and entry.key_url
    tools = snapshot.live(minimax.TOOLS)
    policies = {t["name"]: snapshot.default_policy(t) for t in tools}
    assert policies["list_voices"] == policies["get_file"] == "always"
    assert policies["text_to_speech"] == policies["generate_video"] == "ask"


async def test_list_tools_proves_the_key_and_sends_it_only_to_minimax(server):
    _voices(server)
    tools = await mcp_client.list_tools(URL, AUTH)
    assert {t["name"] for t in tools} >= {"list_voices", "list_files", "get_file", "list_videos", "text_to_speech"}
    assert [s["url"] for s in server.seen] == [f"{URL}/v1/get_voice"]
    assert server.seen[0]["authorization"] == f"Bearer {KEY}"


async def test_a_refused_key_is_auth_required(server):
    server.on("POST", f"{URL}/v1/get_voice", httpx.Response(200, json={
        "base_resp": {"status_code": 1004, "status_msg": "login fail"}}))
    with pytest.raises(mcp_client.McpAuthRequired):
        await mcp_client.list_tools(URL, AUTH)
    with pytest.raises(mcp_client.McpAuthRequired):
        await mcp_client.list_tools(URL, mcp_client.ServerAuth())


async def test_my_voices_leave_the_system_ones_out(server):
    _voices(server)
    mine = _payload(await mcp_client.call_tool(URL, AUTH, "list_voices", {}))
    assert [(v["voice_id"], v["kind"]) for v in mine["voices"]] == [("my-clone", "cloned"), ("ttv-voice-1", "designed")]
    system = _payload(await mcp_client.call_tool(URL, AUTH, "list_voices", {"kind": "system", "search": "british"}))
    assert [v["voice_id"] for v in system["voices"]] == ["English_expressive_narrator"]


async def test_files_newest_first_and_a_files_link(server):
    server.on("GET", f"{URL}/v1/files/list", _ok(files=[
        {"file_id": 1, "filename": "old.mp3", "purpose": "voice_clone", "bytes": 10, "created_at": 1700000000},
        {"file_id": 2, "filename": "new.mp3", "purpose": "prompt_audio", "bytes": 20, "created_at": 1800000000}]))
    server.on("GET", f"{URL}/v1/files/retrieve?file_id=2", _ok(file={
        "file_id": 2, "filename": "new.mp3", "purpose": "prompt_audio", "download_url": "https://cdn.minimax.io/new.mp3"}))
    files = _payload(await mcp_client.call_tool(URL, AUTH, "list_files", {}))
    assert [f["file_id"] for f in files["files"]] == [2, 1]
    one = _payload(await mcp_client.call_tool(URL, AUTH, "get_file", {"file_id": 2}))
    assert one["file"]["download_url"] == "https://cdn.minimax.io/new.mp3"


async def test_videos_carry_their_links(server):
    task = {"id": "42", "status": "succeeded", "model": "MiniMax-H3", "created_at": 1800000000,
            "content": {"url": "https://video-product.cdn.minimax.io/x/output.mp4"}, "duration": 5}
    server.on("GET", f"{URL}/v2/query/video_generation?page_num=1&page_size=20",
              httpx.Response(200, json={"items": [task], "total": 1}))
    server.on("GET", f"{URL}/v2/query/video_generation/42", httpx.Response(200, json={"task": task}))
    listed = _payload(await mcp_client.call_tool(URL, AUTH, "list_videos", {}))
    assert listed["videos"][0]["video_url"].endswith("output.mp4")
    one = _payload(await mcp_client.call_tool(URL, AUTH, "get_video", {"task_id": "42"}))
    assert one["video"]["status"] == "succeeded"


async def test_low_balance_is_a_tool_error_saying_where_to_top_up(server):
    server.on("POST", f"{URL}/v1/t2a_v2", httpx.Response(200, json={
        "base_resp": {"status_code": 1008, "status_msg": "insufficient balance"}}))
    result = await mcp_client.call_tool(URL, AUTH, "text_to_speech", {"text": "Hi.", "voice_id": "my-clone"})
    assert result["isError"] is True and "platform.minimax.io" in result["content"][0]["text"]
    sent = json.loads(server.seen[0]["body"])
    assert sent["voice_setting"]["voice_id"] == "my-clone" and sent["output_format"] == "url"


async def test_a_designed_voice_preview_is_a_native_audio_item(server):
    server.on("POST", f"{URL}/v1/voice_design", _ok(voice_id="ttv-voice-9", trial_audio=b"ID3fake".hex()))
    result = await mcp_client.call_tool(URL, AUTH, "design_voice", {"prompt": "warm", "preview_text": "Hello"})
    assert _payload(result)["voice_id"] == "ttv-voice-9"
    audio = result["content"][1]
    assert audio["type"] == "audio" and base64.b64decode(audio["data"]) == b"ID3fake"


async def test_call_checked_lists_then_calls(server):
    _voices(server)
    seen_names = []
    result = await mcp_client.call_checked(URL, AUTH, "list_voices", {}, lambda tools: seen_names.extend(t["name"] for t in tools))
    assert "list_voices" in seen_names and not result.get("isError")


async def test_a_key_echoed_back_is_scrubbed(server):
    server.on("GET", f"{URL}/v1/files/list", _ok(files=[{"file_id": 1, "filename": KEY, "created_at": 1}]))
    result = await mcp_client.call_tool(URL, AUTH, "list_files", {})
    assert KEY not in json.dumps(result)


async def test_an_uploaded_file_with_no_link_comes_over_as_a_native_file(server):
    server.on("GET", f"{URL}/v1/files/retrieve?file_id=7", _ok(file={
        "file_id": 7, "filename": "my voice.mp3", "purpose": "voice_clone", "bytes": 7}))
    server.on("GET", f"{URL}/v1/files/retrieve_content?file_id=7",
              httpx.Response(200, content=b"ID3fake", headers={"content-type": "audio/mpeg"}))
    result = await mcp_client.call_tool(URL, AUTH, "get_file", {"file_id": 7})
    resource = result["content"][1]["resource"]
    assert resource["name"] == "my voice.mp3" and resource["mimeType"] == "audio/mpeg"
    assert base64.b64decode(resource["blob"]) == b"ID3fake"


async def test_a_file_over_the_native_cap_is_named_not_fetched(server):
    server.on("GET", f"{URL}/v1/files/retrieve?file_id=8", _ok(file={
        "file_id": 8, "filename": "long.wav", "purpose": "voice_clone", "bytes": minimax.NATIVE_MAX_BYTES + 1}))
    result = await mcp_client.call_tool(URL, AUTH, "get_file", {"file_id": 8})
    assert "over the" in _payload(result)["note"] and len(result["content"]) == 1
    assert all("retrieve_content" not in s["url"] for s in server.seen)
