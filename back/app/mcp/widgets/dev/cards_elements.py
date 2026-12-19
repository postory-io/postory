"""Harness states for the ``elements`` card: the characters, places and props the user saved, as pictures.

Each state is ``list_elements`` / ``save_element``'s own answer (``element_ops``) run through the REAL builder; a
made-up studio, no user's data. The pictures are the kit gallery's (``cards_media._gallery``), inline.
"""

from __future__ import annotations

from typing import Callable

from app.mcp.widgets.dev import cards_media as files

_N = iter(range(1, 10_000))


def _row(name: str, slug: str, category: str, *photos: str, text: str = "", **links) -> dict:
    n = next(_N)
    images = [{"asset_id": f"0a300000-0000-4000-8000-{n:06d}{i:06d}", "url": f"{files.FIXTURE_ORIGIN}/library/{p}.jpg",
               "media_type": "image", "available": True, "kept_from_auto_delete": True} for i, p in enumerate(photos)]
    return {"id": f"0f000000-0000-4000-8000-{n:012d}", "slug": slug, "name": name, "category": category, "text": text,
            "images": images, "voice": None, "locations": [], "props": [], "characters": [], **links}


def _link(name: str) -> dict:
    return {"id": "0f000000-0000-4000-8000-000000009999", "slug": name.lower().replace(" ", "-"), "name": name}


MIRA = ("Mira, 34, a potter. Dark curly hair tied up, clay on her apron, warm and a little ironic.\n\nAlways in the same "
        "oatmeal linen apron; never wears jewellery at the wheel. Speaks slowly, looks at the piece, not at the camera.")


def _items() -> list[dict]:
    voice = _row("Mira's voice", "mira-voice", "voice", characters=[_link("Mira")])
    voice["images"] = [{"asset_id": "0a300000-0000-4000-8000-000000000777", "url": None, "media_type": "audio",
                        "available": True, "duration_seconds": 9.4}]
    return [
        _row("Mira", "mira", "character", "avatar", "spring-3", "glaze-dip", text=MIRA, voice=_link("Mira's voice"),
             locations=[_link("Kiln Studio"), _link("Kitchen by the window")], props=[_link("Speckled mug")]),
        _row("Teo, the apprentice", "teo", "character", text="Teo, 22, tall, always late, a red beanie."),
        _row("Kiln Studio", "kiln-studio", "location", "spring-2", characters=[_link("Mira")]),
        _row("Kitchen by the window", "kitchen", "location", "spring-3", characters=[_link("Mira")]),
        _row("Speckled mug", "speckled-mug", "prop", "spring-1", "glaze-tiles", characters=[_link("Mira")]),
        voice,
        _row("Call to action", "cta", "other", text="Book a seat at the wheel: the link is in our bio."),
    ]


def states(res: Callable, err: Callable) -> tuple[dict, dict]:
    with files._gallery(None):
        tool, save = "list_elements", "save_element"
        link = {"elements_url": "https://postory.example.com/settings/elements"}
        items = _items()
        whole = {"items": items, "count": len(items), "limit": 100, **link}
        many = {"items": items + [{**items[n % 5], "id": f"0f000000-0000-4000-8000-{90000 + n:012d}",
                                   "name": f"{items[n % 5]['name']} {n}"} for n in range(16)], "limit": 100, **link}
        many["count"] = len(many["items"])
        one, args = {"item": items[0], **link}, {"item": "mira"}
        made = {"item": items[2], "created": True, **link}

        def state(name, a, result):
            return {"tool": name, "args": a, "result": result}

        return {
            "full": state(tool, {}, res(tool, whole, {})),
            "many": state(tool, {}, res(tool, many, {})),
            "one character": state(tool, args, res(tool, one, args)),
            "saved": state(save, {"name": "Kiln Studio"}, res(save, made, {"name": "Kiln Studio"})),
            "empty": state(tool, {}, res(tool, {"items": [], "count": 0, "limit": 100, **link}, {})),
            "raw fallback (no _meta)": state(tool, {}, res(tool, whole, {}, with_meta=False)),
            "raw — one character": state(tool, args, res(tool, one, args, with_meta=False)),
            "loading": state(tool, {}, None),
            "error": state(tool, {}, err()),
        }, {}


__all__ = ["states"]
