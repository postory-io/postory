"""Where the photo stands on its background: the cases the browser's preview is held to as well
(``front/src/lib/backdropGeometry.test.ts`` reads the same file)."""

import json
from pathlib import Path

import pytest

from app.services.backdrops.geometry import MAX_SIDE, SHAPES, layout

CASES = json.loads((Path(__file__).parents[2] / "fixtures" / "backdrop_geometry.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_shared_cases(case):
    got = layout(tuple(case["photo"]), tuple(case["background"]), **case["settings"])
    want = case["layout"]
    assert {k: getattr(got, k) for k in want if not k.startswith("shadow")} == {
        k: v for k, v in want.items() if not k.startswith("shadow")}
    for name in ("shadow_drop", "shadow_blur", "shadow_alpha"):
        assert getattr(got, name) == pytest.approx(want[name], abs=1e-6)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("photo", [(1200, 800), (300, 2400), (6000, 300), (40, 40)])
@pytest.mark.parametrize("padding", [0, 8, 30])
def test_the_photo_is_whole_centred_and_has_its_margin(shape, photo, padding):
    got = layout(photo, (1600, 900), shape=shape, padding=padding, corners=4, shadow="soft")
    assert max(got.width, got.height) <= MAX_SIDE
    margin = padding / 100 * min(got.width, got.height)
    left, top = got.x, got.y
    right, bottom = got.width - got.x - got.photo_width, got.height - got.y - got.photo_height
    assert abs(left - right) <= 1 and abs(top - bottom) <= 1
    assert min(left, top) == pytest.approx(margin, abs=2)  # the tighter side has exactly the margin asked
    assert got.photo_width / got.photo_height == pytest.approx(photo[0] / photo[1], rel=0.03)
    if shape == "auto":
        assert abs(left - top) <= 1  # equal on every side
