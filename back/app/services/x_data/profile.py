"""The profile refresh that rides along free with every ingestion.

Every timeline page carries the author's user object, so every page we
already pay for contains a current profile. The tweet parser
(``x_v2_tweets.py`` in the open edition) surfaces it as ``author_profile``, and this applies it — but
only for items whose author IS the connection, since a reply page carries the
parents' authors too.

``verified_type`` is filled only when it is null: the official X API stays its
source of truth, and the timeline object's version is the weaker one.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from .metric_days import record_followers

logger = logging.getLogger(__name__)


def author_profile_from_item(item: dict) -> Optional[dict]:
    """The item's ``author_profile`` dict, or None when the parser had none."""
    profile = item.get("author_profile")
    return profile if isinstance(profile, dict) else None


def _is_own(item: dict, connection) -> bool:
    author_id = item.get("author_id")
    if author_id and connection.platform_user_id:
        return str(author_id) == str(connection.platform_user_id)
    handle = str(item.get("author_username") or "")
    return bool(
        connection.platform_username
        and handle.lower() == str(connection.platform_username).lower()
    )


def _as_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def apply_timeline_profile(connection, items: list[dict]) -> bool:
    """Write the freshest own-author profile in ``items`` onto ``connection``.

    Returns True when a profile was found and applied. Never clears a field the
    payload does not carry — a missing follower count means "not in this page", not zero.
    """
    profile = None
    for item in items or []:
        if not _is_own(item, connection):
            continue
        candidate = author_profile_from_item(item)
        if candidate:
            profile = candidate
            break
    if not profile:
        return False

    def _set(attr: str, value) -> None:
        if value in (None, "") or getattr(connection, attr, None) == value:
            return
        setattr(connection, attr, value)

    _set("platform_username", profile.get("screen_name"))
    _set("platform_display_name", profile.get("name"))
    _set("platform_avatar_url", profile.get("avatar_url"))
    _set("bio", profile.get("description"))
    followers = _as_int(profile.get("followers_count"))
    following = _as_int(profile.get("friends_count"))
    # The one setter of audience counts (and the day row); an absent value is not
    # passed, so the stored one stays.
    read = {
        key: value
        for key, value in (
            ("count", followers), ("following", following),
            ("posts", _as_int(profile.get("statuses_count"))),
        )
        if value is not None
    }
    if read:
        record_followers(connection, **read)
    if connection.verified_type is None and profile.get("verified_type"):
        connection.verified_type = profile["verified_type"]

    # Stamped whether or not a value MOVED — an unchanged count is still a fresh
    # read — but only when both counts were actually THERE. `_set` skips an
    # absent value, and a page whose author object carried no `friends_count`
    # must not certify a stale 0 as freshly confirmed. The Threads/LinkedIn profile sweep uses the
    # same stamp as its cadence cursor.
    if followers is not None and following is not None:
        connection.profile_refreshed_at = datetime.now(timezone.utc)
    return True
