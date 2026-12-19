"""The ``post_label_colors`` extractor: the palette tokens a post label may take.

``models/post_label.LABEL_COLORS`` (picker order) and ``DEFAULT_LABEL_COLOR``.
The front draws a label as ``var(--<token>)``; its cross-stack suite checks each
token against ``globals.css`` through this file.
"""

from __future__ import annotations

from typing import Any

from ._index import AppIndex
from ._resolver import LiteralResolver


def post_label_colors(index: AppIndex, resolver: LiteralResolver) -> dict[str, Any]:
    from app.models.post_label import DEFAULT_LABEL_COLOR, LABEL_COLORS

    return {"colors": list(LABEL_COLORS), "default": DEFAULT_LABEL_COLOR}
