"""Harness states for the ``media`` card: the library grid, a
file saved to the library, a saved post's image; and the answers of an AI image
``cards_generation`` draws its states from.

Each state is a tool's own answer (the shape ``media_library_ops`` and
``image_ops`` return) run through the REAL builder (``widgets.widget_result``),
a made-up studio's files (no user's data). Only the image check is swapped
while the states are built (``_gallery``): a fixture URL on
``FIXTURE_ORIGIN`` becomes the kit gallery's ``data:`` crop
(``cards_kit.image``), which the harness CSP allows; ``missing`` becomes a URL
on a CSP origin that does not load (the card's own fallback); any other URL
meets the real rule. A real payload only ever carries https URLs on the
card's CSP origins.

``--media-url`` puts a public image on the "post image" state instead of a
gallery crop. A live answer is rendered with the harness's ``--saved FILE``.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Callable, Optional

from app.mcp import links
from app.mcp.widgets import payloads_media
from app.mcp.widgets.dev.cards_kit import image

#: A made-up media origin the fixtures' URLs sit on (never fetched).
FIXTURE_ORIGIN = "https://media.postory.test"
PHOTOS = ("spring-1", "glaze-tiles", "spring-2", "glaze-dip", "spring-3", "avatar")
#: A CSP-allowed origin (X's CDN) that answers 404.
MISSING = "https://pbs.twimg.com/media/postory-qa-missing-image.jpg"
BLOCKED = "https://example.invalid/untrusted.jpg"

SPRING = {"id": "0d000000-0000-4000-8000-000000000001", "name": "Spring launch"}
WORKSHOP = {"id": "0d000000-0000-4000-8000-000000000002", "name": "Glaze workshop"}
PRODUCT = {"id": "0d000000-0000-4000-8000-000000000003", "name": "Product shots"}
FOLDERS = [PRODUCT, WORKSHOP, SPRING]
POST = "0b000000-0000-4000-8000-0000000000e1"
GEN = "0e000000-0000-4000-8000-000000000001"
PROMPT = "A glazed ceramic vase on a sunlit oak table, soft morning light, a sprig of olive leaves"


def _url(name: str) -> str:
    return f"{FIXTURE_ORIGIN}/library/{name}.jpg"


def _file(n: int, name: str, photo: Optional[str], **extra) -> dict:
    row = {
        "id": f"0f000000-0000-4000-8000-0000000000{n:02d}",
        "file_name": name, "type": "image", "mime_type": "image/jpeg",
        "size_bytes": 184_000 + n * 37_311, "width": 1536, "height": 1229,
        "used_in_posts": 0, "url": _url(photo) if photo else BLOCKED,
        "created_at": "2026-11-18T09:00:00Z",
    }
    row.update(extra)
    return row


def _library_items() -> list[dict]:
    return [
        _file(1, "spring-teaser-hero.jpg", "spring-1", used_in_posts=3, folder=SPRING,
              alt_text="Stoneware cups on a wooden shelf"),
        _file(2, "glaze-test-tiles.jpg", "glaze-tiles", used_in_posts=1, folder=WORKSHOP,
              alt_text="Rows of glaze test tiles"),
        {"id": "0f000000-0000-4000-8000-000000000003", "file_name": "kiln-opening.mp4", "type": "video",
         "mime_type": "video/mp4", "size_bytes": 18_400_000, "width": 1080, "height": 1920,
         "duration_seconds": 27.4, "used_in_posts": 1, "url": _url("kiln-opening"),
         "folder": WORKSHOP, "created_at": "2026-11-17T09:00:00Z"},
        _file(4, "vase-on-table.jpg", "spring-2", folder=SPRING),
        _file(5, "dipping-the-bowl.jpg", "glaze-dip", used_in_posts=2, folder=WORKSHOP,
              alt_text="Hands dipping a bowl in white glaze"),
        _file(6, "window-corner-with-a-very-long-file-name-from-the-camera-roll.jpg", "spring-3"),
        _file(7, "team-portrait.jpg", "avatar", used_in_posts=5, folder=PRODUCT),
        _file(8, "imported-from-elsewhere.jpg", None),
    ]


def library_body(items: Optional[list] = None, *, total: Optional[int] = None, first: bool = True,
                 over_limit: bool = False) -> dict:
    """``list_media_library``'s answer (``media_library_ops.list_page``)."""
    rows = _library_items() if items is None else items
    count = len(rows) if total is None else total
    body = {"items": rows, "has_more": count > len(rows), "total": count,
            "usage": {"files": 31, "bytes": 412_000_000, "max_bytes": 5_368_709_120,
                      "over_limit": over_limit}}
    if body["has_more"]:
        body["next_cursor"] = "fixture-cursor"
    if first:
        body["folders"] = FOLDERS
    return body


def _generation(status: str, **extra) -> dict:
    """``generate_image`` / ``get_image_generation`` (``image_ops.read_row``)."""
    body = {"generation_id": GEN, "status": status, "model": "bytedance-seed/seedream-5-5",
            "aspect_ratio": "1:1", "resolution": "2K", "price_credits": 7.0, "credits_charged": 0.0}
    body.update(extra)
    return body


def _draft_dest() -> dict:
    return {"type": "draft", "post_id": POST, "part": 1,
            "url": f"https://postory.example.com/calendar?view=list&post={POST}"}


def _library_dest(folder: Optional[dict] = SPRING) -> dict:
    return {"type": "library", "folder": folder, "url": "https://postory.example.com/media-library"}


def _quote() -> dict:
    """``image_ops.quote`` — its token stays in the model's JSON, never the card's."""
    return {
        "status": "quote", "price_credits": 7, "balance_credits": 182.5,
        "model": {"id": "bytedance-seed/seedream-5-5", "label": "Seedream 5.5"},
        "aspect_ratio": "4:5", "resolution": "2K", "destination": _library_dest(),
        "models": [], "confirmation_token": "fixture-token-never-in-the-card", "expires_in": 600,
        "approval_status": "yes_or_prior_ask", "note": "…", "hint_id": "image_quote",
    }


def _made(dest: dict, url: str, **extra) -> dict:
    image_row = {"media_id": "0a100000-0000-4000-8000-000000000001", "url": url, "width": 2048, "height": 2048}
    if dest["type"] == "library":
        image_row = {"asset_id": "0a200000-0000-4000-8000-000000000001", "url": url,
                     "width": 2048, "height": 2048, "folder": dest.get("folder")}
    return _generation("succeeded", destination=dest, image=image_row, credits_charged=6.0,
                       next="schedule_draft" if dest["type"] == "draft" else "attach_media_from_library",
                       **extra)


@contextmanager
def _gallery(media_url: Optional[str]):
    real = payloads_media._image_src

    def swapped(url):
        if isinstance(url, str) and url.startswith(FIXTURE_ORIGIN + "/"):
            name = url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            return image(name) if name in PHOTOS else real(MISSING)
        return real(url)

    # Postory's page links as production composes them (https), so the
    # header's "Open library" shows as it would; dev's frontend_url is http.
    base = links._base
    payloads_media._image_src = swapped
    links._base = lambda: "https://postory.example.com"
    try:
        yield
    finally:
        payloads_media._image_src = real
        links._base = base


def states(res: Callable, err: Callable, media_url: Optional[str] = None) -> tuple[dict, dict]:
    with _gallery(media_url):
        return _states(res, err, media_url)


def _states(res: Callable, err: Callable, media_url: Optional[str]) -> tuple[dict, dict]:
    lib, save, post = "list_media_library", "save_media_to_library", "get_post_media"
    first = {"limit": 8}
    spring = {"folder": "spring launch", "limit": 20}
    in_spring = [i for i in _library_items() if i.get("folder") == SPRING]
    saved_asset = _file(9, "workshop-poster.jpg", "glaze-dip", used_in_posts=1, folder=WORKSHOP)
    post_args = {"post_id": "fixture-post", "media_index": 1}
    post_body = {"post_id": "fixture-post", "media_index": 1, "media_url": media_url or _url("spring-2")}

    def one(tool: str, body: dict, args: dict, meta: bool = True) -> dict:
        return {"tool": tool, "args": args, "result": res(tool, body, args, with_meta=meta)}

    states = {
        "full": one(lib, library_body(total=24), first),
        "folder": one(lib, library_body(in_spring, first=True), spring),
        "empty": one(lib, library_body([], first=False), {}),
        "empty folder": one(lib, library_body([], first=True), {"folder": "Product shots"}),
        "over limit": one(lib, library_body(_library_items()[:4], total=4, over_limit=True), first),
        "saved": one(save, {"asset": saved_asset, "duplicate": False,
                            "usage": {"files": 32, "bytes": 1, "max_bytes": None, "over_limit": False}},
                     {"media_id": "0a100000-0000-4000-8000-000000000009", "folder": "Glaze workshop"}),
        "saved (duplicate)": one(save, {"asset": {**saved_asset, "folder": None}, "duplicate": True,
                                        "usage": {}}, {"media_id": "0a100000-0000-4000-8000-000000000009"}),
        "post image": one(post, post_body, post_args),
        "post image (blocked origin)": one(post, {**post_body, "media_url": BLOCKED}, post_args),
        "post image (missing)": one(post, {**post_body, "media_url": _url("missing")}, post_args),
        "raw fallback (library, no _meta)": one(lib, library_body(total=24), first, meta=False),
        "loading": {"tool": lib, "args": first, "result": None},
        "error": {"tool": lib, "args": first, "result": err()},
    }
    return states, {}


__all__ = ["FIXTURE_ORIGIN", "library_body", "states"]
