"""The library files the user's skills hold as covers: one SQL condition for every reader
(as ``element_files`` for the elements).

A held file is never removed by automatic cleanup (``media_retention``'s periods,
``plan_limits.storage``'s room), and its delete is confirmed first
(``media_library.delete_asset``). Models only: the media services import it.
"""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.skill import Skill


def _holds():
    """SQL, per (``Skill``, ``MediaAsset``): the file is the skill's cover."""
    return and_(Skill.user_id == MediaAsset.user_id, Skill.cover_asset_id == MediaAsset.id)


def held_by_skill():
    """SQL, per ``MediaAsset`` row: a skill of its owner holds the file as its cover."""
    return select(Skill.id).where(_holds()).correlate(MediaAsset).exists()


def skills_using(db: Session, asset_ids: list[UUID]) -> dict[UUID, list[dict]]:
    """The skills each file is the cover of, ``{id, name}`` in the user's order; a file
    that is none's is left out."""
    if not asset_ids:
        return {}
    rows = db.execute(
        select(MediaAsset.id, Skill.id, Skill.name)
        .join(Skill, _holds())
        .where(MediaAsset.id.in_(asset_ids))
        .order_by(Skill.order, Skill.created_at, Skill.id)
    )
    used: dict[UUID, list[dict]] = {}
    for asset_id, skill_id, name in rows:
        used.setdefault(asset_id, []).append({"id": str(skill_id), "name": name})
    return used


def live_images(db: Session, user_id: UUID, asset_ids: Iterable[UUID | None]) -> dict[UUID, MediaAsset]:
    """The user's live, confirmed images among ``asset_ids``, by id (one query)."""
    ids = {i for i in asset_ids if i is not None}
    if not ids:
        return {}
    rows = db.query(MediaAsset).filter(
        MediaAsset.id.in_(ids), MediaAsset.user_id == user_id, MediaAsset.media_type == "image",
        MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None),
    )
    return {asset.id: asset for asset in rows}


__all__ = ["held_by_skill", "live_images", "skills_using"]
