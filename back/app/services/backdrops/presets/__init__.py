"""Our ready-made backgrounds, so a photo can go on one before the user has any: soft gradients,
1920x1200 JPEGs beside this file. The browser's preview and the renderer read the same files."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

PresetName = Literal[
    "dusk", "ocean", "sunset", "mint", "lilac", "peach", "candy", "aurora", "forest", "midnight", "graphite", "paper",
]
NAMES: tuple[str, ...] = get_args(PresetName)
#: How a background names one: ``preset:dusk``. No element's slug holds a colon.
PREFIX = "preset:"
PATH = "/api/media-library/backdrop-presets"
#: A background a model draws is something to lay a picture on, never a picture of its own: the app's Generate
#: (front ``BackdropGenerate.asBackground``) and the chat's ``image background`` wrap the user's words in this.
AS_BACKGROUND = ("A clean abstract background to place a screenshot on: {words}. Soft and uncluttered, edge to edge. "
                 "No text, no letters, no logos, no devices, no frames, no people.")


def path(name: str) -> str:
    """Where the browser reads it."""
    return f"{PATH}/{name}.jpg"


@lru_cache(maxsize=len(NAMES))
def read(name: str) -> bytes:
    if name not in NAMES:
        raise KeyError(name)
    return (Path(__file__).parent / f"{name}.jpg").read_bytes()
