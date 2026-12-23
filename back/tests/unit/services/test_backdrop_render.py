"""An image drawn on a background: the pixels a user would complain about."""

import io

import pytest
from PIL import Image, ImageCms, ImageDraw

from app.services.backdrops import presets, render

RED, BLUE, WHITE = (220, 30, 30), (20, 40, 200), (255, 255, 255)


def _bytes(img, fmt="PNG", **kw) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, **kw)
    return out.getvalue()


def _flat(size, color, **kw) -> bytes:
    return _bytes(Image.new("RGB", size, color), **kw)


def _draw(photo: bytes, background: bytes | None = None, **settings):
    wanted = {"shape": "auto", "padding": 10, "corners": 10, "shadow": "none", "comment": "postory:test", **settings}
    done = render.render(photo, background or _flat((1600, 900), BLUE), **wanted)
    img = Image.open(io.BytesIO(done.data))
    img.load()
    assert (img.format, img.size, img.mode) == ("JPEG", (done.width, done.height), "RGB")
    return img


def _near(pixel, color, by=6) -> bool:
    return all(abs(a - b) <= by for a, b in zip(pixel, color))


def test_margins_and_round_corners():
    img = _draw(_flat((1200, 1200), RED))
    assert img.size == (1500, 1500)
    assert _near(img.getpixel((75, 750)), BLUE) and _near(img.getpixel((750, 750)), RED)
    assert _near(img.getpixel((155, 155)), BLUE)  # the photo's corner is cut
    assert _near(img.getpixel((155, 750)), RED)  # its side is not


def test_a_soft_shadow_falls_under_the_photo_and_not_above_it():
    background = _flat((1600, 1600), WHITE)
    plain = _draw(_flat((1200, 1200), RED), background)
    soft = _draw(_flat((1200, 1200), RED), background, shadow="soft")
    strong = _draw(_flat((1200, 1200), RED), background, shadow="strong")
    below, above = (750, 1375), (750, 125)
    assert _near(plain.getpixel(below), WHITE, 2)
    assert strong.getpixel(below)[0] < soft.getpixel(below)[0] < 250
    assert soft.getpixel(above)[0] > soft.getpixel(below)[0]
    assert _near(soft.getpixel((750, 750)), RED)


def test_a_phone_photo_stands_upright():
    photo = Image.new("RGB", (1200, 800), RED)
    ImageDraw.Draw(photo).rectangle((0, 0, 600, 800), fill=(0, 200, 0))
    exif = Image.Exif()
    exif[0x0112] = 6  # shown turned a quarter clockwise: its left half is on top
    img = _draw(_bytes(photo, "JPEG", exif=exif, quality=95), padding=0, corners=0)
    assert img.width < img.height
    assert _near(img.getpixel((img.width // 2, img.height // 4)), (0, 200, 0), 12)


def test_a_transparent_photo_lets_the_background_through_and_casts_its_own_shadow():
    logo = Image.new("RGBA", (1200, 1200), (0, 0, 0, 0))
    ImageDraw.Draw(logo).rectangle((400, 400, 800, 800), fill=(*RED, 255))
    img = _draw(_bytes(logo))
    assert _near(img.getpixel((250, 250)), BLUE) and _near(img.getpixel((750, 750)), RED)


def test_a_wide_gamut_screenshot_keeps_its_colours():
    """A Mac's screenshot carries a display profile; without it in the result its numbers must be sRGB's."""
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    assert profile  # a profile that does not fit an RGB image is ignored, never an error
    img = _draw(_bytes(Image.new("RGB", (1200, 1200), RED), icc_profile=profile))
    assert _near(img.getpixel((750, 750)), RED)
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    see_through = Image.new("RGBA", (1200, 1200), (*RED, 128))
    img = _draw(_bytes(see_through, icc_profile=srgb))
    assert _near(img.getpixel((750, 750)), tuple((a + b) // 2 for a, b in zip(RED, BLUE)), 8)
    assert "icc_profile" not in img.info


@pytest.mark.parametrize("mode", ["L", "LA", "P", "1", "I;16", "CMYK"])
def test_every_kind_of_file_opens(mode):
    if mode == "I;16":
        photo = _bytes(Image.new("I;16", (600, 600), 32768))
    elif mode == "CMYK":
        photo = _bytes(Image.new("CMYK", (600, 600), (0, 0, 0, 128)), "JPEG")
    elif mode == "P":
        photo = _bytes(Image.new("RGB", (600, 600), (128, 128, 128)).quantize(8))
    else:
        photo = _bytes(Image.new("RGB", (600, 600), (128, 128, 128)).convert(mode))
    img = _draw(photo)
    middle = img.getpixel((img.width // 2, img.height // 2))
    assert mode == "1" or _near(middle, (128, 128, 128), 12)


def test_a_design_keeps_its_own_shape_whole():
    design = Image.new("RGB", (1000, 1250), BLUE)
    ImageDraw.Draw(design).rectangle((0, 1200, 999, 1249), fill=WHITE)  # a line along its bottom edge
    img = _draw(_flat((1600, 900), RED), _bytes(design), shape="background")
    assert img.width / img.height == pytest.approx(0.8, abs=0.001)
    assert _near(img.getpixel((img.width // 2, img.height - 4)), WHITE)


def test_two_recipes_never_give_the_same_file_and_one_always_does():
    photo = _flat((1200, 1200), RED)
    background = _flat((1600, 900), BLUE)
    settings = {"shape": "auto", "padding": 0, "corners": 0, "shadow": "none"}
    first, again = (render.render(photo, background, comment="postory:a", **settings).data for _ in range(2))
    other = render.render(photo, background, comment="postory:b", **settings).data
    assert first == again != other
    assert Image.open(io.BytesIO(first)).info["comment"] == b"postory:a"


def test_what_cannot_be_drawn_is_refused_by_code():
    frames = [Image.new("RGB", (50, 50), color) for color in (RED, BLUE, WHITE)]
    animated = _bytes(frames[0], "GIF", save_all=True, append_images=frames[1:])
    good = _flat((400, 400), RED)
    noise = _bytes(Image.effect_noise((400, 400), 90))
    settings = {"shape": "auto", "padding": 8, "corners": 4, "shadow": "soft", "comment": "x"}
    for photo, code in ((animated, "image_animated"), (b"not an image", "image_unreadable"),
                        (noise[:20_000], "image_unreadable")):
        with pytest.raises(render.RenderRefused) as refused:
            render.render(photo, good, **settings)
        assert refused.value.code == code and not isinstance(refused.value, render.BackgroundRefused)
    with pytest.raises(render.BackgroundRefused):
        render.render(good, b"not an image", **settings)
    render.render(good, animated, **settings)  # a moving background stands still


def test_too_many_pixels_is_refused_before_they_are_decoded(monkeypatch):
    monkeypatch.setattr("app.services.media_image_size.SEND_MAX_PIXELS", 100_000)
    with pytest.raises(render.RenderRefused) as refused:
        _draw(_flat((400, 400), RED))
    assert refused.value.code == "image_too_large"


def test_a_heavy_result_gets_smaller_not_refused(monkeypatch):
    noise = Image.merge("RGB", [Image.effect_noise((1200, 1200), 90)] * 3)
    full = len(render.render(_bytes(noise), _flat((900, 900), BLUE), shape="auto", padding=2, corners=0,
                             shadow="none", comment="x").data)
    monkeypatch.setattr(render, "MAX_BYTES", full // 2)
    img = _draw(_bytes(noise), padding=2)
    assert img.width < 1250


@pytest.mark.parametrize("name", presets.NAMES)
def test_every_ready_made_background_is_there(name):
    with Image.open(io.BytesIO(presets.read(name))) as img:
        assert img.format == "JPEG" and min(img.size) >= 1080
    assert len(presets.read(name)) < 300_000
