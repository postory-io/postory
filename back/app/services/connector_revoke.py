"""Provider-side OAuth revocation on disconnect / account deletion.

Deleting the ``social_connections`` row stops *Postory* from using the token; it
does nothing at the provider. Until this existed, a token Postory issued to
itself stayed valid for its full natural lifetime after the user hit Disconnect
— X refresh tokens indefinitely, Threads long-lived tokens 60 days — so any copy
of the database taken before the disconnect (a backup, an old export) plus ``TOKEN_ENCRYPTION_KEY`` still yielded working
credentials for an account the user believed they had severed. / L12;
the privacy policy also claims disconnect revokes.

**Never blocks the caller.** A provider that is down, slow, or has already
invalidated the token must never block a disconnect or fail an account
deletion — the user's request is to stop, and the local row going away is the
part that actually has to succeed. ``revoke_connection`` swallows everything
(failures go to ``logger.error`` → product analytics Error Tracking).

**Durable**: a Disconnect, an account deletion and a
replaced YouTube grant go through ``enqueue_revoke``, which hands the snapshot to
a Celery task (``tasks/connector_revoke``) that retries a failed call with backoff
for about a day and logs the last failure — one attempt lost it to an outage. A provider's 5xx or 429 raises ``RevokeUnavailable`` (retried); a
definitive 4xx is final and logs its status and the provider's ``error`` code only,
never the body. The snapshot travels sealed with ``TOKEN_ENCRYPTION_KEY``
(``seal``), as the tokens sit in the database, never plaintext in the broker.

Called AFTER the DB commit, on a snapshot taken BEFORE the delete: once the row
is deleted and the transaction committed, the ORM instance is expired and any
attribute read re-queries a row that no longer exists.

Per-provider support (verified against each provider's own docs, 2026-07):

- **X (OAuth 2.0)** — ``POST https://api.x.com/2/oauth2/revoke``, confidential
  client (HTTP Basic ``client_id:client_secret``), RFC 7009 body. Supported.
- **X (legacy OAuth 1.0a)** — SKIPPED. The only invalidation endpoint is
  ``POST /1.1/oauth/invalidate_token``, which must be signed with an OAuth 1.0a
  HMAC-SHA1 request signature; that signing code was deleted in the OAuth 2.0
  migration and these rows are already blocked from every API action by the
  forced-reconnect gate. Re-adding a whole signature implementation for a dying
  row set is not worth it.
- **Bluesky (atproto OAuth)** — RFC 7009 ``revocation_endpoint`` from the
  authorization server's metadata, when it advertises one (revocation is
  OPTIONAL in atproto OAuth). Needs the connection's DPoP key + our client
  assertion, both of which live in ``platform_auth_meta``.
- **Threads** — SKIPPED, no endpoint exists. ``DELETE /{user-id}/permissions`` is
  a *Facebook* Graph affordance; ``graph.threads.net`` is a separate surface and
  Meta's Threads docs document only ``/access_token`` and
  ``/refresh_access_token``. Firing it blind would 4xx on every disconnect and
  do nothing but fill error tracking. Users must remove Postory in
  Threads → Settings → Website permissions.
- **Google sign-in** — SKIPPED, there is nothing to revoke (``services/auth.py``
  verifies an ID token once and persists no token).
- **Google Business Profile** — ``POST https://oauth2.googleapis.com/revoke``
  with the refresh token, once no row of the same consent is left
  (``connectors/google_business.revoke_if_last``: its locations share it).
- **YouTube** — the same Google revoke with the channel's refresh token, once
  no row of its consent is left (``connectors/youtube.revoke_if_last``).
- **Mastodon** — ``POST https://<server>/oauth/revoke`` with the app Postory
  registered on that server (``mastodon_apps``; ``services/mastodon/oauth.revoke``).
- **Telegram** — no token: the bot leaves the chat (``leaveChat``) once no row
  names it, and the chat's stored photo is dropped
  (``telegram_channels/connect.leave_if_last``).
- **Discord** — no user token kept: the bot leaves the server once no row names it
  (``discord_servers/connect.leave_if_last``).
- **LinkedIn** — SKIPPED. LinkedIn's 3-legged OAuth documentation defines no
  revocation endpoint for a member token; it lapses at its 60 days, and the user
  removes Postory in LinkedIn → Settings → Data privacy → Permitted services.
- **Instagram, Facebook Pages** — SKIPPED: no revoke call; the user removes Postory in Instagram or Facebook settings,
  which reaches us through Meta's deauthorize callback.
- **Pinterest** — SKIPPED: Pinterest gives apps no way to revoke a user's token; the user removes Postory at
  pinterest.com/settings/apps.

These five (Threads, LinkedIn, Instagram, Facebook, Pinterest) the Disconnect dialog names as ones to remove in the
network's own settings too (front ``ConnectorDisconnectDialog`` ``NO_PROVIDER_REVOKE``).
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

X_OAUTH2_REVOKE_URL = "https://api.x.com/2/oauth2/revoke"

#: Short on purpose: this runs inline in DELETE /api/accounts/{id} and in account
#: deletion. A wedged provider must cost seconds, not the request.
REVOKE_TIMEOUT_SECONDS = 5.0


def provider_code(response: httpx.Response) -> str | None:
    """The provider's error code (``error``, RFC 6749 §5.2 / RFC 7009), never its prose."""
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, str) else None


class RevokeUnavailable(Exception):
    """A provider's transient answer (5xx, 429): the revoke task tries again. It
    carries the status only, never the URL (Telegram's holds the bot token)."""

    def __init__(self, status_code: int):
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


def raise_if_transient(response) -> None:
    """A 5xx or 429 raises ``RevokeUnavailable``; any other answer is final."""
    if response.status_code == 429 or response.status_code >= 500:
        raise RevokeUnavailable(response.status_code)


@dataclass(frozen=True)
class RevokeTarget:
    """Everything revocation needs, read off the row BEFORE it is deleted."""

    connection_id: str
    platform: str
    auth_version: str | None
    access_token: str | None
    refresh_token: str | None
    platform_auth_meta: str | None
    platform_user_id: str | None = None


def snapshot_connection(connection) -> RevokeTarget:
    """Copy the revocation inputs out of a live ``SocialConnection``."""
    return RevokeTarget(
        connection_id=str(connection.id),
        platform=(connection.platform or "").lower(),
        auth_version=connection.auth_version,
        access_token=connection.access_token,
        refresh_token=connection.refresh_token,
        platform_auth_meta=connection.platform_auth_meta,
        platform_user_id=connection.platform_user_id,
    )


def seal(target: RevokeTarget) -> str:
    """The snapshot as one encrypted string (the broker never holds a plaintext token)."""
    from app.utils.crypto import encrypt_value

    return encrypt_value(json.dumps(asdict(target)))


def unseal(sealed: str) -> RevokeTarget:
    from app.utils.crypto import decrypt_value

    return RevokeTarget(**json.loads(decrypt_value(sealed)))


def enqueue_revoke(target: RevokeTarget, background_tasks=None) -> None:
    """Revoke ``target`` through the retried Celery task. A broker that refuses the
    task falls back to one best-effort attempt (after the response, given
    ``background_tasks``), so a Redis blip never costs the revoke outright."""
    try:
        from app.tasks.connector_revoke import revoke_connection_task

        revoke_connection_task.apply_async(args=[seal(target)])
    except Exception:
        logger.error("Queueing the provider revoke failed; trying once now", exc_info=True,
                     extra={"failure_kind": "oauth_revoke", "platform": target.platform})
        if background_tasks is not None:
            background_tasks.add_task(revoke_connection, target)
        else:
            revoke_connection(target)


def revoke_or_raise(target: RevokeTarget) -> None:
    """Revoke ``target`` at its provider; a failed call raises (the task retries it)."""
    if target.platform == "x":
        _revoke_x(target)
    elif target.platform == "tiktok" and target.access_token:
        if reconnected(target):  # it ends the whole authorization, the reconnect's too
            return
        from app.services.connectors import tiktok

        meta = json.loads(target.platform_auth_meta or "{}")
        response = httpx.post(f"{tiktok.API}/oauth/revoke/", timeout=REVOKE_TIMEOUT_SECONDS,
                              data={**tiktok.credentials(sandbox=meta["sandbox"]), "token": target.access_token})
        raise_if_transient(response)  # 5xx / 429: the task tries again
        if response.status_code >= 400:
            logger.error("TikTok token revoke returned %d for connection %s: %s",
                         response.status_code, target.connection_id, provider_code(response))
    elif target.platform == "google_business":
        from app.services.connectors.google_business import revoke_if_last

        revoke_if_last(target.platform_auth_meta, target.refresh_token, REVOKE_TIMEOUT_SECONDS)
    elif target.platform == "youtube":
        from app.services.connectors.youtube import revoke_if_last as revoke_youtube

        revoke_youtube(target.platform_auth_meta, target.refresh_token, REVOKE_TIMEOUT_SECONDS)
    elif target.platform == "bluesky":
        _revoke_bluesky(target)
    elif target.platform == "mastodon":
        from app.services.mastodon.oauth import revoke as revoke_mastodon

        if reconnected(target):  # the reconnect may hold this very token
            return
        revoke_mastodon(target.platform_auth_meta, target.access_token, REVOKE_TIMEOUT_SECONDS)
    elif target.platform == "telegram":
        from app.services.telegram_channels.connect import leave_if_last

        leave_if_last(target.platform_user_id, target.platform_auth_meta, REVOKE_TIMEOUT_SECONDS)
    elif target.platform == "discord":
        from app.services.discord_servers.connect import leave_if_last as leave_server

        leave_server(target.platform_user_id, REVOKE_TIMEOUT_SECONDS)
    # threads / linkedin / instagram / facebook / pinterest / snapchat: no provider revoke — see module docstring.


#: Their own revoke reads whether a live row still needs the grant (a consent's rows, a chat's).
_CHECKS_LIVE_ROWS = frozenset({"google_business", "youtube", "telegram", "discord"})


def reconnected(target: RevokeTarget) -> bool:
    """The account is connected again since: the old row's revoke could end the new one's
    grant, so it stops. On the first attempt already where it would (``revoke_or_raise``:
    TikTok's covers the whole authorization, Mastodon hands the same token out again), on a
    late retry for the rest."""
    if target.platform in _CHECKS_LIVE_ROWS or not target.platform_user_id:
        return False
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    with SessionLocal() as db:
        return db.query(SocialConnection.id).filter(
            SocialConnection.platform == target.platform,
            SocialConnection.platform_user_id == target.platform_user_id,
        ).first() is not None


def revoke_connection(target: RevokeTarget) -> None:
    """Revoke ``target`` at its provider. Never raises, never blocks the caller."""
    try:
        revoke_or_raise(target)
    except Exception:
        logger.error(
            "Provider token revocation failed",
            exc_info=True,
            extra={
                "failure_kind": "oauth_revoke",
                "platform": target.platform,
                "connection_id": target.connection_id,
            },
        )


# --------------------------------------------------------------------------- #
# X — OAuth 2.0 confidential client, RFC 7009
# --------------------------------------------------------------------------- #


def _revoke_x(target: RevokeTarget) -> None:
    if target.auth_version != "oauth2":
        # Legacy OAuth 1.0a row: no signing code left to call
        # /1.1/oauth/invalidate_token with. See module docstring.
        logger.info(
            "Skipping X revoke for legacy non-oauth2 connection %s",
            target.connection_id,
        )
        return
    if not (settings.x_client_id and settings.x_client_secret):
        logger.info("Skipping X revoke: client credentials not configured")
        return

    import base64

    raw = f"{settings.x_client_id}:{settings.x_client_secret}".encode()
    headers = {
        "Authorization": "Basic " + base64.b64encode(raw).decode(),
        "Content-Type": "application/x-www-form-urlencoded",
    }

    # Revoke the refresh token first: it is the credential that mints new access
    # tokens forever, so it is the one whose survival actually matters. Then the
    # access token, because X does not document refresh-revocation as cascading.
    pairs = [
        ("refresh_token", target.refresh_token),
        ("access_token", target.access_token),
    ]
    # A transient answer to one token still lets the other be tried (the
    # broker-down fallback calls this once, with no retry); it is raised after both.
    transient: RevokeUnavailable | None = None
    with httpx.Client(timeout=REVOKE_TIMEOUT_SECONDS) as client:
        for hint, token in pairs:
            if not token:
                continue
            resp = client.post(
                X_OAUTH2_REVOKE_URL,
                data={"token": token, "token_type_hint": hint},
                headers=headers,
            )
            try:
                raise_if_transient(resp)  # 5xx / 429: the task tries again
            except RevokeUnavailable as exc:
                transient = transient or exc
                continue
            if resp.status_code >= 400:
                # RFC 7009 says an unknown/expired token is still a 200; a 4xx
                # here is a real failure (bad client creds, endpoint moved).
                logger.error(
                    "X token revoke returned %d for %s (connection %s): %s",
                    resp.status_code,
                    hint,
                    target.connection_id,
                    provider_code(resp),
                )
    if transient is not None:
        raise transient


# --------------------------------------------------------------------------- #
# Bluesky — atproto OAuth, RFC 7009 revocation_endpoint (OPTIONAL)
# --------------------------------------------------------------------------- #


def _revoke_bluesky(target: RevokeTarget) -> None:
    token = target.refresh_token or target.access_token
    if not token:
        return

    try:
        meta = json.loads(target.platform_auth_meta or "{}")
    except (TypeError, ValueError):
        meta = {}
    authserver_iss = meta.get("authserver_iss")
    dpop_private_jwk = meta.get("dpop_private_jwk")
    if not authserver_iss or not dpop_private_jwk:
        logger.info(
            "Skipping Bluesky revoke for %s: no stored DPoP session", target.connection_id
        )
        return

    from authlib.jose import JsonWebKey

    from app.services.bluesky import oauth
    from app.services.bluesky.core import _client_id_and_redirect, _client_secret_jwk

    authserver_meta = oauth.fetch_authserver_meta(authserver_iss)
    revocation_endpoint = authserver_meta.get("revocation_endpoint")
    if not revocation_endpoint:
        # Revocation is OPTIONAL in atproto OAuth — a PDS that does not advertise
        # one simply cannot be revoked. Not an error.
        logger.info(
            "Bluesky auth server %s advertises no revocation_endpoint", authserver_iss
        )
        return

    if isinstance(dpop_private_jwk, str):
        dpop_private_jwk = json.loads(dpop_private_jwk)
    jwk = JsonWebKey.import_key(dpop_private_jwk)
    client_id, _ = _client_id_and_redirect()

    _, resp = oauth.auth_server_post(
        authserver_url=authserver_iss,
        client_id=client_id,
        client_secret_jwk=_client_secret_jwk(),
        dpop_private_jwk=jwk,
        dpop_authserver_nonce=meta.get("dpop_authserver_nonce") or "",
        post_url=revocation_endpoint,
        post_data={
            "token": token,
            "token_type_hint": "refresh_token" if target.refresh_token else "access_token",
        },
    )
    raise_if_transient(resp)  # 5xx / 429: the task tries again
    if resp.status_code >= 400:
        logger.error(
            "Bluesky token revoke returned %d for connection %s: %s",
            resp.status_code,
            target.connection_id,
            provider_code(resp),
        )
