"""Postory's app on each Mastodon server, registered on first use.

``POST /api/v1/apps`` (docs.joinmastodon.org/methods/apps/#create) answers a
``client_id`` and ``client_secret`` at once; there is no review. The pair is
kept per (server, redirect URI) in ``mastodon_apps`` and reused by every
connect to that server. An app registered with other scopes than a connect
now asks for is registered again (a server refuses scopes outside the app's).
A server that forgot the app (``invalid_client`` at the token exchange) has its
row dropped: the next connect registers anew (``forget``).
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.mastodon_app import MastodonApp
from app.services.mastodon.instance import instance_unreachable

logger = logging.getLogger(__name__)

CLIENT_NAME = "Postory"
WEBSITE = settings.public_origin()


def redirect_uri() -> str:
    """Where this deployment's connect comes back: its own front's callback page."""
    return f"{settings.frontend_url.rstrip('/')}/accounts/mastodon/callback"


def _stored(db: Session, host: str, redirect: str) -> MastodonApp | None:
    return (
        db.query(MastodonApp)
        .filter(MastodonApp.instance == host, MastodonApp.redirect_uri == redirect)
        .one_or_none()
    )


async def ensure_app(db: Session, http: httpx.AsyncClient, host: str, scopes: str) -> MastodonApp:
    """The app for ``host`` registered with ``scopes``: the stored one, else a
    new registration (stored before it is returned). No transaction is held
    across the call to the server."""
    redirect = redirect_uri()
    app = _stored(db, host, redirect)
    if app is not None and app.scopes == scopes:
        db.commit()
        return app
    db.commit()
    try:
        response = await http.post("/api/v1/apps", json={
            "client_name": CLIENT_NAME, "redirect_uris": redirect, "scopes": scopes, "website": WEBSITE,
        })
        body = response.json() if response.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        body = {}
    if not isinstance(body, dict) or not body.get("client_id") or not body.get("client_secret"):
        logger.warning("Mastodon: %s refused the app registration", host)
        raise instance_unreachable(host)
    app = _stored(db, host, redirect)
    if app is None:
        app = MastodonApp(instance=host, redirect_uri=redirect)
        db.add(app)
    app.client_id, app.client_secret, app.scopes = body["client_id"], body["client_secret"], scopes
    try:
        db.commit()
    except IntegrityError:
        # Another connect registered this server at the same moment: use its row.
        db.rollback()
        app = _stored(db, host, redirect)
        if app is None:
            raise
    db.refresh(app)
    return app


def forget(db: Session, app_id) -> None:
    """Drop an app the server no longer knows; the next connect registers anew."""
    db.query(MastodonApp).filter(MastodonApp.id == app_id).delete()
    db.commit()
