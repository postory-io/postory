"""Bluesky reply and quote gates: the threadgate and postgate records of a root post.

A gate is its own record whose rkey must equal the post's rkey, in the same
repo (lexicons ``app.bsky.feed.threadgate`` / ``app.bsky.feed.postgate``:
https://github.com/bluesky-social/atproto/tree/main/packages/api/lexicons/app/bsky/feed).
So the publisher mints the post's rkey itself (a TID, below) and writes the
post and its gates in one ``com.atproto.repo.applyWrites``
(https://github.com/bluesky-social/atproto/blob/main/lexicons/com/atproto/repo/applyWrites.json):
a post never goes live with open replies when a gate was asked for.

A threadgate belongs to a thread's root only, so a first part that replies to
someone else's post carries none; a postgate (quotes) may sit on any post.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping
from typing import Any

POST = "app.bsky.feed.post"
THREADGATE = "app.bsky.feed.threadgate"
POSTGATE = "app.bsky.feed.postgate"
_RULES = {
    "mention": f"{THREADGATE}#mentionRule",
    "follower": f"{THREADGATE}#followerRule",
    "following": f"{THREADGATE}#followingRule",
}
# https://atproto.com/specs/tid — base32-sortable, 13 characters.
_TID_ALPHABET = "234567abcdefghijklmnopqrstuvwxyz"


def new_tid(now_us: int | None = None, clock_id: int | None = None) -> str:
    """A record key in TID form: top bit 0, 53 bits of microseconds, 10 bits of clock id."""
    micros = time.time_ns() // 1000 if now_us is None else now_us
    clock = secrets.randbelow(1024) if clock_id is None else clock_id
    value = ((micros & ((1 << 53) - 1)) << 10) | (clock & 0x3FF)
    out = []
    for _ in range(13):
        out.append(_TID_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(out))


def gate_records(
    settings: Mapping[str, Any] | None, *, post_uri: str, created_at: str, is_root: bool,
) -> list[tuple[str, dict]]:
    """``[(collection, record)]`` the settings ask for beside the post (empty: none).

    ``settings`` holds ``BlueskySettings`` fields. ``is_root``: the post starts
    its own thread (not a reply), the only place a threadgate is valid.
    """
    settings = settings or {}
    out: list[tuple[str, dict]] = []
    gate = settings.get("reply_gate") or "everyone"
    if is_root and gate != "everyone":
        rules = (settings.get("reply_allow") or []) if gate == "custom" else []
        out.append((THREADGATE, {
            "$type": THREADGATE,
            "post": post_uri,
            # An empty list = nobody may reply (the lexicon's own meaning).
            "allow": [{"$type": _RULES[name]} for name in rules if name in _RULES],
            "createdAt": created_at,
        }))
    if settings.get("allow_quotes") is False:
        out.append((POSTGATE, {
            "$type": POSTGATE,
            "post": post_uri,
            "embeddingRules": [{"$type": f"{POSTGATE}#disableRule"}],
            "createdAt": created_at,
        }))
    return out


def apply_writes_body(
    did: str, post_record: dict, settings: Mapping[str, Any] | None, *, is_root: bool, rkey: str,
) -> dict | None:
    """The ``applyWrites`` input for the post (under ``rkey``) plus its gates, or None when no gate applies."""
    post_uri = f"at://{did}/{POST}/{rkey}"
    gates = gate_records(settings, post_uri=post_uri, created_at=post_record["createdAt"], is_root=is_root)
    if not gates:
        return None
    create = "com.atproto.repo.applyWrites#create"
    return {
        "repo": did,
        "writes": [
            {"$type": create, "collection": POST, "rkey": rkey, "value": post_record},
            *({"$type": create, "collection": coll, "rkey": rkey, "value": rec} for coll, rec in gates),
        ],
    }
