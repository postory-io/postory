"""Labels, folders, skills and files, both ways.

A record changed on one side is written to the other. Changed on both, the later edit stands: such a
record is small, and the side that loses shows the other's words at once.
"""

import hashlib
import logging
import tempfile
from typing import Optional
from uuid import UUID

from fastapi import HTTPException

from app.models.media_asset import MediaAsset
from app.models.sync import SyncAlias
from app.services.sync import documents, writing
from app.services.sync.journal import FOLDER, MEDIA, POST

from .client import CHUNK, FILE_STUCK, Refused
from .exchange import Exchange, theirs_age

logger = logging.getLogger(__name__)

#: Seconds until a record whose own parts were not there yet is read again.
SOON = 30


def _rev(x: Exchange, kind: str, doc: dict) -> str:
    return documents.rev(x.outgoing(kind, doc["content"]))


def _known(kind: str, content: dict, ids: dict) -> dict:
    """``content`` for the other side, with no folder or cover it does not have."""
    missing = {value for other, value in documents.named(kind, content) if (other, value) not in ids}
    return {
        key: None if isinstance(value, str) and value in missing else value
        for key, value in documents.translate(kind, content, ids).items()
    }


# From the cloud -----------------------------------------------------------------
def bring(x: Exchange, doc: dict) -> Optional[str]:
    """This copy's id of a cloud record, made here if it has none. None: it cannot be here."""
    kind = doc["kind"]
    known = x.ids_here([(kind, doc["id"])]).get((kind, doc["id"]))
    if known:
        return known
    try:
        return str(_write(x, doc, None))
    except (Refused, HTTPException) as no:
        if kind == MEDIA and isinstance(no, HTTPException):
            raise  # the library here is full, or takes no such file: a post without it is no such post
        if getattr(no, "code", None) == FILE_STUCK:
            raise  # its bytes are tried again later, and what needs it waits for them
        x.db.rollback()
        logger.info("A %s of the cloud could not be brought: %s", kind, getattr(no, "code", None))
        return None


def bring_needs(x: Exchange, doc: dict) -> None:
    for need in doc.get("needs") or []:
        bring(x, need)


def _write(x: Exchange, doc: dict, local_id: Optional[UUID]) -> UUID:
    """Write a cloud record here, over ``local_id`` or as a new one. Commits."""
    kind = doc["kind"]
    bring_needs(x, doc)
    content = _known(kind, doc["content"], x.ids_here(documents.named(kind, doc["content"])))
    if kind == MEDIA:
        local_id = local_id or _download(x, doc)
    local_id = writing.WRITERS[kind](x.db, x.user, local_id, content)
    x.db.commit()
    here = x.here(kind, local_id)
    x.pair(kind, local_id, doc["id"], _rev(x, kind, here) if here else None, doc["rev"])
    return local_id


def _download(x: Exchange, doc: dict) -> UUID:
    from app.services import media_library_uploads as uploads

    about = doc["file"]
    twin = x.db.query(MediaAsset.id).filter(
        MediaAsset.user_id == x.user.id, MediaAsset.content_etag == about["etag"], MediaAsset.file_size == about["size"],
        MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None),
    ).first() if about["etag"] else None
    if twin:
        return twin[0]
    x.before_transfer()
    with x.cloud.fetch_file(about["url"], about["size"], x.before_transfer) as body:
        asset, _duplicate = uploads.save_file(
            x.db, x.user, body, file_name=doc["content"]["name"], mime_type=about["mime"],
            source=doc["content"]["source"],
        )
    return asset.id


def take(x: Exchange, doc: dict) -> None:
    """One label, folder, skill or file of the cloud as it is now, or its delete."""
    kind, row = doc["kind"], x.alias_of(doc["kind"], doc["id"])
    here = x.here(kind, row.local_id) if row else None
    changed = here is not None and _rev(x, kind, here) != row.local_rev
    if doc.get("deleted"):
        if row is None:
            return
        if changed:  # edited here since: it lives, and goes there anew
            row.remote_id = row.remote_rev = row.local_rev = None
            x.look_again(row)
            return
        if here is not None:
            writing.delete(x.db, x.user, kind, row.local_id)
        x.drop(row)
        return
    if row is not None:
        if row.remote_rev == doc["rev"]:
            return
        if here is None:
            gone = x.deleted_here(kind, row.local_id)
            if row.local_rev is not None and (gone is None or gone.age < theirs_age(doc)):
                # Swept here, or deleted after that edit: ``give`` tells the cloud, as of this version.
                row.remote_rev = doc["rev"]
                x.look_again(row)
                return
            x.drop(row)
            row = None
        elif changed and _later_here(x, kind, row, doc):
            row.remote_rev = doc["rev"]
            x.look_again(row)
            return
    _write(x, doc, row.local_id if row else None)


def _later_here(x: Exchange, kind: str, row: SyncAlias, doc: dict) -> bool:
    from app.services.sync import journal

    mine = journal.change_of(x.db, x.user.id, kind, row.local_id)
    return mine is not None and mine.age < theirs_age(doc)


# To the cloud -------------------------------------------------------------------
def send(x: Exchange, kind: str, local_id: str) -> Optional[str]:
    """The cloud's id of a local record, made there if it has none. None: it is not here any more.
    Raises :class:`Refused` when the cloud does not take it."""
    known = x.ids_there([(kind, local_id)]).get((kind, local_id))
    return known or give(x, kind, local_id)


def send_needs(x: Exchange, kind: str, content: dict) -> None:
    """The records ``content`` names, there before it. A label, folder or cover the cloud refuses is left
    out of it; a post cannot go without its files, nor a folder without the one it is in."""
    for other, row_id in documents.named(kind, content):
        try:
            send(x, other, row_id)
        except Refused as no:
            x.refused(other, row_id, no.code, no.message)
            if (kind, other) in ((POST, MEDIA), (FOLDER, FOLDER)):
                raise


def give(x: Exchange, kind: str, local_id: str) -> Optional[str]:
    """Make the cloud hold a label, folder, skill or file as it is here: its id there."""
    row, here = x.alias(kind, local_id), x.here(kind, local_id)
    if here is None:
        if row is None:
            return None
        if row.remote_id is None:
            x.drop(row)
        elif x.deleted_here(kind, local_id):
            answer = x.push({"kind": kind, "id": str(row.remote_id), "key": str(local_id), "deleted": True,
                             "base_rev": row.remote_rev})
            if answer["status"] == "refused":
                raise _no(answer)
            if answer["status"] == "stale" and answer.get("doc"):
                # Changed there since this side last saw it: the later of the two stands (``take``).
                take(x, {**answer["doc"], "kind": kind})
                return None
            x.drop(row)
        return None
    if row is not None and row.remote_id and row.local_rev == _rev(x, kind, here):
        return str(row.remote_id)
    send_needs(x, kind, here["content"])
    remote_id, base = (str(row.remote_id), row.remote_rev) if row is not None and row.remote_id else (None, None)
    if kind == MEDIA and remote_id is None:
        there = _upload(x, here)
        remote_id, base = there["id"], there["rev"]
        x.pair(kind, local_id, remote_id, None, base)
    content = _known(kind, here["content"], x.ids_there(documents.named(kind, here["content"])))
    answer = x.push({
        "kind": kind, "id": remote_id, "key": str(local_id), "base_rev": base, "content": content})
    if answer["status"] == "refused":
        raise _no(answer)
    if answer["status"] == "stale" or not answer.get("doc"):
        if answer.get("doc"):
            take(x, {**answer["doc"], "kind": kind})
        row = x.alias(kind, local_id)
        if row is not None:
            x.look_again(row, SOON)
        return remote_id
    x.pair(kind, local_id, answer["id"], documents.rev(content), answer["doc"]["rev"])
    return answer["id"]


def _no(answer: dict) -> Refused:
    return Refused(409, answer["error"]["code"], answer["error"]["message"])


def _upload(x: Exchange, here: dict) -> dict:
    from app.services import r2_storage

    asset = x.db.get(MediaAsset, UUID(here["id"]))
    about = {
        "id": here["id"], "name": asset.file_name, "mime": asset.mime_type, "size": asset.file_size,
        "keep": bool(asset.keep_in_library), "source": asset.source if asset.source in ("upload", "ai", "post", "chat")
        else "upload",
    }
    key = asset.r2_key
    x.db.commit()  # no transaction across the transfer
    x.before_transfer()
    with tempfile.SpooledTemporaryFile(max_size=8 * CHUNK) as body:
        r2_storage.download_fileobj(key, body)
        body.seek(0)
        digest = hashlib.file_digest(body, "md5").hexdigest()
        return x.cloud.send_file({**about, "md5": digest}, body, x.before_transfer)


__all__ = ["bring", "bring_needs", "give", "send", "send_needs", "take"]
