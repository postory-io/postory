"""Short-lived, immutable human approval proposals in Redis.

The MCP client receives a secret spend token. Two ways a record becomes
spendable, chosen by ``users.mcp_require_browser_approval`` at preflight:

* **browser** (setting on) — the browser receives a different opaque proposal
  ID that is not sufficient to spend or approve anything. Only the normal-login
  API can atomically move pending -> approved/denied;
* **chat** (setting off, the default) — ``mint_chat_approved`` stores the record
  already ``approved`` with ``approved_via: "chat"`` and no proposal ID, so there
  is no approval page to reach. The user's ask, theirs in the chat or in a task
  they scheduled, is the yes;
  ``publish_ops.verify_token`` refuses such a record if the setting is on by the
  time it is spent.

A ``pst_`` API key takes neither (narrowed:
a key with publish permission is the consent, so a script or pipeline never waits):
its record is stored approved with ``approved_via: "api_key"``, whatever the
setting says.

Consumption requires approved and atomically moves to consumed. Legacy records
fail closed. Redis failures always refuse the operation. Keys retain their
original TTL.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.mcp.errors import McpFailure, Unavailable
from app.services.publish.preflight import fingerprint_for  # noqa: F401

logger = logging.getLogger(__name__)
CONFIRM_TTL_SECONDS = 600
#: The preview status of a publish or reply with no approval page: the user's ask is
#: the yes. Was ``needs_chat_yes`` in an AI app.
NOT_REQUIRED = "not_required"
_PREFIX = "mcp:publish:confirm:"
_PROPOSAL_PREFIX = "mcp:publish:proposal:"
#: Per-user index of live proposals, so "what is waiting for me" is one read
#: rather than a keyspace scan. A ZSET scored by expiry: pruned on every read,
#: the whole key TTL'd to the proposal TTL, and entries removed as proposals are
#: decided or spent. It is a CONVENIENCE, never an authority — every id it
#: yields is re-loaded through the owner-checking path before anything about
#: that proposal is shown, so a stale or wrong entry can leak nothing.
_USER_INDEX_PREFIX = "mcp:publish:proposals:user:"
#: What one listing will return. Ten minutes of one agent's minting, bounded.
USER_INDEX_CAP = 50

def _swap_state(key: str, *, expect_raw: Optional[str], from_state: str, to_state: str) -> Optional[str]:
    """Move one record from ``from_state`` to ``to_state``, keeping its TTL and
    every other byte of meaning: the raw record it replaced, or None when the
    record is gone, not in ``from_state``, not ``expect_raw`` (the decision's
    CAS against the exact record the user was shown) or changed concurrently
    (WATCH: of two racing calls exactly one wins).

    Python, not a Lua script: Redis Lua's cjson re-encodes an empty array as
    ``{}``, so a text-only post's ``media_ids: []`` came back an object and
    reopening a decided or spent approval answered 500.
    """
    from redis.exceptions import WatchError

    with _redis().pipeline() as pipe:
        try:
            pipe.watch(key)
            raw = pipe.get(key)
            if not raw:
                return None
            raw = raw.decode() if isinstance(raw, bytes) else raw
            if expect_raw is not None and raw != expect_raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get("state") != from_state:
                return None
            payload["state"] = to_state
            pipe.multi()
            pipe.set(key, json.dumps(payload, separators=(",", ":"), default=str), keepttl=True)
            pipe.execute()
            return raw
        except WatchError:
            return None


def _redis():
    from app.services.task_redis import get_redis
    return get_redis()


def _key(token: str) -> str:
    return f"{_PREFIX}{hashlib.sha256(token.encode()).hexdigest()}"


def _unavailable(exc):
    logger.error("MCP approval store unavailable", exc_info=True)
    raise Unavailable("Postory cannot verify approval right now. Nothing was published.") from exc


def _index_key(user_id) -> str:
    return f"{_USER_INDEX_PREFIX}{user_id}"


def _forget_proposal(payload: Optional[dict]) -> None:
    """Drop a decided or spent proposal from its owner's index. Never raises.

    The index only ever makes a listing cheaper; a failure here costs one stale
    entry, which the next read prunes by score or drops when its re-load comes
    back non-pending. Never a reason to fail a decision that already landed.
    """
    proposal_id = (payload or {}).get("proposal_id")
    user_id = (payload or {}).get("user_id")
    if not proposal_id or not user_id:
        return
    try:
        _redis().zrem(_index_key(user_id), proposal_id)
    except Exception:  # noqa: BLE001
        logger.debug("Could not prune the MCP proposal index", exc_info=True)


def pending_proposal_ids(user_id) -> list[str]:
    """Live proposal ids for one user, soonest expiry first. Prunes as it reads.

    Ids only: everything about a proposal is read afterwards through
    ``load_proposal`` and the owner check, so this never has to be trusted.
    """
    key = _index_key(user_id)
    try:
        client = _redis()
        client.zremrangebyscore(key, "-inf", datetime.now(timezone.utc).timestamp())
        members = client.zrange(key, 0, USER_INDEX_CAP - 1)
    except Exception as exc:
        _unavailable(exc)
    return [value.decode() if isinstance(value, bytes) else value for value in members]


def mint_proposal(payload: dict) -> tuple[str, str]:
    token, proposal_id = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=CONFIRM_TTL_SECONDS)
    record = {
        **payload, "state": "pending", "proposal_id": proposal_id,
        "expires_at": expires_at.isoformat(),
    }
    try:
        # Transaction means no half-created proposal can be approved or spent.
        pipe = _redis().pipeline(transaction=True)
        pipe.set(_key(token), json.dumps(record, separators=(",", ":"), default=str),
                 ex=CONFIRM_TTL_SECONDS, nx=True)
        pipe.set(_PROPOSAL_PREFIX + proposal_id, _key(token), ex=CONFIRM_TTL_SECONDS, nx=True)
        user_id = payload.get("user_id")
        if user_id:
            # Same transaction as the record itself: an indexed proposal that
            # does not exist, or a proposal nothing can find, are both avoided
            # by the two landing together.
            pipe.zadd(_index_key(user_id), {proposal_id: expires_at.timestamp()})
            pipe.expire(_index_key(user_id), CONFIRM_TTL_SECONDS)
        # Only the two SETs decide a collision — ZADD answers 0 for a member it
        # already held, which for a fresh 256-bit id it never does, and EXPIRE
        # answers falsey on a key that has already gone.
        if not all(pipe.execute()[:2]):
            raise RuntimeError("Approval collision")
    except Exception as exc:
        _unavailable(exc)
    return token, proposal_id


#: The marker on a record approved in the agent's chat rather than in Postory.
APPROVED_VIA_CHAT = "chat"
APPROVED_VIA_BROWSER = "browser"
APPROVED_VIA_API_KEY = "api_key"


def by_api_key(caller) -> bool:
    """The call is made with the user's ``pst_`` key (``/api/v1``, or ``/mcp``)."""
    return getattr(caller, "credential", None) == "api_key"


def approval_mode(payload: dict) -> str:
    """``chat``, ``api_key`` or ``browser`` for a consumed record.

    A record without the marker can only have been spent after the normal-login
    decision moved it to ``approved``, so it is a browser approval.
    """
    via = payload.get("approved_via")
    return via if via in (APPROVED_VIA_CHAT, APPROVED_VIA_API_KEY) else APPROVED_VIA_BROWSER


def mint_chat_approved(payload: dict, *, via: str = APPROVED_VIA_CHAT) -> str:
    """A spend token whose record is approved already, bound like any other.

    Same TTL, same content binding and same single-use consume as a browser
    proposal — only the human step moved into the agent's chat.
    """
    token = secrets.token_urlsafe(32)
    record = {
        **payload, "state": "approved", "approved_via": via,
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=CONFIRM_TTL_SECONDS)).isoformat(),
    }
    try:
        stored = _redis().set(_key(token), json.dumps(record, separators=(",", ":"), default=str),
                              ex=CONFIRM_TTL_SECONDS, nx=True)
        if not stored:
            raise RuntimeError("Approval collision")
    except Exception as exc:
        _unavailable(exc)
    return token


def mint(payload: dict) -> str:
    """Compatibility helper; newly minted tokens are always pending."""
    return mint_proposal(payload)[0]


def load_proposal(proposal_id: str) -> Optional[tuple[str, str, dict]]:
    try:
        key = _redis().get(_PROPOSAL_PREFIX + proposal_id)
        if not key:
            return None
        raw = _redis().get(key)
        if not raw:
            return None
        key = key.decode() if isinstance(key, bytes) else key
        raw = raw.decode() if isinstance(raw, bytes) else raw
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("proposal_id") != proposal_id:
            return None
        return key, raw, payload
    except Exception as exc:
        _unavailable(exc)


def decide(loaded: tuple[str, str, dict], *, allow: bool) -> bool:
    key, raw, payload = loaded
    try:
        decided = _swap_state(
            key, expect_raw=raw, from_state="pending", to_state="approved" if allow else "denied",
        ) is not None
    except Exception as exc:
        _unavailable(exc)
    if decided:
        # Nothing is waiting on the user any more, whichever way they answered.
        _forget_proposal(payload)
    return decided


def consume(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    try:
        raw = _swap_state(_key(token), expect_raw=None, from_state="approved", to_state="consumed")
        if not raw:
            return None
        payload = json.loads(raw)
    except Exception as exc:
        _unavailable(exc)
    # Spent: a chat-approved record was never indexed, a browser one was already
    # dropped when it was approved — this is the belt for a record that reaches
    # ``consumed`` by any other route.
    _forget_proposal(payload if isinstance(payload, dict) else None)
    return payload


@contextlib.contextmanager
def given_back(db, token: str, made):
    """Around the write a spent token pays for. A refusal there that wrote nothing (the running cap, the plan, the
    credits, another start winning the race) gives the token back with its time left, so "start it when one is done"
    holds with the same token (call:9660,9662: it answered ``confirmation_expired``). ``made``: what the token's key
    made, or None; a row written keeps the token spent and the same call answers that row."""
    try:
        yield
    except Exception:
        try:
            db.rollback()
            if made() is None:
                _swap_state(_key(token), expect_raw=None, from_state="consumed", to_state="approved")
        except Exception:  # noqa: BLE001 - the refusal is answered either way; the token then stays spent
            logger.warning("A refused start's confirmation was not given back", exc_info=True)
        raise


#: How long one spend may hold its token's turn, and how long a second call waits for it.
SPEND_HOLD_MS, SPEND_WAIT_S = 60_000, 20.0


def one_spend_at_a_time(start):
    """``start(caller, token, …)``, one call per token at a time.

    A card's press and the user's yes in the chat (or a double click) reach the start together: the second, arriving
    between the first one's ``consume`` and its row, was told the price had expired and to ask for a new one, while the
    first was being made. It waits its turn instead and answers the first one's making as a replay.
    A turn not won in :data:`SPEND_WAIT_S` goes on as before: ``consume`` alone decides who spends."""

    @functools.wraps(start)
    def waited(caller, token, *args, **kwargs):
        key, mine = f"{_key(token)}:turn", secrets.token_hex(8)
        until = time.monotonic() + SPEND_WAIT_S
        try:
            held = bool(_redis().set(key, mine, nx=True, px=SPEND_HOLD_MS))
            while not held and time.monotonic() < until:
                time.sleep(0.15)
                held = bool(_redis().set(key, mine, nx=True, px=SPEND_HOLD_MS))
        except Exception as exc:
            _unavailable(exc)
        try:
            return start(caller, token, *args, **kwargs)
        finally:
            if held:
                try:
                    now = _redis().get(key)
                    if (now.decode() if isinstance(now, bytes) else now) == mine:
                        _redis().delete(key)
                except Exception:  # noqa: BLE001 - its time limit ends it
                    logger.debug("Could not end a confirmation's turn", exc_info=True)

    return waited


#: A single-post token carries ``publish`` (an immediate publish — the one
#: post action left with a confirmation; the
#: ``schedule``, ``bulk_drafts`` and ``bulk_deliveries`` kinds went with it).
#: Fetching fresh account data from X (``import_ops.py``). The store itself is
#: kind-agnostic — this is only the name the import handshake mints and checks,
#: so a publish token can never be spent as an import and the other way round.
KIND_IMPORT = "import"
#: One ``answer_replies`` batch (``mcp/reply_publish_ops.py``): N replies to N
#: received replies, approved as ONE decision. The record carries
#: ``spacing_seconds`` and per-item ``offset_seconds`` instead of absolute
#: times, and the token is spendable by ``answer_replies`` only.
KIND_REPLIES = "replies"
#: One AI image (``mcp/image_ops.py``): the prompt, model, tier,
#: destination and the price shown, spendable by ``generate_image`` only.
KIND_IMAGE = "image"
#: One AI video (``mcp/video_ops.py``): the resolved choice, photos,
#: destination and the price shown, spendable by ``generate_video`` only.
KIND_VIDEO = "video"
#: One writing-profile rebuild (``mcp/voice_refresh_ops.py``): the
#: account and the price shown, spendable by ``refresh_voice_profile`` only.
KIND_VOICE = "voice"


def peek(token: Optional[str]) -> Optional[dict]:
    """The stored record, WITHOUT consuming it — so a spend can refuse a token
    of the wrong kind before burning one the user may still need."""
    if not token:
        return None
    try:
        raw = _redis().get(_key(token))
        return json.loads(raw) if raw else None
    except Exception as exc:
        _unavailable(exc)


#: A token whose browser approval has not happened YET, told apart from one that
#: is dead. Both used to fail as ``confirmation_expired``, whose remedy is "call
#: preflight again" — so an agent polling a user who had not clicked yet minted
#: a second approval URL and left the first one live, which is exactly the
#: situation the single-use token exists to prevent. Denied and expired stay
#: merged: for those two the remedy really is a fresh token, and splitting them
#: would tell a caller whether a token it holds was refused or simply aged out.
APPROVAL_PENDING_CODE = "approval_pending"
APPROVAL_PENDING_MESSAGE = (
    "The user has not approved this in the browser yet. Keep this token, tell "
    "the user to approve at the approval_url, then call again."
)


def spend_token(caller, user, token: str, *, kind: str, preview_tool: str) -> dict:
    """Burn a batch token (``answer_replies``) and check it is this caller's,
    for this kind of batch.

    The kind is read BEFORE consuming: a token of another kind handed here is
    refused without being burnt, so the user's approval for that one still
    works. Then a token still waiting on the browser is ``approval_pending``,
    not dead — "call the preview again" would mint a second approval URL for a
    user who is still looking at the first one.
    """
    peeked = peek(token)
    if peeked is not None and peeked.get("kind") != kind:
        raise McpFailure(
            f"That token is not a batch token for this tool. Call {preview_tool} "
            "for the batch, or use the tool the token came from.",
            code="confirmation_mismatch", message_id="batch_token_kind",
        )
    if peeked is not None and peeked.get("state") == "pending":
        raise McpFailure(APPROVAL_PENDING_MESSAGE, code=APPROVAL_PENDING_CODE)
    payload = consume(token)
    if payload is None:
        raise McpFailure(
            f"This batch token is expired, already used, or not approved yet. Call "
            f"{preview_tool} again.",
            code="confirmation_expired", message_id="batch_token_expired",
        )
    expected = {
        "user_id": str(user.id),
        "grant_id": str(caller.grant_id) if caller.grant_id else None,
        "kind": kind,
        "grant_token_version": user.token_version or 0,
    }
    if any(payload.get(key) != value for key, value in expected.items()):
        raise McpFailure(
            f"That token was issued for a different batch. Call {preview_tool}.",
            code="confirmation_mismatch", message_id="batch_token_mismatch",
        )
    return payload
