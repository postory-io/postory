"""The product palette, for what cannot read ``front/src/app/globals.css``.

Letters, the unsubscribe page, MCP cards, share-card images and
the report PDFs all paint with these values; none of them may carry a colour
literal of its own.
``theme_palette.json`` is generated from globals.css — the one place a colour
is set — by ``node scripts/gen-theme-palette.mjs`` (run in ``front/``);
``front/src/lib/theme/palette.test.ts`` fails while it is stale.

Keys are the globals.css token names without ``--``, ``-`` read as ``_``
(``spot``, ``ink``, ``foreground_secondary``…), so a template can write
``theme.foreground_secondary``; ``DARK`` is the ``.dark`` scheme with what it
inherits from ``:root`` filled in. ``SHAPE`` holds the non-colour tokens
:root sets that a copy mirrors (``weight_display``, ``radius``), verbatim.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

_DATA = json.loads(Path(__file__).with_name("theme_palette.json").read_text(encoding="utf-8"))

LIGHT: dict[str, str] = {k.replace("-", "_"): v for k, v in _DATA["light"].items()}
DARK: dict[str, str] = {k.replace("-", "_"): v for k, v in _DATA["dark"].items()}
SHAPE: dict[str, str] = {k.replace("-", "_"): v for k, v in _DATA["shape"].items()}

# The logo PNG (the P in --spot-text) the report share cards draw, a byte copy of the front's
# public/postory.png that letters load; both rendered from the same logo.
LOGO_PNG = Path(__file__).with_name("assets") / "postory.png"
# /public files are cached immutable for a year: a letter names the logo by its content, so a
# re-rendered logo reaches inboxes under a new URL. The one place letters take the logo URL from.
LOGO_URL_PATH = f"/postory.png?v={hashlib.sha256(LOGO_PNG.read_bytes()).hexdigest()[:8]}"


def rgb(hex_colour: str) -> tuple[int, int, int]:
    """``#rrggbb`` → ``(r, g, b)``, for image code (PIL) that takes a tuple."""
    value = hex_colour.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def tint(hex_colour: str, alpha: float, base: str | None = None) -> str:
    """``hex_colour`` at ``alpha`` laid over ``base`` (the light ``card``), as ``#rrggbb``.

    The flat twin of the front's ``bg-spot/20``: print and mail clients that
    read neither ``color-mix`` nor alpha get the same tint as an opaque colour.
    """
    top, under = rgb(hex_colour), rgb(base or LIGHT["card"])
    mixed = (round(t * alpha + u * (1 - alpha)) for t, u in zip(top, under))
    return "#{:02x}{:02x}{:02x}".format(*mixed)
