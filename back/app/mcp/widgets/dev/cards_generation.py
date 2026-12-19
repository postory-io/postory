"""Harness states for the ``generation`` card: an AI image or video priced, being made, made, failed.

Each state is a tool's own answer (the shape ``image_ops`` / ``video_ops`` / ``upscale_ops`` / ``change_ops`` return)
run through the REAL builder; what the builder reads from the caller's rows (the prompt, the start, the files it is
made from) is given here, a fixture having none. A made-up studio's files, no user's data. The pictures are the kit
gallery's (``cards_media._gallery``), the clip ``img/clip.mp4``, both inline.

``CALLS`` answers the card's own reads by the take's id: :data:`LIVE` comes back made, so "making (turns ready)" walks
the whole change; :data:`SLOW` stays pending.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from app.mcp.widgets import PAYLOAD_KEY, payloads_media
from app.mcp.widgets.dev import cards_elements
from app.mcp.widgets.dev import cards_media as files
from app.mcp.widgets.dev.cards_kit import IMG
from app.mcp.widgets.payload_common import PAYLOAD_VERSION
from app.mcp.widgets.payloads_generation import IMAGE_TOOLS, VIDEO_TOOLS, generation_payload
from app.services.videos.catalog import registry

CLIP_ID = "0a200000-0000-4000-8000-000000000002"
LONG_CLIP = "0a200000-0000-4000-8000-000000000003"
HOUR_CLIP = "0a200000-0000-4000-8000-000000000004"
LIVE = "0e000000-0000-4000-8000-000000000011"
SLOW = "0e000000-0000-4000-8000-000000000012"
TAKES = [f"0e000000-0000-4000-8000-00000000002{n}" for n in range(4)]
CLIP = files.FIXTURE_ORIGIN + "/library/clip.mp4"
DRAFT = files._draft_dest()
DRAFT_MODEL = registry.model_for("draft")
LIBRARY = files._library_dest()
UGC = ("@mira sits at her kitchen table by the window, holds the glazed cup up to the camera and says: \"I threw away "
       "three mugs before I found this one.\" Handheld phone shot, morning light, small natural camera shake, she takes "
       "a sip and laughs. No music, only room sound and her voice.")
SOURCES = [
    {"type": "image", "src": "avatar", "label": "Mira"}, {"type": "image", "src": "spring-1", "label": "Mira's kitchen"},
    {"type": "image", "src": "spring-2", "label": "Reference"}, {"type": "audio", "label": "Mira's voice"},
]


def _video(status: str, gid: str = SLOW, **extra) -> dict:
    body = {"generation_id": gid, "status": status, "model": DRAFT_MODEL.id, "aspect_ratio": "9:16",
            "duration": 12, "resolution": "480p", "sound": True, "price_credits": 96.0, "credits_charged": 0.0,
            "destination": LIBRARY}
    body.update(extra)
    if status == "succeeded":
        body.setdefault("credits_charged", 91.0)
        body["video"] = {"url": CLIP, "width": 360, "height": 640, "duration_seconds": 12.1, "file_size": 2_400_000,
                         "asset_id": CLIP_ID, **extra.get("video", {})}
    return body


def _video_quote(**extra) -> dict:
    return {"status": "quote", "price_credits": 96, "balance_credits": 412.5, "aspect_ratio": "9:16", "duration": 12,
            "model": {"id": DRAFT_MODEL.id, "label": DRAFT_MODEL.label}, "resolution": "480p",
            "sound": True, "destination": LIBRARY, "takes": "about 2 min", "confirmation_token": "fixture-token", **extra}


def _upscale_quote() -> dict:
    prices = [(38, 95), (73, 210)]
    tools = [{"key": u.key, "label": u.label, "price_credits": price, "expected_seconds": seconds, "refusal": None}
             for u, (price, seconds) in zip(registry.UPSCALERS.values(), prices)]
    return {"status": "quote", "price_credits": 38, "balance_credits": 316.5, "takes_seconds": 95,
            "video": {"kind": "library", "id": LIVE, "seconds": 12.1, "width": 496, "height": 864, "resolution": "480p"},
            "upscaler": {"key": tools[0]["key"], "label": tools[0]["label"]}, "confirmation_token": "fixture-token",
            "upscalers": tools}


def _long_upscale_quote() -> dict:
    """A video longer than one upscale job takes: split, made in parts, joined back."""
    from app.services.videos.upscale import split_note

    pick = registry.UPSCALERS[registry.DEFAULT_UPSCALER]
    body = _upscale_quote()
    seconds, parts = 32.0, pick.parts(32.0)
    return {**body, "price_credits": 35, "takes_seconds": 490, "parts": parts,
            "split_note": split_note(pick.label, seconds, pick.part_seconds, parts),
            "video": {**body["video"], "id": LONG_CLIP, "seconds": seconds},
            "upscalers": [{**t, "price_credits": p, "expected_seconds": s, "part_seconds": u.part_seconds,
                           "max_seconds": u.max_seconds, "parts": u.parts(seconds)}
                          for t, u, (p, s) in zip(body["upscalers"], registry.UPSCALERS.values(), [(35, 490), (350, 130)])]}


def _ago(seconds: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()


def states(res: Callable, err: Callable) -> tuple[dict, dict]:
    with files._gallery(None):
        swapped = payloads_media._image_src
        clip = "data:video/mp4;base64," + base64.b64encode((IMG / "clip.mp4").read_bytes()).decode()
        payloads_media._image_src = lambda url: clip if url == CLIP else swapped(url)
        return _states(res, err)  # _gallery puts the real check back


def _states(res: Callable, err: Callable) -> tuple[dict, dict]:
    from app.mcp.widgets.dev.cards_kit import image

    sources = [{**s, "src": image(s["src"])} if s.get("src") else s for s in SOURCES]

    def result(tool: str, body: dict, args: dict, rows: Optional[dict] = None, meta: bool = True) -> dict:
        out = res(tool, body, args, with_meta=False)
        payload = generation_payload(tool, body, args)
        assert payload is not None and payload["v"] == PAYLOAD_VERSION
        rows = dict(rows or {})
        if "items" not in rows and "items" in payload and rows.get("started_at"):
            payload["items"][0]["started_at"] = rows["started_at"]
        if meta:
            out["_meta"] = {PAYLOAD_KEY: {**payload, **rows}}
        return out

    def one(tool: str, body: dict, args: dict, rows: Optional[dict] = None, meta: bool = True) -> dict:
        return {"tool": tool, "args": args, "result": result(tool, body, args, rows, meta)}

    def priced(tool: str, read_tool: str, left: int = 86400, key: str = SLOW) -> dict:
        """The button of a price with ``left`` seconds to go (a real one comes from its stored confirmation)."""
        return {"start": {"tool": tool, "token": "fixture-token", "key": key, "read": read_tool, "expires_at": _ago(-left)}}

    video_price, image_price = priced("generate_video", VIDEO_TOOLS[1]), priced("generate_image", IMAGE_TOOLS[1])
    image_args = {"prompt": files.PROMPT, "aspect_ratio": "4:5"}
    made_image = files._made(LIBRARY, files._url("spring-1"))
    wide = files._made(LIBRARY, files._url("glaze-tiles"))
    wide["image"].update(width=2048, height=1152)
    start, read = {"confirmation_token": "fixture-token"}, {"generation_id": SLOW}
    words, ugc = {"prompt": files.PROMPT}, {"prompt": UGC, "expected_seconds": 130, "sources": sources}

    def take(n: int, status: str) -> dict:
        body = files._made(LIBRARY, files._url(files.PHOTOS[n])) if status == "succeeded" else files._generation(status)
        payload = generation_payload("get_image_generation", {**body, "generation_id": TAKES[n]}, {})
        return payload["items"][0]

    waiting, ready = _video("pending", LIVE), _video("succeeded", LIVE)
    out = {
        "full": one("generate_video", waiting, start, ugc),
        "video price": one("generate_video", _video_quote(), {"prompt": UGC}, {"sources": sources, **video_price}),
        "video price, the press refused": one("generate_video", _video_quote(), {"prompt": UGC},
                                              priced("change_video", VIDEO_TOOLS[1])),
        "video price, long gone": one("generate_video", _video_quote(), {"prompt": UGC},
                                      priced("generate_video", VIDEO_TOOLS[1], -60, TAKES[0])),
        "video price, opened again and made": one("generate_video", _video_quote(), {"prompt": UGC}, {
            "sources": sources, **priced("generate_video", VIDEO_TOOLS[1], -60, LIVE)}),
        "video price, three takes, notes": one("generate_video", _video_quote(
            variants=3, price_credits=288, price_each_credits=96,
            left_out_notes=["Mira's second photo was left out: this model takes 4 reference photos."]), {"prompt": UGC}, video_price),
        "making (long)": one("generate_video", _video("pending"), start, {**ugc, "started_at": _ago(70)}),
        "video ready": one("get_video_generation", ready, read, {"prompt": UGC}),
        "video ready on a draft": one("get_video_generation", {**ready, "destination": DRAFT}, read, {"prompt": UGC}),
        "video refused": one("get_video_generation", _video("failed", error_code="real_person_refused"), read, {"prompt": UGC}),
        "1080p price": one("upscale_video", _upscale_quote(), {"video_id": LIVE}, {"sources": [
            {"type": "video", "src": result("get_video_generation", ready, {})["_meta"][PAYLOAD_KEY]["items"][0]["media"]["src"],
             "label": "Your video"}], **priced("upscale_video", VIDEO_TOOLS[1])}),
        "1080p price, a long video": one("upscale_video", _long_upscale_quote(), {"video_id": LONG_CLIP},
                                         priced("upscale_video", VIDEO_TOOLS[1])),
        "edit ready (32 s)": one("get_video_generation", _video("succeeded", TAKES[1], model="postory/edit", credits_charged=0.0,
            video={"url": CLIP, "width": 480, "height": 854, "duration_seconds": 32.0, "asset_id": LONG_CLIP}), read),
        "edit ready (1080p refused)": one("get_video_generation", _video("succeeded", TAKES[2], model="postory/edit", credits_charged=0.0,
            video={"url": CLIP, "width": 480, "height": 854, "duration_seconds": 32.0, "asset_id": HOUR_CLIP}), read),
        "edit ready (too long for 1080p)": one("get_video_generation", _video("succeeded", TAKES[3], model="postory/edit", credits_charged=0.0,
            video={"url": CLIP, "width": 480, "height": 854, "duration_seconds": 400.0, "asset_id": HOUR_CLIP}), read),
        "joining": one("edit_video", _video("pending", model="postory/edit", price_credits=0.0), {}, {"expected_seconds": 12}),
        "image price": one("generate_image", files._quote(), image_args, {"expected_seconds": 25, **image_price}),
        "image being made": one("generate_image", files._generation("pending", generation_id=SLOW, destination=LIBRARY), start,
                                {**words, "expected_seconds": 25}),
        "image ready (wide)": one("generate_image", wide, start, words),
        "image ready (character sheet)": one("get_image_generation", {**wide, "save_as": "character"}, read, words),
        "image ready (sheet saved)": one("get_image_generation", {
            **wide, "save_as": "character", "saved_element": {"id": LIVE, "slug": "emma", "name": "Emma"}}, read, words),
        "image ready (in a post already)": one("generate_image", wide, start, {
            **words, "on_post": {"status": "draft", "link": DRAFT["url"]}}),
        "image ready on a draft": one("get_image_generation", files._made(DRAFT, files._url("spring-2")), read, words),
        "image ready (cannot show)": one("get_image_generation", files._made(LIBRARY, files.BLOCKED), read, words),
        "image failed": one("get_image_generation", files._generation("failed", error_code="refused_by_provider"), read, words),
        "four takes, two ready": one("generate_image", files._generation("pending", destination=LIBRARY), start, {
            **words, "expected_seconds": 25,
            "items": [take(0, "succeeded"), take(1, "pending"), take(2, "succeeded"), take(3, "pending")]}),
        "four takes ready": one("generate_image", made_image, start, {
            **words, "items": [take(n, "succeeded") for n in range(3)] + [{"id": TAKES[3], "status": "failed", "reason": "The image model refused this prompt."}]}),
        "raw fallback (making)": one("generate_video", _video("pending"), start, meta=False),
        "raw fallback (price)": one("generate_video", _video_quote(), {"prompt": UGC}, meta=False),
        "loading": {"tool": "generate_video", "args": start, "result": None},
        "error": {"tool": "generate_video", "args": start, "result": err()},
    }
    refused = {"isError": True, "content": [{"type": "text", "text": json.dumps(
        {"code": "credit_limit", "message": "This video costs more credits than this Postory account has left."})}]}
    too_long = {"isError": True, "content": [{"type": "text", "text": json.dumps(
        {"code": "upscale_too_long", "message": "This video is too long for this upscaler, even split into parts."})}]}
    saved = cards_elements.states(res, err)[0]["saved"]["result"]
    # The facts of a new draft the card reads, alone: cards_post's own state swaps the facts' reader for good.
    drafted = {"content": [], "_meta": {PAYLOAD_KEY: {"v": PAYLOAD_VERSION, "kind": "post", "posts": [
        {"id": DRAFT["post_id"], "link": DRAFT["url"]}]}}}
    # Several accounts and no default, in the shape ChatGPT gives a card a refused call (its own live answer).
    choose = json.dumps({"code": "account_choice_required", "message": "The user has 2+ connected accounts.", "accounts": [
        {"connection_id": f"acc-{n}", "platform": platform, "handle": handle, "label": f"@{handle} · {platform}"}
        for n, (platform, handle) in enumerate((
            ("x", "kiln_studio"), ("bluesky", "kiln.bsky.social"), ("linkedin", "Kiln's Studio"), ("instagram", "kiln_studio")))]})
    printed = {"error": {"code": -32000, "message": json.dumps({"detail": (
        "Error code: INVALID_ARGUMENT; Error: RuntimeException: Error calling MCP tool: "
        f"[TextContent(type='text', text={choose!r}, annotations=None, meta=None)]")})}}
    calls = {
        "save_element||p1|": saved, "create_draft||p1|": printed, "create_draft|account|acc-1": drafted, f"upscale_video|{CLIP_ID}": out["1080p price"]["result"],
        f"upscale_video|{LONG_CLIP}": out["1080p price, a long video"]["result"], f"upscale_video|{HOUR_CLIP}": too_long,
        "generate_video||p1|": out["full"]["result"], "upscale_video||p1|": out["full"]["result"],
        "generate_image||p1|": out["image being made"]["result"], "change_video||p1|": refused,
        f"get_video_generation|{LIVE}": result("get_video_generation", ready, {}),
        f"get_video_generation|{SLOW}": result("get_video_generation", _video("pending"), {}),
        f"get_image_generation|{SLOW}": result("get_image_generation", files._generation("pending", generation_id=SLOW), {}),
        **{f"get_image_generation|{t}": result("get_image_generation", files._generation("pending", generation_id=t), {}) for t in TAKES},
    }
    return out, calls


__all__ = ["states"]
