"""The upload card's credential: the draft parts of one request, one hour, three verbs.

The ``media_upload`` card is the one card that talks to Postory over the
network (``POST``/``GET``/``DELETE /api/mcp/uploads``). It must never hold the
OAuth bearer of the connection — a card runs next to third-party text, and
that token is the whole connection. So the card gets this instead:

* opaque (``secrets.token_urlsafe(32)``), stored in Redis **hashed** (sha256 —
  the same rule as the OAuth codes in ``oauth_store``), 60 minutes;
* bound to the user, the post, the part, and the MCP grant and client that
  called the tool;
* good only for: upload one file to its targets, list their media, delete a
  media row on one of them — or, minted with no draft (``library``), save
  files to the user's media library and list those it saved. Every use re-checks everything a tool call would
  (``upload_card_ops.authorize``) — the token says who and where, never that
  it is still allowed.

**One card per request**. A model that makes several drafts in
one request calls ``attach_media_from_chat`` once per draft, often in
parallel; one card each made the user upload the same image several times.
(One post for X, Threads and Bluesky is one draft, one call
and one card of its own.) So the call that needs a card first claims a short holder for its user, grant
and PART (:func:`claim`, ``SET NX``, :data:`HOLD_SECONDS`) naming a fresh card
id and its own draft. A call of the same user and grant for the same part
number inside that window, for ANOTHER post, opens no card: it adds its draft
part to the card's target set (``mcp:upload_targets:<card>``, a sorted set,
same TTL as the token) and the model is told the other call's card covers it.
Part 1 and part 2 of a request's threads are two cards — a thread's parts
take different images (one window per user and grant put a part-2
image on part 1). The same post and part again (a model's retry) reuses the
card and adds nothing; a card holds at most :data:`MAX_TARGETS` drafts, and a
call past that shows its own. The token,
minted when the winner's result goes out, names the card id, so every use
reads the targets fresh (:func:`extra_targets`). The set is written only by a
tool call that passed the drafts gates for that post — never by the card.

Minted by the card's payload builder (``widgets/payloads_media_upload``), on
the way out of a successful ``attach_media_from_chat`` call — never by the tool
body — so it exists only in the result ``_meta`` the host hands to the card:
not in ``content``, not in the call log (which stores the tool's own dict), not
in the audit row (which summarises the call's arguments). It is never logged.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from typing import Optional

logger = logging.getLogger(__name__)

#: How long the card can upload after the call that opened it.
TOKEN_TTL_SECONDS = 3600

#: How long after an attach call (the last one to join, too) another draft
#: of the same user and grant joins its card instead of opening one.
HOLD_SECONDS = 20

#: The most drafts one card covers (its own included): one upload runs the
#: attach once per draft.
MAX_TARGETS = 10

_PREFIX = "mcp:upload:"
_HOLDER = "mcp:upload_card:"
_TARGETS = "mcp:upload_targets:"
_FILES = "mcp:upload_files:"
_SAVED = "mcp:upload_saved:"
#: grant → the library files its cards just took, for the model's next read (:func:`just_added`).
_ADDED = "mcp:upload_added:"
_ADDED_SECONDS = 3600
#: The most of them one read names: a card takes a whole thread's pictures at once (12).
_ADDED_NAMED = 50


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _key(token: str) -> str:
    return _PREFIX + hashlib.sha256(token.encode()).hexdigest()


def mint(*, user_id, grant_id, client_id: Optional[str], post_id=None, part: int = 1,
         card_id: Optional[str] = None, library: bool = False, folder: Optional[str] = None) -> str:
    """A fresh token for this caller and draft part (and, with ``card_id``,
    the drafts that joined that card) — or, with ``library``, for the user's
    media library (``folder``: where in it). Raises if Redis refuses — the builder
    then shows the card's own "unavailable" state."""
    token = secrets.token_urlsafe(32)
    record = {
        "user_id": str(user_id),
        "grant_id": str(grant_id) if grant_id else None,
        "client_id": client_id,
        "post_id": str(post_id) if post_id else None,
        "part": int(part),
    }
    if library:
        record.update(library=True, folder=folder)
        card_id = secrets.token_hex(12)  # what this card saved is kept under it
    if card_id:
        record["card_id"] = card_id
    stored = _redis().set(_key(token), json.dumps(record), ex=TOKEN_TTL_SECONDS, nx=True)
    if not stored:
        raise RuntimeError("MCP upload token was not stored")
    return token


def load(token: Optional[str]) -> Optional[dict]:
    """The record a token was minted for, or None (unknown, expired, junk).

    Redis errors propagate: the caller answers ``temporarily_unavailable``,
    never "expired", so the card does not tell the user to start over for an
    outage.
    """
    if not token or len(token) > 200:
        return None
    raw = _redis().get(_key(token))
    if not raw:
        return None
    try:
        record = json.loads(raw if isinstance(raw, str) else raw.decode())
    except (ValueError, UnicodeDecodeError):
        return None
    return record if isinstance(record, dict) else None


# --------------------------------------------------------------------------- #
# One card per request (module docstring)
# --------------------------------------------------------------------------- #
def _holder_key(user_id, grant_id, part: int) -> str:
    return f"{_HOLDER}{user_id}:{grant_id}:{int(part)}"


def target_key(post_id, part: int) -> str:
    """A draft part as the target set stores it."""
    return f"{post_id}:{int(part)}"


def _read_json(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        value = json.loads(raw if isinstance(raw, str) else raw.decode())
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def claim(*, user_id, grant_id, post_id, part: int) -> Optional[dict]:
    """Open the card for this draft part, or join the one already open.

    Returns None when THIS call shows the card (it holds its part's window,
    or the card it would join is full), else the holder it joined:
    ``{"card": id, "post": post id, "part": n}`` — the caller answers with no
    card. Atomic against parallel calls: the claim is ``SET NX``, the join a
    sorted-set ``ZADD NX`` with the count read in the same transaction (one
    member per draft part, however often it is called; the one that passes
    :data:`MAX_TARGETS` takes itself out). Raises if Redis fails; the caller
    then shows its own card.
    """
    if grant_id is None:
        return None
    client = _redis()
    holder = _holder_key(user_id, grant_id, part)
    mine = {"card": secrets.token_hex(12), "post": str(post_id), "part": int(part)}
    member = target_key(post_id, part)
    for _attempt in range(2):
        if client.set(holder, json.dumps(mine), ex=HOLD_SECONDS, nx=True):
            return None
        held = _read_json(client.get(holder))
        if held is None or not held.get("card"):
            continue  # it expired between the two calls: claim again
        if held.get("post") == str(post_id) and held.get("part") == int(part):
            return held  # a retry reuses the card
        if not _join(client, str(held["card"]), member):
            return None  # the card is full: this draft shows its own
        client.expire(holder, HOLD_SECONDS)
        return held
    return None


def _join(client, card_id: str, member: str) -> bool:
    """Add one draft part to a card's target set; False when the card is
    full (:data:`MAX_TARGETS`, its own draft included) and it is not already
    a member."""
    targets = _TARGETS + card_id
    pipe = client.pipeline(transaction=True)
    pipe.zadd(targets, {member: time.time()}, nx=True)
    pipe.zcard(targets)
    pipe.expire(targets, TOKEN_TTL_SECONDS)
    added, count, *_ = pipe.execute()
    if count + 1 > MAX_TARGETS:
        if added:
            client.zrem(targets, member)
        return client.zscore(targets, member) is not None
    return True


def own_card(*, user_id, grant_id, post_id, part: int) -> Optional[dict]:
    """The holder this draft part claimed (``{"card", "post", "part"}``), or
    None when another call holds the window or none is open."""
    if grant_id is None:
        return None
    held = _read_json(_redis().get(_holder_key(user_id, grant_id, part)))
    if held and held.get("post") == str(post_id) and held.get("part") == int(part) and held.get("card"):
        return held
    return None


def held_card(*, user_id, grant_id, post_id, part: int) -> Optional[str]:
    """The card id this draft part holds the window for, or None — read by
    the payload builder right after the winning call, to bind its token."""
    held = own_card(user_id=user_id, grant_id=grant_id, post_id=post_id, part=part)
    return str(held["card"]) if held else None


def extra_targets(card_id: Optional[str]) -> list[tuple[str, int]]:
    """The draft parts that joined this card, in join order. Redis errors
    propagate (the caller answers ``temporarily_unavailable``)."""
    if not card_id:
        return []
    out = []
    for member in _redis().zrange(_TARGETS + str(card_id), 0, -1):
        text = member if isinstance(member, str) else member.decode()
        post_id, _, part = text.rpartition(":")
        if post_id and part.isdigit():
            out.append((post_id, int(part)))
    return out


def remember_saved(card_id: Optional[str], asset_id: str) -> None:
    """One library file a card saved, in order. Never raises: a miss only means
    a reopened card does not list it."""
    if not card_id:
        return
    try:
        client = _redis()
        client.zadd(_SAVED + card_id, {asset_id: time.time()}, nx=True)
        client.expire(_SAVED + card_id, TOKEN_TTL_SECONDS)
    except Exception:  # noqa: BLE001 — the file is stored either way
        logger.warning("upload card: could not record a saved file", exc_info=True)


def saved_files(card_id: Optional[str]) -> list[str]:
    """The library files this card saved, oldest first. Never raises."""
    if not card_id:
        return []
    try:
        found = _redis().zrange(_SAVED + card_id, 0, -1)
    except Exception:  # noqa: BLE001
        logger.warning("upload card: could not read the saved files", exc_info=True)
        return []
    return [m if isinstance(m, str) else m.decode() for m in found]


def remember_added(grant_id, asset_id: str, file_name: Optional[str]) -> None:
    """One file a library card of this connection took, under the user's own name for it. Never raises."""
    try:
        client = _redis()
        client.hset(_ADDED + str(grant_id), asset_id, json.dumps([time.time(), file_name or ""]))
        client.expire(_ADDED + str(grant_id), _ADDED_SECONDS)
    except Exception:  # noqa: BLE001 — the file is stored either way
        logger.warning("upload card: could not record an added file", exc_info=True)


def just_added(grant_id) -> list[tuple[str, str]]:
    """``(asset id, the user's file name)`` of what this connection's library cards took within the hour, newest
    first. claude.ai tells its model nothing a card says (live 2026-12-12), so ``list_media_library`` does. A file
    already in the library keeps its old place and name there, so the listing alone does not show it. Never raises."""
    if not grant_id:
        return []
    try:
        found = _redis().hgetall(_ADDED + str(grant_id))
        rows = [(k if isinstance(k, str) else k.decode(), json.loads(v)) for k, v in found.items()]
    except Exception:  # noqa: BLE001
        logger.warning("upload card: could not read the added files", exc_info=True)
        return []
    oldest = time.time() - _ADDED_SECONDS
    return [(key, name) for key, (at, name) in sorted(rows, key=lambda r: -r[1][0]) if at >= oldest][:_ADDED_NAMED]


# --------------------------------------------------------------------------- #
# Which rows one upload made, so Remove takes the file off every target
# --------------------------------------------------------------------------- #
def remember_upload(card_id: str, sha256: Optional[str], members: dict) -> Optional[str]:
    """Record that these rows (``{target_key: media_id}``) hold the same
    bytes; returns the group's id. Same bytes again merge into one group.
    Never raises: a miss only means Remove takes the one row it was given."""
    if not card_id or not sha256 or not members:
        return None
    try:
        client = _redis()
        key = _FILES + card_id
        group = _read_json(client.hget(key, f"s:{sha256}")) or {}
        group_id = str(group.get("id") or secrets.token_hex(8))
        rows = {**(group.get("rows") if isinstance(group.get("rows"), dict) else {}), **members}
        pipe = client.pipeline(transaction=True)
        pipe.hset(key, f"s:{sha256}", json.dumps({"id": group_id, "rows": rows}))
        for media_id in members.values():
            pipe.hset(key, f"m:{media_id}", sha256)
        pipe.expire(key, TOKEN_TTL_SECONDS)
        pipe.execute()
        return group_id
    except Exception:  # noqa: BLE001 — the files are stored either way
        logger.warning("upload card: could not record an upload group", exc_info=True)
        return None


def upload_groups(card_id: Optional[str]) -> dict[str, tuple[str, dict]]:
    """``media_id → (group id, {target_key: media_id})`` for this card.
    Never raises: a Redis error is no groups (each row stands alone)."""
    if not card_id:
        return {}
    try:
        stored = _redis().hgetall(_FILES + card_id) or {}
    except Exception:  # noqa: BLE001
        logger.warning("upload card: could not read upload groups", exc_info=True)
        return {}
    out: dict[str, tuple[str, dict]] = {}
    for field, value in stored.items():
        field = field if isinstance(field, str) else field.decode()
        if not field.startswith("m:"):
            continue
        sha = value if isinstance(value, str) else value.decode()
        group = _read_json(stored.get(f"s:{sha}") or stored.get(f"s:{sha}".encode()))
        if group and isinstance(group.get("rows"), dict):
            out[field[2:]] = (str(group.get("id")), dict(group["rows"]))
    return out
