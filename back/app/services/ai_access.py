"""Whose keys an AI call goes out on, and where to: this server's own, or the owner's Postory Cloud account.

A provider's own key in the settings always wins. Without one, a copy whose owner linked it to Postory
Cloud asks there (``/api/copy/ai``): the same requests as the provider's, paid with the account's credits,
for everyone on this server, so not while anyone may sign up here (REGISTRATION_ENABLED). The way there is a day's pass, kept in Redis and renewed by the sync's clock,
so the process that runs the agent never holds the link's key.

A file a provider fetches (a clip, a photo, a sound) goes there too when that provider's AI does: the cloud takes no
address but its own, made for a file the copy put into the account (:func:`cloud_file`). A worker does that with the
link's key, as the sync does.
"""

import json
import logging
import time
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.edition import CLOUD

logger = logging.getLogger(__name__)

EXA_URL = "https://api.exa.ai"
FAL_QUEUE_URL = "https://queue.fal.run"

_PASS = "cloud-link:ai"
#: Moves on each drop, so a renewal under way when the owner changed never writes the former owner's pass back.
_TURN = "cloud-link:ai:turn"
#: A pass lives a day. It is renewed every hour, so one the cloud no longer knows heals on its own.
RENEW_AFTER = 3600
#: The pass last read, gone on with only while Redis cannot be read.
_seen: tuple[float, Optional[dict]] = (0.0, None)


@dataclass(frozen=True)
class Access:
    key: str
    url: str
    #: Through the owner's Postory Cloud account.
    cloud: bool = False


def _stored() -> Optional[dict]:
    from app.services.task_redis import get_redis

    raw = get_redis().get(_PASS)
    held = json.loads(raw) if raw else None
    return held if held and held["expires_at"] > time.time() else None


def _pass() -> Optional[dict]:
    """The cloud's pass, if there is one. Never raises."""
    global _seen
    if CLOUD or settings.registration_enabled:  # strangers who sign up must not spend the owner's credits
        return None
    # Read at every call, never remembered: after an owner hand-over (drop) no process may go on with the former
    # owner's pass. A Redis read is nothing beside the AI call it opens.
    _, held = _seen
    try:
        held = _stored()
    except Exception:  # noqa: BLE001 - Redis away: go on with what was read last
        logger.warning("The Postory Cloud AI pass could not be read", exc_info=True)
    _seen = (time.monotonic(), held)
    return held if held and held["expires_at"] > time.time() else None


def _access(own_key: Optional[str], own_url: str, path: str) -> Optional[Access]:
    if own_key:
        return Access(own_key, own_url)
    held = _pass()
    return Access(held["token"], held["url"] + path, cloud=True) if held else None


def own_openrouter() -> bool:
    """Whether the server has its own OpenRouter key, which goes before the cloud's."""
    return bool(settings.openrouter_api_key)


def media_standin() -> Optional[str]:
    """The address of the stand-in that makes this server's pictures and videos (``AI_MEDIA_BASE_URL``, a development
    stack's), None for the providers themselves — always in production."""
    if not settings.ai_media_base_url or settings.environment.strip().lower() in {"production", "prod"}:
        return None
    return settings.ai_media_base_url.rstrip("/")


def media_headers() -> dict[str, str]:
    """What tells the stand-in that a person on the site asked for this picture or video: it makes theirs at the
    provider, for real. Empty with no stand-in, for a test and for anything unknown."""
    from app.request_context import by_person_var

    return {"X-Postory-Person": "1"} if media_standin() and by_person_var.get() else {}


def openrouter() -> Optional[Access]:
    return _access(settings.openrouter_api_key, settings.openrouter_base_url.rstrip("/"), "/v1")


def openrouter_media() -> Optional[Access]:
    """OpenRouter for a picture or a video: its stand-in's address where there is one."""
    if standin := media_standin():
        return Access(settings.openrouter_api_key or "stand-in", f"{standin}/api/v1")
    return openrouter()


def fal() -> Optional[Access]:
    """``url`` is the queue's."""
    if standin := media_standin():
        return Access(settings.fal_key or "stand-in", f"{standin}/fal")
    return _access(settings.fal_key, FAL_QUEUE_URL, "/fal/queue")


def through_cloud(provider: str) -> bool:
    """Whether ``provider``'s AI (``fal`` or ``openrouter``) goes through Postory Cloud now."""
    access = fal() if provider == "fal" else openrouter()
    return access is not None and access.cloud


def prices(provider: str) -> Optional[dict]:
    """The price sheet of the server ``provider``'s AI goes through now (``ai_price_sheet``): every card's prices in
    credits, as Postory Cloud gives them with its pass; None on this server's own key. A copy shows those prices, so
    a clip the cloud charges for never reads free here."""
    held = _pass() if through_cloud(provider) else None
    sheet = held.get("prices") if held else None
    return sheet if isinstance(sheet, dict) else ({} if held else None)


def cloud_files(provider: str) -> bool:
    """Whether a file only this server holds reaches ``provider`` through Postory Cloud (:func:`cloud_file`): its AI
    goes there, which reads no other address; or no fal key here can put the file on fal's storage while the cloud's
    pass is held."""
    return through_cloud(provider) or (not settings.fal_key and _pass() is not None)


def cloud_file(path: str, mime: str, name: str) -> str:
    """The file at ``path`` put into the owner's Postory Cloud account (``/api/copy/files``: the account's size cap,
    in parts when large; not kept in its library) and the short-lived https address the cloud made for it, the only
    kind its AI reads. Bytes it already holds are not sent again. Raises ``LookupError`` (no link, or no pass of
    this owner's link),
    ``cloud_link.client.Refused`` or ``Unreachable``."""
    import hashlib
    import os
    import uuid

    from app.database import SessionLocal
    from app.models.install_owner import InstallOwner
    from app.models.sync import CloudLink
    from app.services.cloud_link import client

    with SessionLocal() as db:
        owner = db.get(InstallOwner, 1)
        link = db.get(CloudLink, owner.user_id) if owner and owner.user_id else None
        if link is None:
            raise LookupError("This copy is not linked to Postory Cloud")
        url, key = link.url, link.key
        whose = _whose(owner.user_id, key)
    # Only to the account whose pass chose the cloud: after an owner hand-over the bytes never reach the new
    # owner's account on the former one's call, nor the former's on the new one's.
    held = _pass()
    if held is None or held.get("whose") != whose:
        raise LookupError("The Postory Cloud pass is not this owner's link")
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    about = {"id": str(uuid.uuid4()), "name": name[:255] or "file", "mime": mime, "size": os.path.getsize(path),
             "md5": digest.hexdigest(), "keep": False, "source": "upload"}
    cloud = client.Cloud(url, key)
    with open(path, "rb") as fh:
        doc = cloud.send_file(about, fh)
    return cloud.file_url(doc["id"])


def exa() -> Optional[Access]:
    return _access(settings.exa_ai_api_key, EXA_URL, "/exa")


def _whose(user_id, key: str) -> str:
    """Which owner and link a pass was made for, without the key itself."""
    import hashlib

    return hashlib.sha256(f"{user_id}:{key}".encode()).hexdigest()[:24]


def drop() -> None:
    """End the pass now (the owner changed)."""
    global _seen
    from app.services.task_redis import get_redis

    get_redis().incr(_TURN)
    get_redis().delete(_PASS)
    _seen = (0.0, None)


def _keep(value: dict, turn) -> None:
    """Store a pass unless the owner changed since ``turn`` was read."""
    import redis

    from app.services.task_redis import get_redis

    with get_redis().pipeline() as pipe:
        try:
            pipe.watch(_TURN)
            if pipe.get(_TURN) != turn:
                return
            pipe.multi()
            pipe.set(_PASS, json.dumps(value), ex=max(1, int(value["expires_at"] - time.time())))
            pipe.execute()
        except redis.WatchError:
            return


def renew(db: Session, *, now: bool = False) -> None:
    """Keep the pass the owner's link gives, or end it with the link. ``now``: the link has just changed.
    Never raises."""
    global _seen
    from app.models.install_owner import InstallOwner
    from app.models.sync import CloudLink
    from app.services.cloud_link import client
    from app.services.task_redis import get_redis

    try:
        turn = get_redis().get(_TURN)  # read before the owner, so a change after it is seen
        owner = db.get(InstallOwner, 1)
        link = db.get(CloudLink, owner.user_id, populate_existing=True) if owner and owner.user_id else None
        # Strangers who sign up must not spend the owner's credits.
        wanted = (link.url, link.key) if link is not None and link.use_ai and not settings.registration_enabled else None
        whose = _whose(owner.user_id, link.key) if wanted else None
        db.rollback()  # no transaction across the call
        held = _stored()
        if wanted is None:
            if held:
                get_redis().delete(_PASS)
            _seen = (0.0, None)
            return
        if held and held.get("whose") != whose:
            # Another owner's or another link's pass: never used for this one.
            get_redis().delete(_PASS)
            _seen, held = (0.0, None), None
        if held and not now and time.time() - held["made_at"] < RENEW_AFTER:
            return
        # One that fails is asked for again in a minute, not at every tick.
        if not now and not get_redis().set(f"{_PASS}:asked", "1", nx=True, ex=60):
            return
        url, key = wanted
        try:
            answer = client.Cloud(url, key).call("POST", "/ai-token")
        except client.Unreachable:
            return
        except client.Refused as no:
            if no.status in (401, 403):
                get_redis().delete(_PASS)
            return
        value = {
            "token": answer["token"], "url": f"{url}/api/copy/ai", "expires_at": answer["expires_at"],
            "made_at": time.time(), "whose": whose, "prices": answer.get("prices"),
        }
        _keep(value, turn)
        _seen = (0.0, None)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.error("The Postory Cloud AI pass could not be renewed", exc_info=True)


__all__ = ["Access", "cloud_file", "cloud_files", "drop", "exa", "fal", "media_headers", "media_standin", "openrouter", "openrouter_media", "prices", "renew", "through_cloud"]
