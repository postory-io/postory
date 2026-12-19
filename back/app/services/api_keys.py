"""API keys: create, list, rotate, revoke and verify ``pst_`` keys.

A key IS an MCP grant (``models/api_key.py``): creating one writes the grant
(kind ``api_key``, ``client_id = "apikey:<key id>"``, no DCR client
row) and the key row in one transaction, so everything a grant carries — the
scope check per call, the per-app pause, revoke cancelling queued deliveries,
``last_used_at``, the audit trail — works for a key with no second code path.

Scopes are chosen the way the consent page chooses them for an AI app: the
"Postory drafts" row (``REQUIRED_SCOPES``) is always granted, the optional rows
are what the user ticked, and a row without its prerequisite is dropped
(``scopes.drop_unmet``).

The key is ``pst_<lookup_id>_<secret>``: a 12-character base32 lookup id, then
a 256-bit ``token_urlsafe`` secret. Only the secret's S is stored, and the
plaintext is returned once, by :func:`create_key` and :func:`rotate_key`.
Plain S (no pepper) is enough for a 256-bit random secret. The secret may
itself contain ``_``, so the key is parsed by position, never by splitting.

Mutations take the request's ``Session`` and commit it themselves, as
``services/mcp_grants`` does (``get_db`` never commits).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.mcp import audit
from app.mcp.scopes import BASE_SCOPE, MCP_SCOPES, REQUIRED_SCOPES, SCOPE_PUBLISH, drop_unmet
from app.models.api_key import ApiKey
from app.models.mcp_oauth import McpOAuthGrant
from app.models.user import BLOCKED_STATUSES, User
from app.services import cloud_copies
from app.services.coded_http_error import API_KEY_LIMIT, API_KEY_STOPPED, CodedHTTPException

KEY_PREFIX = "pst_"
LOOKUP_LENGTH = 12
_LOOKUP_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
#: How long the secret a rotation replaced keeps working.
ROTATION_OVERLAP = timedelta(hours=24)
#: Live keys per user.
MAX_LIVE_KEYS = 10
#: A key's grant kind; every other grant is ``oauth``.
KEY_KIND = "api_key"
#: A key one's own copy of Postory works with (``cloud_copies``): only it opens ``/api/copy``.
COPY_KIND = "copy_key"
KEY_GRANT_KINDS = (KEY_KIND, COPY_KIND)
CLIENT_ID_PREFIX = "apikey:"


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _new_secret() -> tuple[str, str]:
    lookup = "".join(secrets.choice(_LOOKUP_ALPHABET) for _ in range(LOOKUP_LENGTH))
    return lookup, secrets.token_urlsafe(32)


def _plaintext(lookup: str, secret: str) -> str:
    return f"{KEY_PREFIX}{lookup}_{secret}"


def parse_key(raw: str) -> Optional[tuple[str, str]]:
    """``(lookup_id, secret)`` from a presented key, or ``None`` if it is not one."""
    if not isinstance(raw, str) or not raw.startswith(KEY_PREFIX):
        return None
    rest = raw[len(KEY_PREFIX):]
    lookup, sep, secret = rest[:LOOKUP_LENGTH], rest[LOOKUP_LENGTH:LOOKUP_LENGTH + 1], rest[LOOKUP_LENGTH + 1:]
    if sep != "_" or len(lookup) != LOOKUP_LENGTH or not secret:
        return None
    if any(ch not in _LOOKUP_ALPHABET for ch in lookup):
        return None
    return lookup, secret


def key_scopes(requested: list[str]) -> list[str]:
    """The scope list a key's grant stores: the always-on rows plus what was
    ticked, prerequisites enforced. An unknown scope is refused (``ValueError``)."""
    unknown = set(requested) - set(MCP_SCOPES)
    if unknown:
        raise ValueError(f"Unknown scope: {', '.join(sorted(unknown))}")
    return drop_unmet([*REQUIRED_SCOPES, *requested])


def _not_found() -> HTTPException:
    # The same string as a grant the caller cannot see (services/mcp_grants).
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")


def _row(key: ApiKey, grant: McpOAuthGrant, user_version: int, *, cancelled_schedules: int = 0) -> dict:
    now = datetime.now(timezone.utc)
    live = grant.revoked_at is None and (grant.token_version or 0) == user_version
    overlap = key.previous_valid_until
    if overlap is not None and overlap.tzinfo is None:
        overlap = overlap.replace(tzinfo=timezone.utc)
    return {
        "id": str(key.id),
        "grant_id": str(grant.id),
        "name": key.name,
        "kind": grant.kind,
        #: What the list shows of the key: never the secret, only its tail.
        "display": f"{KEY_PREFIX}{key.lookup_id}_…{key.last_four}",
        "scopes": [scope for scope in (grant.scopes or []) if scope in MCP_SCOPES],
        "status": "active" if live else "revoked",
        "paused_at": grant.paused_at,
        "created_at": key.created_at,
        "rotated_at": key.rotated_at,
        #: The replaced secret still works until then (24 h after a rotation).
        "previous_valid_until": overlap if overlap is not None and overlap > now else None,
        "last_used_at": grant.last_used_at,
        "last_used_tool": grant.last_used_tool,
        "cancelled_schedules": cancelled_schedules,
    }


def _live_keys(db: Session, user_id: UUID):
    return (
        db.query(ApiKey, McpOAuthGrant)
        .join(McpOAuthGrant, McpOAuthGrant.id == ApiKey.grant_id)
        .filter(
            ApiKey.user_id == user_id,
            McpOAuthGrant.user_id == user_id,
            McpOAuthGrant.revoked_at.is_(None),
            McpOAuthGrant.kind.in_(KEY_GRANT_KINDS),
        )
    )


def _load_live(db: Session, user: User, key_id: UUID) -> tuple[ApiKey, McpOAuthGrant]:
    found = _live_keys(db, user.id).filter(ApiKey.id == key_id).first()
    if found is None:
        raise _not_found()
    return found


def list_keys(db: Session, user: User) -> list[dict]:
    """The user's live keys, newest first."""
    version = user.token_version or 0
    rows = _live_keys(db, user.id).order_by(ApiKey.created_at.desc(), ApiKey.id).all()
    copies = cloud_copies.about(db, [grant.id for _, grant in rows if grant.kind == COPY_KIND])
    return [{**_row(key, grant, version), "copy_link": copies.get(grant.id)} for key, grant in rows]


def create_key(
    db: Session, user: User, *, name: str, scopes: list[str], kind: str = KEY_KIND,
) -> tuple[dict, str]:
    """A new key and its grant. Returns ``(row, plaintext)``; the plaintext is
    never stored and never shown again. Raises ``ValueError`` on an unknown
    scope or a blank name and 409 at :data:`MAX_LIVE_KEYS` working keys, or at
    the working copy keys one account may hold (``cloud_copies.key_room``)."""
    stored_scopes = key_scopes(scopes)
    clean_name = name.strip()[:80]
    if not clean_name:
        raise ValueError("A key needs a name")
    # The account's keys are counted under its row's lock: two requests at once never both see a free slot.
    version = db.query(User.token_version).filter(User.id == user.id).with_for_update().scalar()
    if (version or 0) != (user.token_version or 0):
        # A sign-out everywhere or a new password landed while this request waited: the session that asked has
        # ended and makes nothing that outlives it.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This session has ended. Sign in again.")
    # A key a sign-out everywhere stopped (its grant's token_version is behind
    # the user's) still shows, as stopped, but no longer takes a slot.
    working = _live_keys(db, user.id).filter(
        func.coalesce(McpOAuthGrant.token_version, 0) == (version or 0)
    )
    if kind == COPY_KIND:
        cloud_copies.key_room(working.filter(McpOAuthGrant.kind == COPY_KIND).count())
    if working.count() >= MAX_LIVE_KEYS:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            f"You already have {MAX_LIVE_KEYS} API keys. Revoke one to create another.",
            code=API_KEY_LIMIT,
            fields={"limit": MAX_LIVE_KEYS},
        )
    key_id = uuid.uuid4()
    grant = McpOAuthGrant(
        id=uuid.uuid4(),
        user_id=user.id,
        client_id=f"{CLIENT_ID_PREFIX}{key_id}",
        kind=kind,
        scopes=stored_scopes,
        token_version=version or 0,
    )
    db.add(grant)
    db.flush()
    lookup, secret = _new_secret()
    key = ApiKey(
        id=key_id,
        user_id=user.id,
        grant_id=grant.id,
        name=clean_name,
        lookup_id=lookup,
        secret_hash=hash_secret(secret),
        last_four=secret[-4:],
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    db.refresh(grant)
    audit.record(
        user_id=user.id, grant_id=grant.id, client_id=grant.client_id,
        tool="api_key.create", tool_class="SETTINGS", status="ok",
        args_summary=audit.summarize(kind=kind, scopes=len(stored_scopes)),
    )
    return _row(key, grant, user.token_version or 0), _plaintext(lookup, secret)


def rotate_key(db: Session, user: User, key_id: UUID) -> tuple[dict, str]:
    """A new secret on the SAME grant and lookup id: the old one keeps working
    for :data:`ROTATION_OVERLAP`, so nothing queued under the grant is lost and a
    script can switch over. A second rotation inside the window ends the first
    one's old secret at once (one previous secret is kept). A key a sign-out
    everywhere or password change stopped is refused (409 ``api_key_stopped``)
    before anything changes: :func:`verify` refuses its grant, so a new secret
    on it could never work."""
    key, grant = _load_live(db, user, key_id)
    if (grant.token_version or 0) != (user.token_version or 0):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This key stopped working when you signed out everywhere or changed your password. Create a new key.",
            code=API_KEY_STOPPED,
        )
    db.refresh(key, with_for_update=True)
    now = datetime.now(timezone.utc)
    _, secret = _new_secret()
    key.previous_secret_hash = key.secret_hash
    key.previous_valid_until = now + ROTATION_OVERLAP
    key.secret_hash = hash_secret(secret)
    key.last_four = secret[-4:]
    key.rotated_at = now
    db.commit()
    audit.record(
        user_id=user.id, grant_id=grant.id, client_id=grant.client_id,
        tool="api_key.rotate", tool_class="SETTINGS", status="ok",
    )
    return _row(key, grant, user.token_version or 0), _plaintext(key.lookup_id, secret)


def update_key_scopes(db: Session, user: User, key_id: UUID, scopes: list[str]) -> dict:
    """Change what a key may do, keeping its secret: effective on its next call
    (:func:`verify` reads the grant every time). Taking publish away cancels the
    posts the key queued, as for a connected app (``mcp_grants.update_grant_scopes``).
    A stopped key is refused like a rotation: nothing on its grant could work."""
    from app.mcp import telemetry_lifecycle
    from app.services.publish.mcp_cancel import cancel_grant_deliveries, notify_cancelled

    key, grant = _load_live(db, user, key_id)
    if (grant.token_version or 0) != (user.token_version or 0):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This key stopped working when you signed out everywhere or changed your password. Create a new key.",
            code=API_KEY_STOPPED,
        )
    wanted = key_scopes(scopes)
    db.refresh(grant, with_for_update=True)
    before = list(grant.scopes or [])
    grant.scopes = wanted
    db.commit()
    cancelled = 0
    if SCOPE_PUBLISH in before and SCOPE_PUBLISH not in wanted:
        result = cancel_grant_deliveries(db, user, grant.id, reason="scope_removed")
        cancelled = result.count
        notify_cancelled(db, grant.id, result.scheduled_ids)
    audit.record(
        user_id=user.id, grant_id=grant.id, client_id=grant.client_id,
        tool="api_key.update_scopes", tool_class="SETTINGS", status="ok",
        args_summary=audit.summarize(
            kind=KEY_KIND, scopes_before=len(before), scopes_after=len(wanted),
            publish=SCOPE_PUBLISH in wanted, cancelled_schedules=cancelled,
        ),
    )
    telemetry_lifecycle.scopes_updated(
        user_id=user.id, client_id=grant.client_id, grant_id=grant.id,
        before=before, after=wanted, cancelled_schedules=cancelled,
    )
    return _row(key, grant, user.token_version or 0, cancelled_schedules=cancelled)


def revoke_key(db: Session, user: User, key_id: UUID) -> dict:
    """Revoke the key's grant — the same transition as disconnecting an AI app
    (``grant_lifecycle.revoke_row``): its queued deliveries are cancelled and
    the next call with the key is refused."""
    from app.mcp.grant_lifecycle import record_revoked, revoke_row

    key, grant = _load_live(db, user, key_id)
    db.refresh(grant, with_for_update=True)
    transition = revoke_row(db, grant, "user")
    db.commit()
    record_revoked(db, transition)
    cancelled = transition["cancelled_schedules"] if transition else 0
    return _row(key, grant, user.token_version or 0, cancelled_schedules=cancelled)


@dataclass(frozen=True)
class KeyCheck:
    """What :func:`verify` found. ``reason`` set = refused (for telemetry only;
    a client always gets one uniform 401). Otherwise the principal's facts."""

    reason: Optional[str] = None
    user_id: Optional[UUID] = None
    grant_id: Optional[UUID] = None
    client_id: Optional[str] = None
    key_id: Optional[UUID] = None
    key_name: Optional[str] = None
    key_kind: Optional[str] = None
    scopes: list[str] = field(default_factory=list)
    is_admin: bool = False
    is_app_reviewer: bool = False
    local_subscriptions: dict = field(default_factory=dict)
    access_paused: bool = False
    grant_paused: bool = False
    grant_last_used_at: Optional[datetime] = None
    email: Optional[str] = None
    plan: Optional[str] = None


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def verify(db: Session, raw: str, *, now: Optional[datetime] = None) -> KeyCheck:
    """Check a presented key against its row, grant and user in one query.

    The secret is compared in constant time against the current hash and, while
    its 24 h overlap lasts, the hash a rotation replaced. A paused key or account
    is NOT refused here — like an OAuth grant, it stays connected and every call
    is refused by the guard (``app_paused`` / ``access_paused``)."""
    parsed = parse_key(raw)
    if parsed is None:
        return KeyCheck(reason="bad_key")
    lookup, secret = parsed
    found = (
        db.query(ApiKey, McpOAuthGrant, User)
        .join(McpOAuthGrant, McpOAuthGrant.id == ApiKey.grant_id)
        .join(User, User.id == ApiKey.user_id)
        .filter(ApiKey.lookup_id == lookup)
        .first()
    )
    presented = hash_secret(secret)
    if found is None:
        # Same work as a hit, so timing does not tell a known lookup id apart.
        hmac.compare_digest(presented, presented)
        return KeyCheck(reason="key_not_found")
    key, grant, user = found
    ids = dict(user_id=user.id, grant_id=grant.id, client_id=grant.client_id)
    now = now or datetime.now(timezone.utc)
    current_ok = hmac.compare_digest(presented, key.secret_hash)
    previous_ok = bool(key.previous_secret_hash) and hmac.compare_digest(
        presented, key.previous_secret_hash or ""
    )
    in_overlap = key.previous_valid_until is not None and _aware(key.previous_valid_until) > now
    if not current_ok and not (previous_ok and in_overlap):
        return KeyCheck(reason="key_rotated_expired" if previous_ok else "key_mismatch", **ids)
    if grant.user_id != user.id or grant.kind not in KEY_GRANT_KINDS:
        return KeyCheck(reason="grant_user_mismatch", **ids)
    if grant.revoked_at is not None:
        return KeyCheck(reason="key_revoked", **ids)
    if (grant.token_version or 0) != (user.token_version or 0):
        return KeyCheck(reason="grant_version_stale", **ids)
    if user.status in BLOCKED_STATUSES:
        return KeyCheck(reason="user_blocked", **ids)
    scopes = [scope for scope in MCP_SCOPES if scope in (grant.scopes or [])]
    if BASE_SCOPE not in scopes:
        return KeyCheck(reason="missing_base_scope", **ids)
    return KeyCheck(
        **ids,
        key_id=key.id,
        key_name=key.name,
        key_kind=grant.kind,
        scopes=scopes,
        is_admin=bool(user.is_admin),
        is_app_reviewer=bool(user.is_app_reviewer),
        local_subscriptions=(user.agent_preferences or {}).get("local_subscriptions") or {},
        access_paused=user.mcp_access_paused_at is not None,
        grant_paused=grant.paused_at is not None,
        grant_last_used_at=grant.last_used_at,
        email=user.email,
        plan=user.plan,
    )
