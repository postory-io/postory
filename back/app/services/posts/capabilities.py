"""Save-time check of a draft's parts against its accounts' networks.

A post of several parts may be saved for accounts of mixed networks (X and
LinkedIn): an account on the network that posts one part (``thread_mode``
``none``) with no version of its own goes out with part 1 alone
(``post_variants.effective_post_parts``; was:
held it until it had its own one-part version). What save refuses, as 400
``multipart_unsupported`` (``threads_util``), is a copy that can never go out:

* an account's own version of several parts on a network that posts one;
* several shared parts when no account of the post takes parts (a
  LinkedIn-only post), while some account still uses the shared copy.

The first comment's rule is ``comment.py``'s.
"""

from __future__ import annotations

from typing import Any, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection


def _own_part_count(entry: Mapping[str, Any] | None) -> int | None:
    """How many parts an account's own version has; None when it has none."""
    from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY

    entry = entry or {}
    parts = entry.get(PARTS_OVERRIDE_KEY)
    if isinstance(parts, list) and parts:
        return len(parts)
    if isinstance(entry.get(CONTENT_OVERRIDE_KEY), str):  # ``""`` too: an own blank caption
        return 1
    return None


def check_multipart_targets(db: Session, post: Any, user_id: UUID, canonical_count: int) -> None:
    """400 ``multipart_unsupported`` when a part count the draft holds can never
    go to an account of it (module docstring). ``canonical_count``: the shared
    parts as they are being saved."""
    from app.services.post_variants import draft_target_ids
    from app.services.threads_util import can_thread, multipart_http_error

    ids = draft_target_ids(post)
    if not ids:
        return
    connections = {
        str(c.id): c
        for c in db.query(SocialConnection)
        .filter(SocialConnection.user_id == user_id, SocialConnection.id.in_([UUID(i) for i in ids]))
        .all()
    }
    targets = [connections[i] for i in ids if i in connections]
    settings: Mapping[str, Any] = getattr(post, "per_connection_settings", None) or {}
    inheriting = []
    for connection in targets:
        own = _own_part_count(settings.get(str(connection.id)))
        if own is None:
            inheriting.append(connection)
        elif own > 1 and not can_thread(connection.platform):
            raise multipart_http_error(connection)
    if canonical_count > 1 and inheriting and not any(can_thread(c.platform) for c in targets):
        raise multipart_http_error(inheriting[0])
