"""Meta connect on top of ``meta_oauth``: the callback, the pick grant, and the rows.

- Instagram Login connects its one account at once.
- Every connected row's first channel refresh is queued by the route
  (:func:`schedule_connect_refresh`), free, as on Threads.
- Facebook Login lists the user's Pages: for ``facebook`` each Page is a
  candidate, for ``instagram`` each Instagram account linked to a Page. One
  candidate connects at once; more are held in a grant (Redis, encrypted, 15
  minutes) for ``POST /meta/select``, which connects the picked ones and spends it.
- Unified Login lists the Instagram accounts the user shared, picked the same way.

Rows follow the other networks (``lifecycle.connect_threads``,
``linkedin_connector.connect_linkedin``): ``claim_social_account`` first (the
ownership lock), the plan cap only for a net-new account, the same account again
updates its row. An Instagram row's ``platform_user_id`` is the Instagram
account id either way, so connecting it the other way updates the row and
switches its ``auth_variant``. No transaction is open across a Meta call: every
call ends before the first row is claimed.
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.coded_http_error import CodedHTTPException
from app.services.connection_processing_issue import clear_issue
from app.services.connectors import meta_oauth
from app.services.connectors.meta_oauth import FACEBOOK_LOGIN, INSTAGRAM_LOGIN, UNIFIED_LOGIN
from app.services.social_account_ownership import (
    claim_social_account,
    enforce_new_social_account_limit,
    translate_social_account_integrity_error,
)

logger = logging.getLogger(__name__)

GRANT_PREFIX = "meta:grant:"
GRANT_TTL_SECONDS = 900
META_GRANT_INVALID = "meta_grant_invalid"
META_CANDIDATE_UNKNOWN = "meta_candidate_unknown"


def _require_network(user: User, network: str) -> None:
    # Function-local: networks/ imports this package's submodules (a cycle).
    from app.services.networks.registry import require_network_available

    require_network_available(user, network)


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


# --------------------------------------------------------------------------- #
# The grant: the candidates and their tokens, between the callback and the pick
# --------------------------------------------------------------------------- #


def store_grant(user_id, body: dict) -> str:
    from app.utils.crypto import encrypt_value

    grant_id = secrets.token_urlsafe(24)
    payload = json.dumps({**body, "user_id": str(user_id)})
    _redis().set(f"{GRANT_PREFIX}{grant_id}", encrypt_value(payload), ex=GRANT_TTL_SECONDS, nx=True)
    return grant_id


def _grant_invalid() -> CodedHTTPException:
    return CodedHTTPException(
        400,
        detail="This choice expired. Please connect again.",
        code=META_GRANT_INVALID,
    )


def load_grant(user_id, grant_id: str) -> dict:
    from app.utils.crypto import decrypt_value

    raw = _redis().get(f"{GRANT_PREFIX}{grant_id}")
    if not raw:
        raise _grant_invalid()
    if isinstance(raw, bytes):
        raw = raw.decode()
    try:
        body = json.loads(decrypt_value(raw) or "")
    except (TypeError, ValueError):
        body = None
    if not isinstance(body, dict) or body.get("user_id") != str(user_id):
        raise _grant_invalid()
    return body


def drop_grant(grant_id: str) -> None:
    _redis().delete(f"{GRANT_PREFIX}{grant_id}")


# --------------------------------------------------------------------------- #
# Candidates
# --------------------------------------------------------------------------- #


def _candidates(network: str, pages: list[dict]) -> list[dict]:
    """What the user may pick: Pages with a Page token, or the Instagram accounts linked to them."""
    out: list[dict] = []
    for page in pages:
        if not page.get("access_token"):
            continue  # listed through a business where the user has no role on it
        if network == "facebook":
            out.append({
                "id": page["id"], "kind": "page", "name": page.get("name"),
                "username": page.get("username"), "picture_url": page.get("picture_url"),
                "page_id": page["id"], "page_name": page.get("name"),
                "access_token": page["access_token"], "followers_count": None,
            })
            continue
        ig = page.get("instagram") or {}
        if not ig.get("id"):
            continue
        out.append({
            "id": str(ig["id"]), "kind": "instagram", "name": ig.get("name"),
            "username": ig.get("username"), "picture_url": ig.get("profile_picture_url"),
            "page_id": page["id"], "page_name": page.get("name"),
            "access_token": page["access_token"], "followers_count": ig.get("followers_count"),
        })
    # The same Instagram account behind two listings is one candidate.
    return list({c["id"]: c for c in out}.values())


def _unified_candidates(data: dict) -> list[dict]:
    """The Instagram accounts a Unified Login shared: one token for all, no Page behind them."""
    return [{
        "id": str(ig["id"]), "kind": "instagram", "name": ig.get("name"), "username": ig.get("username"),
        "picture_url": ig.get("profile_picture_url"), "page_id": None, "page_name": None,
        "access_token": data["access_token"], "followers_count": ig.get("followers_count"),
    } for ig in data["accounts"]]


def public_candidates(db: Session, user_id, network: str, candidates: list[dict]) -> list[dict]:
    """Candidates without tokens, each flagged when this user already has it connected."""
    ids = [c["id"] for c in candidates]
    connected = {
        pid for (pid,) in db.query(SocialConnection.platform_user_id).filter(
            SocialConnection.user_id == user_id,
            SocialConnection.platform == network,
            SocialConnection.platform_user_id.in_(ids),
        ).all()
    } if ids else set()
    db.commit()  # end the read before anything else waits on Redis or Meta
    return [
        {
            "id": c["id"], "kind": c["kind"], "name": c.get("name"), "username": c.get("username"),
            "picture_url": c.get("picture_url"),
            "page_name": c.get("page_name") if c["kind"] == "instagram" else None,
            "already_connected": c["id"] in connected,
        }
        for c in candidates
    ]


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #


def upsert_connection(
    db: Session,
    user_id,
    network: str,
    *,
    platform_user_id: str,
    username: str | None,
    display_name: str | None,
    avatar_url: str | None,
    followers_count: int | None,
    access_token: str,
    refresh_token: str | None,
    expires_in: int | None,
    granted: list[str],
    auth_meta: dict[str, Any],
    read_fields: dict[str, Any] | None = None,
    before_update: Callable[[SocialConnection], None] | None = None,
) -> SocialConnection:
    """Create or update this user's row for one Meta account (``claim_social_account`` rules).
    ``read_fields``: what else this connect read, committed with the credentials. ``before_update``
    sees an existing row, locked, before its values are replaced (in the same transaction)."""
    now = datetime.now(timezone.utc)
    fields = dict(
        platform_username=username,
        platform_display_name=display_name,
        platform_avatar_url=avatar_url,
        access_token=access_token,
        refresh_token=refresh_token,
        granted_scopes=" ".join(granted),
        token_expires_at=now + timedelta(seconds=expires_in) if expires_in else None,
        token_refreshed_at=now,
        token_status="valid",
        auth_version="oauth2",
        platform_auth_meta=json.dumps(auth_meta),
        processing_status="completed",
    )
    if followers_count is not None:
        fields["followers_count"] = followers_count
    fields.update(read_fields or {})

    existing, ownership_exempt = claim_social_account(
        db, user_id=user_id, platform=network, platform_user_id=platform_user_id
    )
    if existing:
        # Locked for the write: a removal that committed since the claim read it
        # (``youtube_data.remove``) left no row to update, and this connect makes a new one.
        with db.no_autoflush:
            claimed = existing
            existing = db.query(SocialConnection).filter(SocialConnection.id == claimed.id).with_for_update(
                ).populate_existing().one_or_none()
            if existing is None:
                db.expunge(claimed)  # the claim may have written to it: nothing is left to update
    if existing:
        if before_update is not None:
            before_update(existing)
        for key, value in fields.items():
            setattr(existing, key, value)
        existing.ownership_exempt = ownership_exempt
        clear_issue(existing)
        db.commit()
        db.refresh(existing)
        existing.is_reconnect = True  # transient; read by the route's analytics
        return existing

    # Net-new: the plan cap (LimitExceeded releases the ownership lock first).
    enforce_new_social_account_limit(
        db, user_id=user_id, platform=network, platform_user_id=platform_user_id
    )
    connection = SocialConnection(
        user_id=user_id,
        platform=network,
        platform_user_id=platform_user_id,
        ownership_exempt=ownership_exempt,
        processing_error=None,
        **fields,
    )
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        translate_social_account_integrity_error(exc, platform=network)
    db.refresh(connection)
    connection.is_reconnect = False
    return connection


def _connect_candidate(db: Session, user_id, network: str, candidate: dict, grant: dict) -> SocialConnection:
    variant = UNIFIED_LOGIN if grant.get("variant") == UNIFIED_LOGIN else FACEBOOK_LOGIN
    auth_meta: dict[str, Any] = {"auth_variant": variant, "meta_user_id": grant.get("meta_user_id")}
    if network == "instagram" and variant == FACEBOOK_LOGIN:
        auth_meta.update(page_id=candidate["page_id"], page_name=candidate.get("page_name"))
    return upsert_connection(
        db, user_id, network,
        platform_user_id=candidate["id"],
        username=candidate.get("username") or candidate.get("name"),
        display_name=candidate.get("name"),
        avatar_url=candidate.get("picture_url"),
        followers_count=candidate.get("followers_count"),
        access_token=candidate["access_token"],
        # The long-lived user token: a reconnect lists the Pages again with it.
        refresh_token=grant["user_token"],
        # A Page token from a long-lived user token does not expire; Unified Login's as its configuration says.
        expires_in=grant.get("expires_in"),
        granted=grant["granted"],
        auth_meta=auth_meta,
    )


def _connect_instagram_login(db: Session, user_id, data: dict) -> SocialConnection:
    profile = data["profile"]
    if profile.get("account_type") == "PERSONAL":
        raise CodedHTTPException(
            400,
            detail="This Instagram account is personal. Switch it to a professional account and connect again.",
            code=meta_oauth.META_NOT_PROFESSIONAL,
        )
    return upsert_connection(
        db, user_id, "instagram",
        platform_user_id=str(profile.get("user_id") or profile.get("id")),
        username=profile.get("username"),
        display_name=profile.get("name") or profile.get("username"),
        avatar_url=profile.get("profile_picture_url"),
        followers_count=profile.get("followers_count"),
        access_token=data["access_token"],
        refresh_token=None,
        expires_in=data["expires_in"],
        granted=data["granted"],
        auth_meta={"auth_variant": INSTAGRAM_LOGIN, "meta_user_id": profile.get("id")},
    )


# --------------------------------------------------------------------------- #
# The two steps the routes call
# --------------------------------------------------------------------------- #


async def complete_meta_callback(db: Session, user: User, code: str, state: str) -> dict:
    """``{status: connected, connections}`` or ``{status: select, grant_id, network, candidates, empty_reason}``."""
    from app.services import oauth_attempts

    user_id = user.id
    # The state first: a code this server did not start is never spent.
    flow = meta_oauth.consume_meta_state(user_id, state)
    network, variant = flow["network"], flow["variant"]
    oauth_attempts.note_platform(network)
    _require_network(user, network)
    db.commit()  # no transaction open across the Meta calls below

    if variant == INSTAGRAM_LOGIN:
        data = await meta_oauth.exchange_instagram_login(code)
        return {"status": "connected", "connections": [_connect_instagram_login(db, user_id, data)]}

    if variant == UNIFIED_LOGIN:
        shared = await meta_oauth.exchange_unified_login(code)
        candidates, empty_reason = _unified_candidates(shared), None
        grant = {**shared, "user_token": None}
    else:
        grant = await meta_oauth.exchange_facebook_login(code, network, variant)
        pages = await meta_oauth.list_pages(grant["user_token"], with_instagram=network == "instagram")
        candidates = _candidates(network, pages)
        empty_reason = "no_instagram_linked" if network == "instagram" and pages else "no_pages"
    grant["variant"] = variant
    if len(candidates) == 1:
        return {"status": "connected", "connections": [_connect_candidate(db, user_id, network, candidates[0], grant)]}

    result: dict[str, Any] = {
        "status": "select",
        "grant_id": None,
        "network": network,
        "candidates": public_candidates(db, user_id, network, candidates),
        "empty_reason": None,
    }
    if not candidates:
        result["empty_reason"] = empty_reason
        return result
    result["grant_id"] = store_grant(user_id, {
        "network": network,
        "variant": variant,
        "user_token": grant["user_token"],
        "expires_in": grant.get("expires_in"),
        "granted": grant["granted"],
        "meta_user_id": grant.get("meta_user_id"),
        "candidates": candidates,
        "attempt": oauth_attempts.current(),
    })
    return result


def schedule_connect_refresh(background_tasks, connections: list[SocialConnection]) -> None:
    """Queue each connected row's first channel refresh — free, ``trigger=connect``
    (``x_data.connect.run_connect_refresh_task``), as a Threads connect does: its
    posts of the last 90 days with their counts, the follower count and the last
    week's comments land behind the card. Skipped inside the hour's cache."""
    from app.services.connectors.lifecycle import run_connect_refresh_task

    for connection in connections:
        background_tasks.add_task(run_connect_refresh_task, connection.id)


def select_meta_candidates(db: Session, user: User, grant_id: str, ids: list[str]) -> tuple[list[SocialConnection], dict]:
    """Connect the picked candidates; the grant is spent once all are connected.

    A plan-cap refusal mid-way keeps the grant: the ones already connected
    reconnect on a retry, the rest connect once a slot is free. Returns the
    connections and the OAuth attempt the grant carried.
    """
    grant = load_grant(user.id, grant_id)
    network = grant.get("network")
    _require_network(user, network)
    by_id = {c["id"]: c for c in grant.get("candidates") or []}
    picked = list(dict.fromkeys(ids))
    unknown = [i for i in picked if i not in by_id]
    if unknown:
        raise CodedHTTPException(
            400,
            detail="That account is not in this choice. Please connect again.",
            code=META_CANDIDATE_UNKNOWN,
            fields={"ids": unknown},
        )
    connections = [_connect_candidate(db, user.id, network, by_id[i], grant) for i in picked]
    drop_grant(grant_id)
    return connections, grant.get("attempt") or {}
