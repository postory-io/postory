"""Jinja filters a letter uses to print sizes and dates (``render._get_env``).

``library_size`` is the media library's own usage bar
(``front/src/components/media/useMediaLibrary.ts`` ``formatBytes``), so a letter
and the bar show the same number: binary units, one decimal under 10 of the unit
and whole from 10, half rounded up like ``Math.round``, never a trailing ".0" —
"3.4 MB", "150 MB", "1.3 GB", "5 GB", "20 GB". ``letter_date`` prints an ISO timestamp's UTC date as
"December 17, 2026". Both return "" for a missing value, so a template that
guards its sentence on the value never prints "None".
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional, Union

def _round_half_up(value: float, places: int = 0) -> float:
    scale = 10 ** places
    return math.floor(value * scale + 0.5) / scale


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.1f}"


_UNITS = ("B", "KB", "MB", "GB")


def library_size(num_bytes: Optional[Union[int, float]]) -> str:
    """Bytes as the library shows them; "" for None."""
    if num_bytes is None:
        return ""
    value, unit = max(float(num_bytes), 0.0), 0
    while value >= 1024 and unit < len(_UNITS) - 1:
        value /= 1024
        unit += 1
    rounded = _round_half_up(value, 1) if value < 10 and unit > 0 else _round_half_up(value)
    return f"{_number(rounded)} {_UNITS[unit]}"


def letter_date(value: Optional[Union[str, datetime]]) -> str:
    """An ISO timestamp (or datetime) as its UTC date, "December 17, 2026"."""
    if not value:
        return ""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    return f"{moment:%B} {moment.day}, {moment.year}"
