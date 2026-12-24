"""Linking this copy to an account on Postory Cloud, and what its Settings show of it."""

import logging
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.config import settings
from app.models.install_owner import InstallOwner
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.sync import CloudLink, SyncAlias
from app.models.user import User
from app.services import ai_access, owner
from app.services.cloud_accounts import forget_offered
from app.services.coded_http_error import CodedHTTPException
from app.services.sync import documents, journal

from . import accounts
from .client import THIS_MACHINE, Cloud, Refused, Unreachable
from .sync import kick

logger = logging.getLogger(__name__)

NOT_LINKED = "cloud_not_linked"
FROM_SETTINGS = "cloud_link_from_settings"
IN_CLEAR = "cloud_url_in_clear"


def get(db: Session, user_id) -> Optional[CloudLink]:
    return db.get(CloudLink, user_id, populate_existing=True)


def _required(db: Session, user_id) -> CloudLink:
    link = get(db, user_id)
    if link is None:
        raise CodedHTTPException(409, "This copy is not linked to Postory Cloud.", code=NOT_LINKED)
    return link


def _refuse_in_clear(url: str) -> None:
    """The key goes with every call: never over plain http to another machine."""
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in THIS_MACHINE):
        raise CodedHTTPException(
            422, "POSTORY_CLOUD_URL must start with https://, or the key would be sent unprotected.", code=IN_CLEAR)


def _hello(url: str, key: str, was: Optional[str] = None) -> dict:
    """``was``: the key this copy worked with until now. What it queued there goes on under the new one."""
    about = {"url": settings.frontend_url, "version": settings.app_version, **({"was": was} if was else {})}
    try:
        return Cloud(url, key).call("POST", "/link", json=about)
    except Unreachable as no:
        raise CodedHTTPException(502, "Postory Cloud could not be reached. Try again.", code=no.code) from no
    except Refused as no:
        if no.code == "http_404":  # the address has no copy API: not Postory Cloud, or one that takes no copies yet
            raise CodedHTTPException(422, "This address is not Postory Cloud.", code="cloud_not_postory") from no
        raise CodedHTTPException(422, no.message, code=no.code) from no


def connect(db: Session, user: User, key: str, *, from_env: bool = False) -> CloudLink:
    """Link the user to the account ``key`` belongs to, or give the link a new key. Commits."""
    url, key = settings.postory_cloud_url.rstrip("/"), key.strip()
    if not from_env and key_in_settings():
        _refuse_settings()
    _refuse_in_clear(url)
    link = get(db, user.id)
    if link is not None and link.from_env and not from_env:
        _refuse_settings()
    was = link.key if link is not None and link.url == url and link.key != key else None
    db.commit()  # no transaction across the call
    hello = _hello(url, key, was)
    link = get(db, user.id)
    if link is not None and (link.url != url or not _same_account((link.state or {}).get("account"), hello["account"])):
        _end(db, user, link)  # another account: nothing of the first is this one's
        link = None
    if link is None:
        # What this copy already holds goes to that account only once the user turns content sync on.
        link = CloudLink(user_id=user.id, url=url, key=key, state={}, sync_content=not _holds_content(db, user.id),
                         use_ai=True)
        db.add(link)
    link.key, link.from_env, link.error_code, link.error_at = key, from_env, None, None
    link.state = {**(link.state or {}), "account": hello["account"], "version": settings.app_version}
    db.commit()
    forget_offered(user.id)
    journal.start(db, user.id)
    accounts.sync(db, user, link, hello["accounts"])
    ai_access.renew(db, now=True)
    kick(db, user.id)
    return get(db, user.id)


def _holds_content(db: Session, user_id) -> bool:
    return any(db.query(model.id).filter(model.user_id == user_id).first() is not None for model in (Post, MediaAsset))


def _same_account(had: Optional[dict], now: dict) -> bool:
    """Whether a key is for the account linked before: by its id there, by its email for a link made
    before the cloud said its id."""
    had = had or {}
    if had.get("id") and now.get("id"):
        return had["id"] == now["id"]
    return had.get("email") == now.get("email")


def key_in_settings() -> bool:
    """Whether the server links its owner by POSTORY_CLOUD_KEY: then no one links by hand, so the two never cross."""
    return bool((settings.postory_cloud_key or "").strip())


def _refuse_settings() -> None:
    raise CodedHTTPException(
        409, "This copy's link to Postory Cloud is set by POSTORY_CLOUD_KEY in the server's .env file. Change it there.",
        code=FROM_SETTINGS)


def choose(db: Session, user: User, *, use_ai: Optional[bool] = None, sync_content: Optional[bool] = None) -> CloudLink:
    link = _required(db, user.id)
    if use_ai is not None:
        link.use_ai = use_ai
    if sync_content is not None and sync_content != link.sync_content:
        link.sync_content = sync_content
        # What was passed over while it was off is read from the beginning.
        link.pull_cursor = link.push_cursor = None
        link.state = {**(link.state or {}), "behind": sync_content}
    db.commit()
    ai_access.renew(db, now=True)
    kick(db, user.id)
    return get(db, user.id)


def sync_now(db: Session, user: User) -> None:
    _required(db, user.id)
    kick(db, user.id)


def disconnect(db: Session, user: User) -> None:
    """End the link. Everything already here stays; what waits in the cloud's queue still goes out there."""
    link = _required(db, user.id)
    if link.from_env:
        _refuse_settings()
    _end(db, user, link)


def _end(db: Session, user: User, link: CloudLink) -> None:
    cloud = Cloud(link.url, link.key)
    for row_id in accounts.mirrors(db, user.id):
        accounts.drop(db, user.id, row_id)
    db.delete(link)
    journal.stop(db, user.id)
    db.commit()
    forget_offered(user.id)
    ai_access.renew(db, now=True)
    try:
        cloud.call("DELETE", "/link")
    except (Unreachable, Refused):
        logger.info("Postory Cloud was not told of an ended link")


def view(db: Session, user: User) -> dict:
    """The link as Settings and ``GET /me`` show it."""
    link = get(db, user.id)
    ai = {"ai_choice": owner.is_owner(db, user.id), "own_ai_key": ai_access.own_openrouter(),
          "open_registration": settings.registration_enabled, "key_in_settings": key_in_settings()}
    if link is None:
        return {"linked": False, "url": settings.postory_cloud_url.rstrip("/"), **ai}
    state = link.state or {}
    refused = db.query(SyncAlias).filter(
        SyncAlias.user_id == user.id, SyncAlias.error_code.isnot(None)).order_by(SyncAlias.retry_at.desc())
    return {
        "linked": True, "url": link.url, **ai, "from_env": link.from_env, "account": state.get("account"),
        "accounts": sorted(
            ({"id": row_id, **about} for row_id, about in (state.get("accounts") or {}).items()),
            key=lambda row: (row["platform"], row["username"] or "", row["id"])),
        "use_ai": link.use_ai, "sync_content": link.sync_content, "linked_at": link.linked_at,
        "synced_at": link.synced_at, "catching_up": bool(link.sync_content and state.get("behind")), "error": link.error_code, "error_at": link.error_at,
        "refused_count": refused.count(), "refused": [_refused(db, user, row) for row in refused.limit(20)],
    }


def _refused(db: Session, user: User, row: SyncAlias) -> dict:
    doc = documents.load(db, user.id, row.kind, [row.local_id]).get(row.local_id)
    content = doc["content"] if doc else {}
    title = content["parts"][0]["text"] if row.kind == journal.POST and doc else content.get("name")
    return {
        "kind": row.kind, "id": str(row.local_id), "title": (title or "")[:120] or None, "code": row.error_code,
        "message": row.error_message,
    }


def follow_settings(db: Session) -> None:
    """The owner is linked by POSTORY_CLOUD_KEY, when the server has one. Never raises."""
    from app.services.task_redis import get_redis

    key = (settings.postory_cloud_key or "").strip()
    try:
        owner = db.get(InstallOwner, 1)
        user = db.get(User, owner.user_id) if owner and owner.user_id else None
        link = get(db, user.id) if user else None
        if user is None or (link is not None and link.from_env and link.key == key):
            return
        if not key:
            if link is not None and link.from_env:
                _end(db, user, link)
            return
        # A key the cloud refuses is asked about again every five minutes, not every tick.
        if get_redis().set("cloud-link:from-settings", "1", nx=True, ex=300):
            connect(db, user, key, from_env=True)
    except CodedHTTPException as no:
        db.rollback()
        logger.warning("POSTORY_CLOUD_KEY was not accepted: %s", no.detail)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.error("The link from POSTORY_CLOUD_KEY could not be made", exc_info=True)


__all__ = ["choose", "connect", "disconnect", "follow_settings", "get", "key_in_settings", "sync_now", "view"]
