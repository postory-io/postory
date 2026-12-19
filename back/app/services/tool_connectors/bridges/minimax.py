"""MiniMax as a connector: its REST API (platform.minimax.io, global) under the user's API key.

MiniMax publishes no hosted MCP server — only ``minimax-mcp``, run locally with one
key in its environment (platform.minimax.io/docs/guides/mcp-guide, read 12-09) — so
Postory serves its tools here. Read tools list what the user's account keeps: their
own voices (cloned, designed, from music), their files, their video tasks of the
last 7 days (MiniMax keeps no older list) with download links the chat saves to
Media (``save_file``) or puts on a post (``attach_url``). Write tools generate with
the user's MiniMax balance: speech, images, a video task, a designed voice (its
preview lands in Media at once as an audio item). Every request goes through
``outbound`` (https, pinned DNS, one deadline, a byte cap). A key MiniMax refuses
(code 1004/2049, HTTP 401) is :class:`AuthRejected`; every other refusal is a tool
error in MiniMax's own words, a low balance with where to top up.
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from app.services.tool_connectors import outbound
from app.services.tool_connectors.bridges.base import AuthRejected, Refused, UnknownMethod

#: The connection's ``server_url``: MiniMax's global API host (a mainland key does not work here).
SERVER_URL = "https://api.minimax.io"
API = SERVER_URL
SERVER_INFO = {"name": "MiniMax (by Postory)", "version": "1.0"}
PROTOCOL_VERSION = "2025-11-25"

UPSTREAM_MAX_BYTES = 4 * 1024 * 1024
#: A file MiniMax gives no link for (an upload) comes over as its bytes up to this size: base64 of it
#: stays inside the broker's 2 MB answer cap that bounds a native file.
NATIVE_MAX_BYTES = 1_400_000
_MIME_BY_EXT = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "wav": "audio/wav", "mp4": "video/mp4", "mov": "video/quicktime",
                "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
MAX_LISTED = 100
_AUTH_CODES = frozenset({1004, 2049})
_BALANCE_CODES = frozenset({1008})
TOP_UP = "Your MiniMax balance is too low for this. Top it up at https://platform.minimax.io (Billing → Balance), then try again."

_READ = {"readOnlyHint": True, "openWorldHint": True}
_SPEND = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_voices",
        "title": "List voices",
        "description": (
            "List the voices in the user's MiniMax account. kind 'mine' (default): their own voices — cloned, "
            "designed from a description, or made by music generation; a cloned or designed voice shows only "
            "after it has been used once for speech. 'system': MiniMax's ready voices (search narrows them, e.g. "
            "'English' or 'narrator'). Each voice_id can be passed to text_to_speech."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["mine", "system", "all"], "default": "mine"},
                "search": {"type": "string", "description": "Words to match in the voice id, name or description."},
            },
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List voices"},
    },
    {
        "name": "list_files",
        "title": "List files",
        "description": (
            "List the files in the user's MiniMax account (uploads for voice cloning and prompts, inputs for "
            "video and image generation, long-speech text), newest first. get_file gives one file's download link."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "purpose": {
                    "type": "string",
                    "enum": ["voice_clone", "prompt_audio", "t2a_async_input", "video_generation_input",
                             "image_generation_input"],
                    "description": "Only files of this purpose; all when left out.",
                },
            },
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List files"},
    },
    {
        "name": "get_file",
        "title": "Get a file's download link",
        "description": (
            "One MiniMax file by its file_id (from list_files, a video task or a long-speech task): a generated "
            "file answers its download link, to save to the user's Postory Media; an uploaded recording, image or "
            "video (up to 1.4 MB) comes over itself and lands in their Media at once."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"file_id": {"type": "integer", "description": "The file's id."}},
            "required": ["file_id"],
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "Get a file's download link"},
    },
    {
        "name": "list_videos",
        "title": "List videos",
        "description": (
            "The user's MiniMax video generations of the last 7 days (MiniMax keeps no older list), newest "
            "first, each with its status and, once succeeded, its video link, which can be saved to Postory Media."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["queued", "running", "succeeded", "failed", "cancelled"]},
                "page": {"type": "integer", "minimum": 1, "default": 1},
            },
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List videos"},
    },
    {
        "name": "get_video",
        "title": "Check a video",
        "description": (
            "The status of one MiniMax video generation by its task_id and, once it succeeded, its video link, "
            "which can be saved to Postory Media. A video takes a few minutes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "Check a video"},
    },
    {
        "name": "text_to_speech",
        "title": "Make speech",
        "description": (
            "Turn text into speech with one of the user's MiniMax voices (a voice_id from list_voices). Spends "
            "the user's MiniMax balance. Answers an audio link (valid 24 hours) to save to Postory Media."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 10000},
                "voice_id": {"type": "string", "default": "English_expressive_narrator"},
                "model": {"type": "string", "enum": ["speech-2.8-hd", "speech-2.8-turbo", "speech-2.6-hd",
                                                     "speech-2.6-turbo", "speech-02-hd", "speech-02-turbo"],
                          "default": "speech-2.8-hd"},
                "speed": {"type": "number", "minimum": 0.5, "maximum": 2, "default": 1},
                "emotion": {"type": "string", "enum": ["happy", "sad", "angry", "fearful", "disgusted",
                                                       "surprised", "calm", "fluent"]},
                "language": {"type": "string", "description": "The text's language, e.g. 'English', 'Ukrainian' (MiniMax's language_boost)."},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "annotations": {**_SPEND, "title": "Make speech"},
    },
    {
        "name": "generate_image",
        "title": "Generate images",
        "description": (
            "Generate images from a description with MiniMax-H3-Image. Spends the user's MiniMax balance. "
            "Answers image links to save to Postory Media."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1, "maxLength": 32000},
                "aspect_ratio": {"type": "string", "description": "X:Y such as 1:1, 4:5, 9:16 or 16:9; auto when left out."},
                "n": {"type": "integer", "minimum": 1, "maximum": 4, "default": 1},
                "quality": {"type": "string", "enum": ["1K", "2K", "4K"], "default": "2K"},
                "model": {"type": "string", "enum": ["MiniMax-H3-Image", "MiniMax-H3-Image-Highspeed"],
                          "default": "MiniMax-H3-Image"},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        "annotations": {**_SPEND, "title": "Generate images"},
    },
    {
        "name": "generate_video",
        "title": "Start a video",
        "description": (
            "Start a MiniMax video generation from a description, optionally from a first-frame image link. "
            "Spends the user's MiniMax balance. Answers a task_id at once; the video takes a few minutes — "
            "check it with get_video."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1, "maxLength": 7000},
                "first_frame_image_url": {"type": "string", "description": "A public https link to the first frame."},
                "model": {"type": "string", "enum": ["MiniMax-H3", "MiniMax-H3-Highspeed", "MiniMax-H3-Lite"],
                          "default": "MiniMax-H3"},
                "duration": {"type": "integer", "minimum": 5, "maximum": 15, "default": 5},
                "resolution": {"type": "string", "enum": ["480P", "768P", "2K"], "default": "768P"},
                "ratio": {"type": "string", "description": "16:9, 9:16 or 1:1 and others; from the image or 16:9 when left out."},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
        "annotations": {**_SPEND, "title": "Start a video"},
    },
    {
        "name": "design_voice",
        "title": "Design a voice",
        "description": (
            "Create a new voice from a description of how it should sound, with a spoken preview of preview_text "
            "(saved to Postory Media). Spends the user's MiniMax balance. Answers the new voice_id for text_to_speech."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 1, "description": "How the voice sounds: age, gender, accent, mood."},
                "preview_text": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["prompt", "preview_text"],
            "additionalProperties": False,
        },
        "annotations": {**_SPEND, "title": "Design a voice"},
    },
]


def _date(seconds: Any) -> str | None:
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return None
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _failure(status: int, body: Any) -> tuple[int | None, str] | None:
    """(MiniMax's code, its words) when the answer is a refusal, else None."""
    if isinstance(body, dict):
        base = body.get("base_resp")
        if isinstance(base, dict) and base.get("status_code") not in (0, None):
            return int(base["status_code"]), str(base.get("status_msg") or "MiniMax refused the request.")
        error = body.get("error")
        if isinstance(error, dict):
            return None, str(error.get("message") or error.get("type") or "MiniMax refused the request.")
    if status >= 400:
        return None, f"MiniMax answered HTTP {status}."
    if not isinstance(body, dict):
        return None, "MiniMax's answer was not readable."
    return None


async def _call(method: str, path: str, bearer: str, deadline_at: float, *, query: dict | None = None,
                body: dict | None = None) -> dict:
    url = API + path + (f"?{urlencode(query, doseq=True)}" if query else "")
    response = await outbound.request(
        method, url, headers={"Authorization": f"Bearer {bearer}", "Accept": "application/json"},
        json_body=body, max_bytes=UPSTREAM_MAX_BYTES, deadline_at=deadline_at,
    )
    try:
        answer = response.json()
    except ValueError:
        answer = None
    failure = _failure(response.status, answer)
    if failure is None:
        return answer
    code, words = failure
    if response.status == 401 or code in _AUTH_CODES:
        raise AuthRejected(words)
    if response.status == 402 or code in _BALANCE_CODES:
        raise Refused(TOP_UP)
    raise Refused(f"MiniMax: {words}")


def _matches(voice: dict, search: str) -> bool:
    words = search.lower().split()
    text = " ".join(str(voice.get(k) or "") for k in ("voice_id", "name", "description")).lower()
    return all(w in text for w in words)


async def list_voices(args: dict, bearer: str, deadline_at: float) -> dict:
    kind = args.get("kind") or "mine"
    answer = await _call("POST", "/v1/get_voice", bearer, deadline_at, body={"voice_type": "all"})
    groups = {"voice_cloning": "cloned", "voice_generation": "designed", "music_generation": "from music",
              "system_voice": "system"}
    voices = []
    for key, label in groups.items():
        if (kind == "mine" and key == "system_voice") or (kind == "system" and key != "system_voice"):
            continue
        for item in answer.get(key) or []:
            if not isinstance(item, dict) or not item.get("voice_id"):
                continue
            description = item.get("description")
            if isinstance(description, list):
                description = " ".join(str(d) for d in description if d)
            voices.append({"voice_id": item["voice_id"], "name": item.get("voice_name") or None, "kind": label,
                           "description": description or None, "created": item.get("created_time") or None})
    search = str(args.get("search") or "").strip()
    if search:
        voices = [v for v in voices if _matches(v, search)]
    out: dict[str, Any] = {"voices": voices[:MAX_LISTED], "total": len(voices)}
    if len(voices) > MAX_LISTED:
        out["note"] = f"First {MAX_LISTED} shown: narrow with search."
    if kind == "mine" and not voices:
        out["note"] = ("No voices of the user's own yet. A cloned or designed voice shows here only after it was "
                       "used once for speech; kind 'system' lists MiniMax's ready voices.")
    return out


def _file(item: dict) -> dict:
    return {"file_id": item.get("file_id"), "filename": item.get("filename"), "purpose": item.get("purpose"),
            "bytes": item.get("bytes"), "created": _date(item.get("created_at")),
            **({"download_url": item["download_url"]} if item.get("download_url") else {})}


async def list_files(args: dict, bearer: str, deadline_at: float) -> dict:
    query = {"purpose": args["purpose"]} if args.get("purpose") else None
    answer = await _call("GET", "/v1/files/list", bearer, deadline_at, query=query)
    files = [f for f in answer.get("files") or [] if isinstance(f, dict)]
    files.sort(key=lambda f: f.get("created_at") or 0, reverse=True)
    out: dict[str, Any] = {"files": [_file(f) for f in files[:MAX_LISTED]], "total": len(files)}
    if not files:
        out["note"] = "No files in this MiniMax account."
    return out


async def _retrieve(file_id: Any, bearer: str, deadline_at: float) -> dict:
    answer = await _call("GET", "/v1/files/retrieve", bearer, deadline_at, query={"file_id": file_id})
    return _file(answer.get("file") or {})


async def get_file(args: dict, bearer: str, deadline_at: float) -> dict | tuple[dict, list[dict]]:
    file = await _retrieve(args["file_id"], bearer, deadline_at)
    if file.get("download_url"):
        return {"file": file}
    mime = _MIME_BY_EXT.get(str(file.get("filename") or "").rsplit(".", 1)[-1].lower())
    size = file.get("bytes") if isinstance(file.get("bytes"), int) else 0
    if mime is None:
        return {"file": file, "note": "MiniMax gives no link for this file, and it is no audio, image or video Media takes."}
    if size > NATIVE_MAX_BYTES:
        return {"file": file, "note": f"MiniMax gives no link for this file, and at {size} bytes it is over the "
                                      f"{NATIVE_MAX_BYTES} Postory brings over itself."}
    response = await outbound.request(
        "GET", f"{API}/v1/files/retrieve_content?{urlencode({'file_id': file['file_id']})}",
        headers={"Authorization": f"Bearer {bearer}"}, max_bytes=NATIVE_MAX_BYTES, deadline_at=deadline_at,
    )
    if response.status != 200 or response.content_type == "application/json":
        try:
            failure = _failure(response.status, response.json())
        except ValueError:
            failure = None
        raise Refused(f"MiniMax: {failure[1] if failure else 'the file could not be read.'}")
    blob = {"type": "resource", "resource": {
        "uri": f"minimax://files/{file['file_id']}", "name": file.get("filename") or f"MiniMax file {file['file_id']}",
        "mimeType": mime, "blob": base64.b64encode(response.body).decode("ascii")}}
    return {"file": file}, [blob]


def _task(task: dict) -> dict:
    content = task.get("content") if isinstance(task.get("content"), dict) else {}
    out = {"task_id": task.get("id"), "status": task.get("status"), "model": task.get("model"),
           "created": _date(task.get("created_at")), "duration_s": task.get("duration"),
           "resolution": task.get("resolution"), "ratio": task.get("ratio") or None}
    if content.get("url"):
        out["video_url"] = content["url"]
    error = task.get("error")
    if isinstance(error, dict) and error.get("message"):
        out["error"] = error["message"]
    return out


async def list_videos(args: dict, bearer: str, deadline_at: float) -> dict:
    query: dict[str, Any] = {"page_num": max(1, int(args.get("page") or 1)), "page_size": 20}
    if args.get("status"):
        query["filter.status"] = args["status"]
    answer = await _call("GET", "/v2/query/video_generation", bearer, deadline_at, query=query)
    items = [_task(t) for t in answer.get("items") or [] if isinstance(t, dict)]
    out: dict[str, Any] = {"videos": items, "total": answer.get("total", len(items)), "page": query["page_num"]}
    if not items:
        out["note"] = "No MiniMax video generations in the last 7 days."
    return out


async def get_video(args: dict, bearer: str, deadline_at: float) -> dict:
    task_id = str(args["task_id"]).strip()
    try:
        answer = await _call("GET", f"/v2/query/video_generation/{task_id}", bearer, deadline_at)
        return {"video": _task(answer.get("task") or {})}
    except Refused:
        pass  # an older (v1) task: its own query, its file by id
    answer = await _call("GET", "/v1/query/video_generation", bearer, deadline_at, query={"task_id": task_id})
    out: dict[str, Any] = {"task_id": task_id, "status": answer.get("status")}
    if answer.get("file_id"):
        file = await _retrieve(answer["file_id"], bearer, deadline_at)
        out.update({"file_id": file.get("file_id"), "video_url": file.get("download_url")})
    return {"video": out}


async def text_to_speech(args: dict, bearer: str, deadline_at: float) -> dict:
    voice = {"voice_id": args.get("voice_id") or "English_expressive_narrator", "speed": args.get("speed") or 1}
    if args.get("emotion"):
        voice["emotion"] = args["emotion"]
    body: dict[str, Any] = {"model": args.get("model") or "speech-2.8-hd", "text": args["text"], "stream": False,
                            "voice_setting": voice, "audio_setting": {"format": "mp3"}, "output_format": "url"}
    if args.get("language"):
        body["language_boost"] = args["language"]
    answer = await _call("POST", "/v1/t2a_v2", bearer, deadline_at, body=body)
    extra = answer.get("extra_info") or {}
    return {"audio_url": (answer.get("data") or {}).get("audio"), "voice_id": voice["voice_id"],
            "duration_s": round((extra.get("audio_length") or 0) / 1000, 1) or None,
            "characters": extra.get("usage_characters"), "note": "The link is valid for 24 hours."}


async def generate_image(args: dict, bearer: str, deadline_at: float) -> dict:
    body: dict[str, Any] = {"model": args.get("model") or "MiniMax-H3-Image", "prompt": args["prompt"],
                            "n": int(args.get("n") or 1), "area": args.get("quality") or "2K",
                            "response_format": "url"}
    if args.get("aspect_ratio"):
        body["aspect_ratio"] = args["aspect_ratio"]
    answer = await _call("POST", "/v1/images/generations", bearer, deadline_at, body=body)
    images, failed = [], []
    for item in answer.get("data") or []:
        if isinstance(item, dict) and item.get("url"):
            images.append({"image_url": item["url"], "size": item.get("size")})
        elif isinstance(item, dict) and isinstance(item.get("error"), dict):
            failed.append(item["error"].get("message"))
    out: dict[str, Any] = {"images": images}
    if failed:
        out["failed"] = failed
    return out


async def generate_video(args: dict, bearer: str, deadline_at: float) -> dict:
    content: list[dict[str, Any]] = [{"type": "text", "text": args["prompt"]}]
    if args.get("first_frame_image_url"):
        content.append({"type": "image_url", "image_url": {"url": args["first_frame_image_url"]}, "role": "first_frame"})
    body: dict[str, Any] = {"model": args.get("model") or "MiniMax-H3", "content": content,
                            "duration": int(args.get("duration") or 5), "resolution": args.get("resolution") or "768P"}
    if args.get("ratio"):
        body["ratio"] = args["ratio"]
    answer = await _call("POST", "/v2/video_generation", bearer, deadline_at, body=body)
    return {"task_id": answer.get("task_id"), "status": "queued",
            "note": "The video takes a few minutes: check it with get_video and this task_id."}


async def design_voice(args: dict, bearer: str, deadline_at: float) -> tuple[dict, list[dict]]:
    answer = await _call("POST", "/v1/voice_design", bearer, deadline_at,
                         body={"prompt": args["prompt"], "preview_text": args["preview_text"]})
    out = {"voice_id": answer.get("voice_id"),
           "note": "Use this voice_id with text_to_speech; it shows in list_voices after its first use."}
    extra: list[dict] = []
    trial = answer.get("trial_audio")
    if isinstance(trial, str) and trial:
        try:
            audio = binascii.unhexlify(trial)
            extra.append({"type": "audio", "mimeType": "audio/mpeg", "data": base64.b64encode(audio).decode("ascii")})
        except (binascii.Error, ValueError):
            pass
    return out, extra


_HANDLERS = {
    "list_voices": list_voices, "list_files": list_files, "get_file": get_file, "list_videos": list_videos,
    "get_video": get_video, "text_to_speech": text_to_speech, "generate_image": generate_image,
    "generate_video": generate_video, "design_voice": design_voice,
}


def _text(value: Any) -> dict:
    return {"type": "text", "text": json.dumps(value, ensure_ascii=False)}


async def _tools_call(params: dict, bearer: str, deadline_at: float) -> dict:
    name = params.get("name")
    args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    try:
        answer = await handler(args, bearer, deadline_at)
    except Refused as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    except (KeyError, TypeError, ValueError):
        return {"content": [{"type": "text", "text": "The arguments did not fit this tool's schema."}], "isError": True}
    extra: list[dict] = []
    if isinstance(answer, tuple):
        answer, extra = answer
    return {"content": [_text(answer), *extra], "structuredContent": answer}


async def rpc(method: str, params: dict | None, bearer: str | None, deadline_at: float) -> dict[str, Any]:
    """One MCP request of ``mcp_client``'s session, answered here."""
    if method == "initialize":
        return {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
    if not bearer:
        raise AuthRejected("no key")
    if method == "tools/list":
        # The key is proven here (connect, refresh, the broker's check before a call): a cheap read.
        await _call("POST", "/v1/get_voice", bearer, deadline_at, body={"voice_type": "voice_cloning"})
        return {"tools": [dict(t) for t in TOOLS]}
    if method == "tools/call":
        return await _tools_call(params or {}, bearer, deadline_at)
    raise UnknownMethod(method)
