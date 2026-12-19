"""Which library files the user's elements holds: one SQL condition for every reader.

A held file is never removed by automatic cleanup (``media_retention``'s periods,
``plan_limits.storage``'s room), and its delete is confirmed first
(``media_library.delete_asset``). Models only: the media services import it.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Text, and_, cast, select
from sqlalchemy.orm import Session

from app.models.element import Element
from app.models.media_asset import MediaAsset


def _holds():
    """SQL, per (``Element``, ``MediaAsset``): the item has the file among its images."""
    return and_(
        Element.user_id == MediaAsset.user_id,
        Element.asset_ids.has_key(cast(MediaAsset.id, Text)),
    )


def held_by_element():
    """SQL, per ``MediaAsset`` row: an element of its owner holds the file."""
    return select(Element.id).where(_holds()).correlate(MediaAsset).exists()


def elements_using(db: Session, asset_ids: list[UUID]) -> dict[UUID, list[dict]]:
    """The elements holding each file, ``{id, name}`` in the kit's order; a file
    none holds is left out."""
    if not asset_ids:
        return {}
    rows = db.execute(
        select(MediaAsset.id, Element.id, Element.name)
        .join(Element, _holds())
        .where(MediaAsset.id.in_(asset_ids))
        .order_by(Element.order, Element.created_at, Element.id)
    )
    used: dict[UUID, list[dict]] = {}
    for asset_id, item_id, name in rows:
        used.setdefault(asset_id, []).append({"id": str(item_id), "name": name})
    return used


def elements_holding(db: Session, asset_id: UUID) -> list[Element]:
    """The elements holding one file, in the kit's order."""
    return list(db.scalars(
        select(Element)
        .join(MediaAsset, _holds())
        .where(MediaAsset.id == asset_id)
        .order_by(Element.order, Element.created_at, Element.id)
    ))
