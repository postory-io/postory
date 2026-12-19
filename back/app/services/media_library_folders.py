"""Folder organisation changes metadata only; the library owns storage and quota.

Deleting a folder deletes it and every folder inside it (``fk_media_folders_parent``
cascades) and never a file: the files in them go to the library root, unranked
(newest first there), as a move to it would.
"""

from typing import Literal
from uuid import UUID

from fastapi import status
from sqlalchemy import bindparam, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import ARRAY, UUID as PGUUID, insert
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.services.coded_http_error import CodedHTTPException


def require_folder(db: Session, user_id: UUID, folder_id: UUID | None) -> None:
    if folder_id is None:
        return
    owned = db.scalar(select(MediaFolder.id).where(MediaFolder.id == folder_id, MediaFolder.user_id == user_id))
    if owned is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "Folder not found", code="media_folder_not_found")


def list_folders(db: Session, user_id: UUID) -> list[MediaFolder]:
    return list(db.scalars(select(MediaFolder).where(MediaFolder.user_id == user_id)).all())


def folder_counts(db: Session, user_id: UUID) -> dict[UUID | None, int]:
    """How many files opening each folder shows, in one query: its own live
    files (not those of the folders inside it); ``None`` is General, the
    unfiled root. Folders with no file are absent."""
    from app.services.media_library import _live

    rows = _live(db, user_id).with_entities(MediaAsset.folder_id, func.count()).group_by(MediaAsset.folder_id)
    return {folder_id: count for folder_id, count in rows}


def folder_sort_order(columns):
    return (columns.sort_rank.asc().nulls_first(), columns.created_at.desc(), columns.id.desc())


def _folder_exists() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_409_CONFLICT, "A folder with that name already exists here.", code="media_folder_exists",
    )


def create_folder(db: Session, user_id: UUID, parent_id: UUID | None, name: str) -> MediaFolder:
    require_folder(db, user_id, parent_id)
    statement = (
        insert(MediaFolder).values(user_id=user_id, parent_id=parent_id, name=name)
        .on_conflict_do_nothing(index_elements=[MediaFolder.user_id, MediaFolder.parent_id, func.lower(MediaFolder.name)])
        .returning(MediaFolder)
    )
    folder = db.scalar(statement)
    if folder is None:
        raise _folder_exists()
    db.commit()
    return folder


def ensure_top_folder(db: Session, user_id: UUID, name: str) -> UUID:
    """The id of the user's top-level folder of this name (any case), made if missing; concurrent callers get the
    one folder (the insert yields to ``uq_media_folders_sibling_name``, then the read finds the winner's). Flushes;
    the caller commits."""
    name = " ".join(name.split())[:100] or "Connector"
    db.execute(
        insert(MediaFolder).values(user_id=user_id, parent_id=None, name=name)
        .on_conflict_do_nothing(index_elements=[MediaFolder.user_id, MediaFolder.parent_id, func.lower(MediaFolder.name)])
    )
    return db.scalar(select(MediaFolder.id).where(
        MediaFolder.user_id == user_id, MediaFolder.parent_id.is_(None), func.lower(MediaFolder.name) == name.lower(),
    ))


def rename_folder(db: Session, user_id: UUID, folder_id: UUID, name: str) -> MediaFolder:
    """Rename one of the user's folders; a sibling of that name (any case) answers 409."""
    folder = db.scalar(
        select(MediaFolder).where(MediaFolder.id == folder_id, MediaFolder.user_id == user_id).with_for_update()
    )
    if folder is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "Folder not found", code="media_folder_not_found")
    if folder.name == name:
        db.commit()
        return folder
    folder.name = name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _folder_exists() from None
    return folder


def delete_folder(db: Session, user_id: UUID, folder_id: UUID) -> int:
    """Delete a folder and the folders inside it; their files go to the library
    root, unranked. Never deletes a file or changes the room. How many files moved."""
    _lock_folder_write(db, user_id, folder_id)
    tree = select(MediaFolder.id).where(MediaFolder.id == folder_id).cte("tree", recursive=True)
    tree = tree.union_all(
        select(MediaFolder.id).where(MediaFolder.user_id == user_id, MediaFolder.parent_id == tree.c.id)
    )
    # Every file in the tree, deleted ones too, locked in bulk delete's id order.
    rows = db.execute(
        select(MediaAsset.id, MediaAsset.deleted_at.is_(None) & (MediaAsset.status == "uploaded"))
        .where(MediaAsset.user_id == user_id, MediaAsset.folder_id.in_(select(tree.c.id)))
        .order_by(MediaAsset.id)
        .with_for_update()
    ).all()
    if rows:
        db.execute(
            update(MediaAsset).where(MediaAsset.id.in_([row[0] for row in rows])).values(folder_id=None, sort_rank=None),
            execution_options={"synchronize_session": False},
        )
    db.execute(delete(MediaFolder).where(MediaFolder.id == folder_id, MediaFolder.user_id == user_id))
    db.commit()
    # Only the library's own files count as moved; a deleted one's row moves unseen.
    return sum(1 for _, live in rows if live)


def move_assets(db: Session, user_id: UUID, asset_ids: list[UUID], folder_id: UUID | None) -> None:
    """Move every requested live asset or none, with the same lock order as bulk delete."""
    _lock_folder_write(db, user_id, folder_id)
    ids = set(asset_ids)
    assets = db.scalars(
        select(MediaAsset)
        .where(
            MediaAsset.id.in_(ids), MediaAsset.user_id == user_id,
            MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
        )
        .order_by(MediaAsset.id)
        .with_for_update()
    ).all()
    if len(assets) != len(ids):
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "A selected file could not be found.", code="media_move_file_not_found")
    for asset in assets:
        if asset.folder_id != folder_id:
            asset.folder_id = folder_id
            asset.sort_rank = None
    db.commit()


def _lock_folder_write(db: Session, user_id: UUID, folder_id: UUID | None) -> None:
    # The library imports folder helpers for listing, so reuse its quota/write lock lazily.
    from app.services.media_library import _lock_library

    _lock_library(db, user_id)
    require_folder(db, user_id, folder_id)


def reorder_assets(
    db: Session,
    user_id: UUID,
    folder_id: UUID | None,
    asset_ids: list[UUID],
    anchor_id: UUID,
    placement: Literal["before", "after"],
) -> None:
    """Place the selected block around an anchor in the same folder."""
    moving = set(asset_ids)
    if anchor_id in moving:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Choose a file outside the selection as the destination.",
            code="media_reorder_invalid_anchor",
        )

    _lock_folder_write(db, user_id, folder_id)
    # Acquire locks in bulk delete's ID order, independently of the display order.
    locked = (
        select(MediaAsset.id, MediaAsset.sort_rank, MediaAsset.created_at)
        .where(
            MediaAsset.user_id == user_id, MediaAsset.folder_id == folder_id,
            MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
        )
        .order_by(MediaAsset.id)
        .with_for_update()
        .cte()
    )
    current = list(db.scalars(select(locked.c.id).order_by(*folder_sort_order(locked.c))))
    if not (moving | {anchor_id}).issubset(current):
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "A selected file could not be found.", code="media_reorder_file_not_found",
        )

    rest = [asset_id for asset_id in current if asset_id not in moving]
    block = [asset_id for asset_id in current if asset_id in moving]
    index = rest.index(anchor_id) + (1 if placement == "after" else 0)
    ordered = rest[:index] + block + rest[index:]
    # Written even when the placement matches the implicit order (unranked files by
    # date): the user set this order, so files that land here later show before it.
    # Rows already at their position are not touched.
    positions = (
        func.unnest(bindparam("ordered_ids", type_=ARRAY(PGUUID(as_uuid=True))))
        .table_valued("id", with_ordinality="position")
        .render_derived()
    )
    db.execute(
        update(MediaAsset)
        .where(MediaAsset.id == positions.c.id, MediaAsset.sort_rank.is_distinct_from(positions.c.position))
        .values(sort_rank=positions.c.position),
        {"ordered_ids": ordered},
        execution_options={"synchronize_session": False},
    )
    db.commit()
