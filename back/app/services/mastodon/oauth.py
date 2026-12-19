"""Connect a Mastodon account on any server, and revoke it on disconnect.

docs.joinmastodon.org/spec/oauth/ — authorization code, with PKCE where
the server's metadata offers it (4.3+). Granular scopes only: ``profile`` where
the server lists it (4.3+), else ``read:accounts``; ``write:statuses`` and
``write:media`` to publish and delete. No post is read (no channel refresh yet).

One connection row per (server, account): the platform user id is
``<account id>@<host>`` (an account id is unique on its server only) and the
username the full address ``user@host`` (shown ``@user@host``). The server, the
account id, the app and the server's post limits ride in ``platform_auth_meta``.
Mastodon tokens do not expire: no refresh token, no expiry.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import httpx
from sqlalchemy.orm import Session

from app.models.mastodon_app import MastodonApp
from app.models.social_connection import SocialConnection
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.mastodon import apps, instance
from app.services.mastodon.api import plain_text
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

STATE_PREFIX = "mastodon:state:"
#: What publishing and deleting a post needs; ``profile``/``read:accounts`` is chosen per server.
BASE_SCOPES = ("write:statuses", "write:media")
EXCHANGE_FAILED = "mastodon_exchange_failed"


def scopes_for(metadata: dict) -> str:
    """The scopes to register and ask for on a server with this OAuth metadata."""
    supported = metadata.get("scopes_supported") or []
    identity = "profile" if "profile" in supported else "read:accounts"
    return " ".join((identity, *BASE_SCOPES))


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _exchange_failed() -> CodedHTTPException:
    return CodedHTTPException(400, detail="Mastodon did not confirm the sign-in. Connect Mastodon again.",
                              code=EXCHANGE_FAILED)


async def auth_url(db: Session, user_id: UUID, raw_instance: str | None) -> dict[str, str]:
    """The server's authorize URL for ``user_id``, its app registered first."""
    host = instance.normalize_instance(raw_instance)
    async with instance.client(host) as http:
        await instance.instance_facts(http)  # a Mastodon server answers here
        metadata = await instance.oauth_metadata(http)
        scopes = scopes_for(metadata)
        app = await apps.ensure_app(db, http, host, scopes)
    pkce = "S256" in (metadata.get("code_challenge_methods_supported") or [])
    verifier, challenge = _pkce_pair() if pkce else (None, None)
    attempt = oauth_attempts.new_attempt("connect")
    state = issue_state(STATE_PREFIX, user_id, {
        **attempt, "instance": host, "app_id": str(app.id), "verifier": verifier, "scopes": scopes,
    })
    params = {"client_id": app.client_id, "response_type": "code", "redirect_uri": app.redirect_uri,
              "scope": scopes, "state": state}
    if pkce:
        params.update(code_challenge=challenge, code_challenge_method="S256")
    oauth_attempts.capture_started(attempt, platform="mastodon", distinct_id=user_id)
    return {"auth_url": f"https://{host}/oauth/authorize?{urlencode(params)}", "state": state,
            "instance": host}


async def _exchange(db: Session, http: httpx.AsyncClient, app: MastodonApp, code: str,
                    verifier: str | None, scopes: str) -> dict[str, Any]:
    body = {"grant_type": "authorization_code", "code": code, "client_id": app.client_id,
            "client_secret": app.client_secret, "redirect_uri": app.redirect_uri, "scope": scopes}
    if verifier:
        body["code_verifier"] = verifier
    app_id = app.id
    db.commit()  # no transaction across the call
    try:
        response = await http.post("/oauth/token", data=body)
        grant = response.json()
    except (httpx.HTTPError, ValueError):
        raise _exchange_failed() from None
    if not isinstance(grant, dict) or not grant.get("access_token"):
        if isinstance(grant, dict) and grant.get("error") == "invalid_client":
            # The server forgot our app (an admin removed it): register anew next time.
            apps.forget(db, app_id)
        raise _exchange_failed()
    return grant


async def connect(db: Session, user_id: UUID, state: str, code: str) -> SocialConnection:
    """Finish the connect: the code for a token, the account, the row (created
    or, on a reconnect, updated: ``claim_social_account`` rules)."""
    from app.services.connectors.meta_connect import upsert_connection

    payload = consume_state(STATE_PREFIX, user_id, state)
    host = payload["instance"]
    app = db.get(MastodonApp, UUID(payload["app_id"]))
    if app is None or app.instance != host:
        raise _exchange_failed()
    async with instance.client(host) as http:
        grant = await _exchange(db, http, app, code, payload.get("verifier"), payload["scopes"])
        token = grant["access_token"]
        account = await http.get("/api/v1/accounts/verify_credentials",
                                 headers={"Authorization": f"Bearer {token}"})
        me = account.json() if account.status_code == 200 else None
        facts = await instance.instance_facts(http)
    if not isinstance(me, dict) or not me.get("id") or not me.get("username"):
        raise _exchange_failed()
    granted = (grant.get("scope") or payload["scopes"]).split()
    connection = upsert_connection(
        db, user_id, "mastodon",
        platform_user_id=f"{me['id']}@{host}",
        username=f"{me['username']}@{host}",
        display_name=me.get("display_name") or me["username"],
        avatar_url=me.get("avatar"),
        followers_count=me.get("followers_count"),
        access_token=token, refresh_token=None, expires_in=None, granted=granted,
        auth_meta={"instance": host, "account_id": str(me["id"]), "app_id": str(app.id),
                   "profile_url": me.get("url"), **facts["limits"]},
    )
    apply_account(connection, me)
    db.commit()
    oauth_attempts.mark_exchanged()
    return connection


def apply_account(connection: SocialConnection, me: dict) -> None:
    """The profile and audience counts of ``verify_credentials`` onto the row."""
    from datetime import datetime, timezone

    from app.services.x_data.metric_days import record_followers

    now = datetime.now(timezone.utc)
    connection.platform_display_name = me.get("display_name") or me.get("username") or connection.platform_display_name
    connection.platform_avatar_url = me.get("avatar") or connection.platform_avatar_url
    connection.bio = plain_text(me.get("note")) or None
    record_followers(connection, me.get("followers_count"), now,
                     following=me.get("following_count"), posts=me.get("statuses_count"))
    connection.profile_refreshed_at = now


def revoke(platform_auth_meta: str | None, access_token: str | None, timeout: float) -> None:
    """``POST /oauth/revoke`` with the app that issued the token. Raises on a
    failure (``connector_revoke`` logs it and goes on)."""
    if not access_token:
        return
    from app.database import SessionLocal

    meta = json.loads(platform_auth_meta or "{}")
    db = SessionLocal()
    try:
        app = db.get(MastodonApp, UUID(meta["app_id"])) if meta.get("app_id") else None
        creds = (app.instance, app.client_id, app.client_secret) if app is not None else None
    finally:
        db.close()
    if creds is None:
        logger.info("Mastodon revoke skipped: the app of %s is gone", meta.get("instance"))
        return
    host, client_id, client_secret = creds
    from app.utils.url_safety import BoundedClient, DnsPin, pinned_transport_sync

    pin = DnsPin()
    pin.assert_safe(f"https://{host}/")
    with BoundedClient(transport=pinned_transport_sync(pin), timeout=timeout, follow_redirects=False) as http:
        response = http.post(f"https://{host}/oauth/revoke", data={
            "client_id": client_id, "client_secret": client_secret, "token": access_token,
        })
    response.raise_for_status()
