"""The interface languages, and the few lines the server itself says in them.

The site and the app carry their own text (``front/src/locales``). Here are only the sentences
the server builds for the screen: what a network refuses (``services/networks/capability_copy``)
and what a post-assistant action changed (``services/assistant_action_reply``). ``<code>.json``
holds one language's lines by key; every file has the same keys (``tests/test_user_locale.py``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, get_args

#: The languages the site and the app are shown in: the front's ``lib/i18n/config.ts`` LOCALES.
InterfaceLocale = Literal[
    "en", "es", "de", "fr", "it", "pt", "nl", "pl", "cs", "uk", "ru", "tr", "he", "ar", "id", "vi", "th", "zh", "ja", "ko",
]
INTERFACE_LOCALES: tuple[str, ...] = get_args(InterfaceLocale)

#: ``{locale: {key: line}}``.
SERVER_LINES: dict[str, dict[str, str]] = {
    path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(Path(__file__).parent.glob("*.json"))
}


def in_every_locale(key: str) -> dict[str, str]:
    """One line in each language, the interface's order."""
    return {code: SERVER_LINES[code][key] for code in INTERFACE_LOCALES if code in SERVER_LINES}
