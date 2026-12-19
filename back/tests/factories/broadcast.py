"""Payload builder for admin-composed broadcast letters.

Exempt from the ``make_x(db, ...)`` factory contract: a letter is a plain dict
posted to the staff API or handed to ``render_preview`` — there is no
row to write, so there is no session to take.

The defaults are deliberately fixed (not ``uuid4``-suffixed): the render tests
assert on the exact rendered strings. Pass ``**overrides`` for the fields a test
actually cares about; anything unique belongs in the override, not the default.
"""

from __future__ import annotations

from typing import Any

#: Every field ``EmailTemplateBase`` accepts, with a valid default for each, so
#: ``letter()`` alone is a complete, schema-valid create payload.
_LETTER: dict[str, Any] = {
    "name": "Threads launch",
    "subject": "We shipped Threads support",
    "preheader": "Three platforms, one composer.",
    "icon": "rocket",
    "brand_tone": "default",
    "kicker": "New",
    "title": "Threads is live",
    "body_html": "<p>Schedule to <strong>Threads</strong> now.</p>",
    "include_greeting": True,
    "cta_label": "Connect Threads",
    "cta_path": "/app/connections",
}


def letter(**overrides: Any) -> dict[str, Any]:
    """A complete admin broadcast letter payload.

    ``letter()`` is valid for the staff API as-is;
    ``render_preview``/``build_context`` read the same keys and ignore ``name``.
    """
    return {**_LETTER, **overrides}
