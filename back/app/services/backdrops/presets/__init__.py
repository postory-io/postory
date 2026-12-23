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


def path(name: str) -> str:
    """Where the browser reads it."""
    return f"{PATH}/{name}.jpg"


@lru_cache(maxsize=len(NAMES))
def read(name: str) -> bytes:
    if name not in NAMES:
        raise KeyError(name)
    return (Path(__file__).parent / f"{name}.jpg").read_bytes()
