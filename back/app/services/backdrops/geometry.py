"""Where the photo stands on its background, in pixels.

The browser's preview computes the same numbers (``front/src/lib/backdropGeometry.ts``); both are
tested against one file of cases (``back/tests/fixtures/backdrop_geometry.json``), so a preview
never shows what the file will not be. Rounding is half up in both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

Shape = Literal["auto", "background", "1:1", "4:5", "16:9", "9:16"]
Shadow = Literal["none", "soft", "strong"]
SHAPES: tuple[Shape, ...] = ("auto", "background", "1:1", "4:5", "16:9", "9:16")
SHADOWS: tuple[Shadow, ...] = ("none", "soft", "strong")
PADDING_MAX, CORNERS_MAX = 30, 50

#: The result's longest side; a bigger canvas is scaled down whole.
MAX_SIDE = 4096
#: A small photo is enlarged toward this short side, by :data:`MAX_ENLARGE` at the most.
GOOD_SHORT_SIDE, MAX_ENLARGE = 1080, 2.0

#: The shadow, as shares of the margin beside the photo (at most :data:`SHADOW_ROOM` of the short
#: side): how far it falls, how soft its edge is (the blur's standard deviation), how dark it is.
SHADOW_ROOM = 0.08
SHADOW_LOOK: dict[str, tuple[float, float, float]] = {
    "none": (0.0, 0.0, 0.0), "soft": (0.25, 0.3, 0.32), "strong": (0.35, 0.42, 0.55),
}


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    #: The photo's box on the canvas.
    x: int
    y: int
    photo_width: int
    photo_height: int
    radius: int
    shadow_drop: float
    shadow_blur: float
    shadow_alpha: float


def _round(value: float) -> int:
    return math.floor(value + 0.5)


def layout(photo: tuple[int, int], background: tuple[int, int], *, shape: Shape, padding: float,
           corners: float, shadow: Shadow) -> Layout:
    """The canvas and the photo's box on it. ``padding`` is a percent of the canvas's short side,
    ``corners`` of the photo's."""
    width, height = photo
    margin = padding / 100
    if shape == "auto":
        side = margin * min(width, height) / (1 - 2 * margin)
        full_width, full_height = width + 2 * side, height + 2 * side
    else:
        if shape == "background":
            ratio = background[0] / background[1]
        else:
            across, down = shape.split(":")
            ratio = int(across) / int(down)
        # The smallest canvas of this ratio that holds the photo with the margin on every side.
        wide, tall = max(ratio, 1.0), max(1 / ratio, 1.0)
        short = max(width / (wide - 2 * margin), height / (tall - 2 * margin))
        full_width, full_height = short * wide, short * tall
    longest, shortest = max(full_width, full_height), min(full_width, full_height)
    scale = min(MAX_SIDE / longest, max(1.0, min(MAX_ENLARGE, GOOD_SHORT_SIDE / shortest)))
    canvas_width, canvas_height = max(1, _round(full_width * scale)), max(1, _round(full_height * scale))
    photo_width = min(canvas_width, max(1, _round(width * scale)))
    photo_height = min(canvas_height, max(1, _round(height * scale)))
    x, y = (canvas_width - photo_width) // 2, (canvas_height - photo_height) // 2
    shortest = min(canvas_width, canvas_height)
    room = min(margin, SHADOW_ROOM) * shortest
    drop, blur, alpha = SHADOW_LOOK[shadow]
    return Layout(
        width=canvas_width, height=canvas_height, x=x, y=y, photo_width=photo_width, photo_height=photo_height,
        radius=_round(corners / 100 * min(photo_width, photo_height)),
        shadow_drop=drop * room, shadow_blur=blur * room, shadow_alpha=alpha if room else 0.0,
    )
