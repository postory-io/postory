"""Google OAuth for the networks a Google account connects: Google Business Profile, YouTube.

Each network has its own OAuth client and scopes (``GoogleConnect``); the steps
are Google's and the same for both (read 2026-11-24):

- consent: ``accounts.google.com/o/oauth2/v2/auth`` with ``openid`` beside the
  network's scopes (the ID token's ``sub`` names the Google account),
  ``access_type=offline`` and ``prompt=consent`` (a refresh token every time);
- the code and every refresh at ``oauth2.googleapis.com/token``; Google's refresh
  token does not rotate, so two refreshes at once are harmless and need no lock;
  ``invalid_grant`` ends it for good (RFC 6749 §5.2);
- ``oauth2.googleapis.com/revoke`` with the refresh token ends the client's whole
  grant for that Google account, so each row keeps a ``consent`` key in
  ``platform_auth_meta`` (the ``sub``, else the grant's own id) and a disconnect
  revokes only once no row of that key is left.

Refusals are read from Google's codes (the token endpoint's ``error``), never
its prose.
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.oauth_state import consume_state, issue_state

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
#: Token answers that end a refresh token for good (RFC 6749 §5.2).
DEAD_GRANT_ERRORS = frozenset({"invalid_grant"})
#: A row in one of these states is not refreshed: it waits for a reconnect.
_DEAD = frozenset({"revoked", "refresh_failed", "expired"})


def google_account(id_token: str | None) -> str | None:
    """The ``sub`` of the ID token Google's token endpoint returned (read
    unverified: it came straight from Google over TLS, OIDC Core 3.1.3.7)."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return str(claims["sub"]) or None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def _ready(conn: SocialConnection, now: datetime) -> bool:
    expires = conn.token_expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return bool(expires and expires > now + timedelta(minutes=5))


def _consent(row: SocialConnection) -> str | None:
    return json.loads(row.platform_auth_meta or "{}").get("consent")


def _dead_grant(response: httpx.Response, body=None) -> bool:
    """Google's token endpoint ended the grant for good (``invalid_grant``). The
    ``error`` is read only when it is a string: any other body is no answer."""
    if response.status_code not in (400, 401):
        return False
    if body is None:
        try:
            body = response.json()
        except ValueError:
            return False
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, str) and error in DEAD_GRANT_ERRORS


def _unavailable() -> CodedHTTPException:
    return CodedHTTPException(503, detail="Google token refresh is unavailable.", code="token_check_unavailable")


@dataclass(frozen=True)
class GoogleConnect:
    """One network's Google OAuth client: its scopes, credentials, callback and codes.

    ``credentials`` and ``redirect_uri`` are read at call time (settings may change).
    """

    platform: str
    #: What the grant must hold (``openid`` is asked beside them).
    scopes: tuple[str, ...]
    credentials: Callable[[], dict[str, str]]
    redirect_uri: Callable[[], str]
    state_prefix: str
    #: The codes the routes answer (the front branches on these, never on detail).
    state_invalid: str
    exchange_failed: str
    #: The refusal when the user unticked a scope Google offered (its ``missing`` scopes).
    declined: Callable[[list[str]], CodedHTTPException]
    #: Called with the rows a dead grant (``invalid_grant``) just marked revoked,
    #: before the commit: a network that must forget their data at once does it
    #: here (YouTube: ``connectors/youtube_data.forget_revoked``).
    on_revoked: Callable[[Session, list[SocialConnection]], None] | None = None

    # ------------------------------------------------------------------ consent

    def auth_url(self, user_id) -> dict:
        client_id = self.credentials()["client_id"]
        attempt = oauth_attempts.new_attempt("connect")
        state = issue_state(self.state_prefix, user_id, attempt)
        query = urlencode({
            "client_id": client_id, "redirect_uri": self.redirect_uri(),
            "response_type": "code", "scope": " ".join(("openid", *self.scopes)), "access_type": "offline",
            "prompt": "consent", "include_granted_scopes": "true", "state": state,
        })
        oauth_attempts.capture_started(attempt, platform=self.platform, distinct_id=user_id)
        return {"auth_url": f"{AUTHORIZE_URL}?{query}", "state": state}

    def consume(self, user_id, state: str) -> None:
        try:
            consume_state(self.state_prefix, user_id, state)
        except HTTPException as exc:
            raise CodedHTTPException(
                400, detail="This connection link expired or was not started here. Please try connecting again.",
                code=self.state_invalid,
            ) from exc

    async def exchange_code(self, client: httpx.AsyncClient, code: str) -> dict:
        """The code's grant: ``access_token``, ``refresh_token``, ``expires_in``, ``scopes``, ``consent``."""
        response = await client.post(TOKEN_URL, data={
            **self.credentials(), "code": code, "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri(),
        })
        try:
            grant = response.json()
        except ValueError:
            grant = {}
        if not response.is_success or not grant.get("access_token"):
            raise CodedHTTPException(400, detail="Google did not complete the sign-in. Connect again.",
                                     code=self.exchange_failed, fields={"provider_code": grant.get("error")})
        scopes = (grant.get("scope") or "").split()
        missing = [scope for scope in self.scopes if scope not in scopes]
        if missing:
            # Revoke every declined grant (it would stay at Google and merge into the next consent). Safe with
            # no account named too: include_granted_scopes merges a live grant of ours into this answer, so
            # an answer missing our scopes means no live grant of ours exists to be killed.
            self._revoke_unused(grant, whole=False)
            oauth_attempts.note_failure(oauth_attempts.REASON_REFUSED)
            raise self.declined(missing)
        if not grant.get("refresh_token"):
            self._revoke_unused(grant)
            raise CodedHTTPException(400, detail="Google did not complete the sign-in. Connect again.",
                                     code=self.exchange_failed, fields={"provider_code": "no_refresh_token"})
        return {"access_token": grant["access_token"], "refresh_token": grant["refresh_token"],
                "expires_in": int(grant.get("expires_in") or 3600), "scopes": scopes,
                "consent": google_account(grant.get("id_token")) or secrets.token_urlsafe(12)}

    def _revoke_unused(self, grant: dict, *, whole: bool = True) -> None:
        """Revoke a grant we will not keep, durably (``connector_revoke``): ``revoke_if_last``
        ends it only when no row of its Google account is left. ``whole``: it has all our
        scopes, so it may be a live grant of ours answered again, and an answer that names
        no account is left alone."""
        from app.services.connector_revoke import RevokeTarget, enqueue_revoke

        consent = google_account(grant.get("id_token"))
        if consent or not whole:
            enqueue_revoke(RevokeTarget(
                connection_id="unused grant", platform=self.platform, auth_version=None, access_token=None,
                refresh_token=grant.get("refresh_token") or grant["access_token"],
                platform_auth_meta=json.dumps({"consent": consent} if consent else {}),
            ))

    # ------------------------------------------------------------------ rows

    def consent_rows(self, db: Session, consent: str | None, user_id=None) -> list[SocialConnection]:
        """The rows of one Google account's consent (they share its fate at Google).
        ``platform_auth_meta`` is encrypted, so it is read row by row, never matched in SQL."""
        if not consent:
            return []
        query = db.query(SocialConnection).filter(SocialConnection.platform == self.platform)
        if user_id is not None:
            query = query.filter(SocialConnection.user_id == user_id)
        return [row for row in query.all() if _consent(row) == consent]

    def revoke_if_last(self, platform_auth_meta: str | None, refresh_token: str | None, timeout: float) -> None:
        """Revoke a deleted row's token once no row of the same Google account's
        consent is left (Google's revoke ends them all). Raises on a failed call;
        the caller swallows and logs it.

        A reconnect of the same Google account can commit between the check and
        the revoke, holding a token of the grant just ended. No lock closes that
        (its code was spent before the consent is known), so the consent's rows
        are read again after the revoke and each one Google now refuses
        (``invalid_grant``) is marked revoked (``_revoke_grant``): it asks for a
        reconnect instead of failing silently at its next publish."""
        consent = json.loads(platform_auth_meta or "{}").get("consent")
        if not refresh_token:
            return
        if consent:
            from app.database import SessionLocal

            with SessionLocal() as db:
                others = self.consent_rows(db, consent)
                db.commit()
            if others:
                return
        from app.services.connector_revoke import provider_code, raise_if_transient

        response = httpx.post(REVOKE_URL, data={"token": refresh_token}, timeout=timeout)
        raise_if_transient(response)  # 5xx / 429: the revoke task tries again
        # 400 invalid_token: already revoked (another row of the grant went first).
        if response.status_code > 400:
            # Any other 4xx is final: no retry turns it into a revoke.
            logger.error("%s: token revoke returned %d: %s", self.platform, response.status_code,
                         provider_code(response))
            return
        if consent:
            self._settle_late_rows(consent, timeout)

    def _settle_late_rows(self, consent: str, timeout: float) -> None:
        """The consent's rows committed after ``revoke_if_last``'s check: one whose
        grant the revoke ended is marked revoked. Best effort (the revoke is done)."""
        from app.database import SessionLocal

        try:
            with SessionLocal() as db:
                late = [(row.id, row.refresh_token) for row in self.consent_rows(db, consent) if row.refresh_token]
                db.commit()
                for row_id, token in late:
                    response = httpx.post(TOKEN_URL, timeout=timeout, data={
                        **self.credentials(), "grant_type": "refresh_token", "refresh_token": token,
                    })
                    if not _dead_grant(response):
                        continue
                    row = db.get(SocialConnection, row_id, with_for_update=True, populate_existing=True)
                    if row is not None and row.refresh_token == token:
                        self._revoke_grant(db, row)
                    else:
                        db.commit()
        except Exception as exc:  # noqa: BLE001 — the revoke went through; this only tidies a race
            logger.warning("%s: re-reading a revoked consent's rows failed: %s", self.platform, type(exc).__name__)

    # ------------------------------------------------------------------ refresh

    def _revoke_grant(self, db, conn: SocialConnection) -> None:
        """Mark ``conn`` (locked by the caller) and its consent's other rows that hold
        the same dead token revoked. Each sibling is locked and re-read first: a
        reconnect that gave it a new token meanwhile keeps it live. A sibling another
        transaction holds is skipped: it is mid-refresh with the same dead token and
        meets ``invalid_grant`` itself."""
        conn.token_status = "revoked"
        revoked = [conn]
        consent = _consent(conn)
        if consent:
            siblings = (
                db.query(SocialConnection)
                .filter(SocialConnection.platform == self.platform, SocialConnection.user_id == conn.user_id,
                        SocialConnection.id != conn.id)
                .with_for_update(skip_locked=True)
                .populate_existing()
                .all()
            )
            for row in siblings:
                # the same grant: the same dead token
                if _consent(row) == consent and row.refresh_token and row.refresh_token == conn.refresh_token:
                    row.token_status = "revoked"
                    revoked.append(row)
        if self.on_revoked is not None:
            self.on_revoked(db, revoked)
        db.commit()

    async def probe_grant(self, conn: SocialConnection, db) -> bool | None:
        """Ask Google whether a row's stored grant still lives, whatever its status
        (``ensure_token_fresh`` skips ``expired``/``refresh_failed`` rows, so a user's
        removal of Postory would never show on them). False: ``invalid_grant``, the
        grant's rows are revoked (``_revoke_grant``, ``on_revoked``). True: alive; the
        row is left as it is (a broken row still waits for its reconnect; the fresh
        access token is not kept). None: no definitive answer (network, 5xx, 429, any
        other error) or no refresh token: nothing changes."""
        refresh_token = conn.refresh_token
        if not refresh_token:
            return None
        db.commit()  # no transaction open across Google's call
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(TOKEN_URL, data={
                    **self.credentials(), "grant_type": "refresh_token", "refresh_token": refresh_token,
                })
            body = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        if _dead_grant(response, body):
            db.refresh(conn, with_for_update=True)
            if conn.refresh_token != refresh_token:  # a reconnect replaced the grant meanwhile
                db.commit()
                return None
            self._revoke_grant(db, conn)
            return False
        return True if response.is_success else None

    async def ensure_token_fresh(self, conn: SocialConnection, db) -> bool:
        """Whether the row's access token (an hour each) may be used now,
        refreshing it when due. ``invalid_grant`` (the user revoked Postory,
        changed their password, or the consent lapsed) marks the row and every
        other row holding the same token ``revoked``, which the reconnect alert
        (``tasks/connection_auth_alerts``) and the next Schedule read. Anything
        else that fails is a 503 ``token_check_unavailable``: try again."""
        if not conn.access_token or conn.token_status in _DEAD:
            return False
        now = datetime.now(timezone.utc)
        if _ready(conn, now):
            return True
        if not conn.refresh_token:
            conn.token_status = "expired"
            db.commit()
            return False
        refresh_token = conn.refresh_token
        db.commit()  # no transaction open across Google's call
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(TOKEN_URL, data={
                    **self.credentials(), "grant_type": "refresh_token", "refresh_token": refresh_token,
                })
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise _unavailable() from exc
        if not isinstance(body, dict):
            body = {}
        db.refresh(conn, with_for_update=True)
        if conn.refresh_token != refresh_token:  # a reconnect replaced the grant meanwhile
            usable = conn.token_status not in _DEAD and _ready(conn, now)
            db.commit()
            return usable
        if _dead_grant(response, body):
            self._revoke_grant(db, conn)
            return False
        if not response.is_success or not body.get("access_token"):
            db.rollback()
            raise _unavailable()
        conn.access_token = body["access_token"]
        conn.token_expires_at = now + timedelta(seconds=int(body.get("expires_in") or 3600))
        conn.token_refreshed_at = now
        conn.token_status = "valid"
        db.commit()
        return True
