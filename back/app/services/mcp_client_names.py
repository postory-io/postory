"""Which AI app is behind a row: grant id → the DCR client's own ``client_name``.

The name lives on the client registration (``mcp_oauth_clients.client_data``),
not on the grant, and clients are swept independently of grants — so a missing
name is normal and reads as "an AI app" in the UI, never as a name we invented.

A ``pst_`` key is a grant too (``models/api_key.py``) with no client row, so a
post, call or activity row made with a key is never shown as an anonymous AI
app. What a grant is resolves to a :class:`ClientIdentity`: ``kind`` (``ai_app``
| ``api_key``, from ``McpOAuthGrant.kind``) and ``label`` (the name
alone — the DCR ``client_name``, or the key's own name). A response the web
renders carries both (``client_kind`` / ``client_label``) and the browser words
the prefix in the viewer's language; an English-only surface (Telegram, a
letter, the call log) takes ``client_name_for_grant``'s one string,
"API key · <name>" (``key_label``).

Resolved identities are memoised on the request's session (``db.info``), so
every serializer on one request shares them: a list endpoint calls
``prime_client_names`` once for the whole page (one query), and the per-row
``client_identity_for_row`` then reads the cache. A caller that did not prime still
gets a correct answer at one query per distinct grant.
"""

from __future__ import annotations

from typing import Any, Iterable, NamedTuple, Optional
from uuid import UUID

from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from app.models.api_key import ApiKey
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant

#: Third-party text, so it is capped: a display string, never a paragraph.
MAX_CLIENT_NAME_LEN = 80

#: How a key grant is named, by ``McpOAuthGrant.kind`` (``oauth`` is the DCR name).
#: English, for the surfaces that cannot localise; the web words it per locale.
KEY_LABELS = {"api_key": "API key"}

#: ``McpOAuthGrant.kind`` → the wire's ``client_kind``.
#: A copy's key reads as any other key: its name says what it is.
CLIENT_KINDS = {"oauth": "ai_app", "copy_key": "api_key", "api_key": "api_key"}

_CACHE_KEY = "_mcp_grant_identities"


class ClientIdentity(NamedTuple):
    """Who is behind a grant: ``kind`` (``ai_app`` | ``api_key``) and
    ``label``, the name alone (None when there is none to show)."""

    kind: str
    label: Optional[str]

    @property
    def name(self) -> Optional[str]:
        """The one English string: the AI app's name, or "API key · <name>"."""
        if self.kind == "ai_app":
            return self.label
        return key_label(_GRANT_KINDS[self.kind], self.label)


_GRANT_KINDS = {kind: grant_kind for grant_kind, kind in CLIENT_KINDS.items()}


def identity_fields(identity: Optional[ClientIdentity], prefix: str = "") -> dict:
    """``{"client_kind", "client_label"}`` (with ``prefix``) for a response."""
    return {
        f"{prefix}client_kind": identity.kind if identity else None,
        f"{prefix}client_label": identity.label if identity else None,
    }


def _cache(db: Session) -> dict:
    return db.info.setdefault(_CACHE_KEY, {})


def _clean(data: Any) -> Optional[str]:
    name = data.get("client_name") if isinstance(data, dict) else None
    resolved = str(name).strip()[:MAX_CLIENT_NAME_LEN] if name else ""
    return resolved or None


def _clean_name(name: Optional[str]) -> Optional[str]:
    cleaned = (name or "").strip()[:MAX_CLIENT_NAME_LEN]
    return cleaned or None


def key_label(kind: Optional[str], name: Optional[str]) -> Optional[str]:
    """``"API key · n8n"`` for a key grant; None for an AI app."""
    prefix = KEY_LABELS.get(kind or "")
    if prefix is None:
        return None
    cleaned = _clean_name(name)
    return f"{prefix} · {cleaned}" if cleaned else prefix


def identity_for(grant_kind: Optional[str], client_data: Any, key_name: Optional[str]) -> ClientIdentity:
    """The identity of one grant from its row's facts (no query)."""
    kind = CLIENT_KINDS.get(grant_kind or "oauth", "ai_app")
    if kind == "ai_app":
        return ClientIdentity(kind, _clean(client_data))
    return ClientIdentity(kind, _clean_name(key_name))


def prime_client_names(db: Session, grant_ids: Iterable[Optional[UUID]]) -> None:
    """Resolve every not-yet-cached grant in one query. Unresolvable → None."""
    cache = _cache(db)
    missing = {gid for gid in grant_ids if gid is not None and gid not in cache}
    if not missing:
        return
    rows = (
        db.query(McpOAuthGrant.id, McpOAuthGrant.kind, McpOAuthClient.client_data, ApiKey.name)
        .outerjoin(McpOAuthClient, McpOAuthClient.client_id == McpOAuthGrant.client_id)
        .outerjoin(ApiKey, ApiKey.grant_id == McpOAuthGrant.id)
        .filter(McpOAuthGrant.id.in_(missing))
        .all()
    )
    for grant_id, kind, data, key_name in rows:
        cache[grant_id] = identity_for(kind, data, key_name)
    for grant_id in missing:
        # A grant row that is gone (the FK is SET NULL, but a stale id in memory
        # is possible) is cached as None too, so it is not re-queried per row.
        cache.setdefault(grant_id, None)


def client_identity_for_grant(db: Session, grant_id: Optional[UUID]) -> Optional[ClientIdentity]:
    """None for no grant or a grant row that is gone."""
    if grant_id is None:
        return None
    prime_client_names(db, [grant_id])
    return _cache(db).get(grant_id)


def client_name_for_grant(db: Session, grant_id: Optional[UUID]) -> Optional[str]:
    """The one English string (``ClientIdentity.name``), or None."""
    identity = client_identity_for_grant(db, grant_id)
    return identity.name if identity else None


def client_identity_for_row(row: Any) -> Optional[ClientIdentity]:
    """The identity for any ORM row carrying ``mcp_grant_id`` (post, schedule, task).

    ``getattr`` and the unmapped guard: serializers are unit-tested with
    lightweight stand-ins that have no session, and those resolve to None.
    """
    grant_id = getattr(row, "mcp_grant_id", None)
    if grant_id is None:
        return None
    try:
        db = object_session(row)
    except UnmappedInstanceError:
        return None
    if db is None:
        return None
    return client_identity_for_grant(db, grant_id)


def author_fields(post: Any, delivery: Any) -> dict:
    """``created_via`` and the client fields a delivery's card names as its author: who
    wrote the post, as one unit, never who scheduled or sent it (the user schedules
    the agent's post); the delivery's own for a post from before provenance was kept."""
    row = post if getattr(post, "created_via", None) else delivery
    return {"created_via": row.created_via, **identity_fields(client_identity_for_row(row))}
