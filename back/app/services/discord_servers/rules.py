"""What one Discord message may carry, judged before it is scheduled.

Up to 10 files of any mix, each up to 20 MiB (``file_limit_issues``), the whole
request up to 25 MiB (docs: resources/message → Create Message limitations).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.services.networks.base import MB
from app.services.post_delivery_validation import Issue

#: The files of one message together: Discord's 25 MiB request less room for the text and form.
MAX_TOTAL_BYTES = 24 * MB


def collect_discord_media_issues(items: Sequence[Any], *, field: str = "media") -> list[Issue]:
    from app.services.networks.discord import PROVIDER

    cap = PROVIDER.media.max_items_per_part
    issues: list[Issue] = []
    if len(items) > cap:
        issues.append(Issue(field, "too_many_media", f"A Discord message takes up to {cap} files.",
                            fields={"platform": "discord", "max_items": cap}))
    if sum(getattr(item, "file_size", None) or 0 for item in items) > MAX_TOTAL_BYTES:
        issues.append(Issue(field, "media_total_too_large",
                            f"A Discord message takes up to {MAX_TOTAL_BYTES // MB} MB of files in total.",
                            fields={"platform": "discord", "max_bytes": MAX_TOTAL_BYTES}))
    return issues
