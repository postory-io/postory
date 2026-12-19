"""A price sheet: each AI picture and video card's prices, by name, as the server that runs them gives them.

A copy whose AI goes through Postory Cloud is given one with its AI pass (``ai_access.prices``): every card the
server offers, each of its prices in credits. Read through :func:`priced`, a card's own estimate (the dollars its
catalogue prices) comes out in credits, so the copy shows the price the server gives without working it out.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional


def _kind(card) -> str:
    from app.services.images.models import ImageModel
    from app.services.videos.catalog.base import Changer, Upscaler

    if isinstance(card, ImageModel):
        return "image"
    if isinstance(card, Upscaler):
        return "upscaler"
    return "changer" if isinstance(card, Changer) else "video"


def key(card) -> str:
    """The card's row on a sheet."""
    return f"{_kind(card)}:{card.id}"


def cards() -> list:
    """Every card a sheet names: the pictures, clips, upscales and changes made on a provider's API."""
    from app.services.images.models import API_IMAGE_MODELS
    from app.services.videos.catalog.registry import CHANGERS, GENERATORS, UPSCALERS

    return [*API_IMAGE_MODELS.values(), *GENERATORS.values(), *UPSCALERS.values(), *CHANGERS.values()]


def _name(prefix: str, part) -> str:
    return f"{prefix}:{'|'.join(map(str, part)) if isinstance(part, tuple) else part}"


def names(card) -> dict[str, Decimal]:
    """The card's own prices (in its catalogue's dollars), by the name a sheet gives each."""
    kind = _kind(card)
    if kind == "image":
        return {**{_name("tier", r.id): r.max_provider_usd for r in card.resolutions},
                **{_name("tier+photos", r.id): r.max_provider_usd_with_photos for r in card.resolutions}}
    if kind in ("upscaler", "changer"):
        return {"rate": card.rate}
    found = {_name("rate", k): v for k, v in card.pricing.rates.items()}
    found.update({_name("reference", k): v for k, v in card.pricing.reference_rates.items()})
    if hasattr(card.pricing, "per_image"):
        found["per_image"] = card.pricing.per_image
    return found


def priced(card, sheet: Optional[Mapping[str, Any]]):
    """The card with every price of its own replaced by its sheet's row; None when the sheet has no full row for it
    (a model the server does not offer)."""
    row = (sheet or {}).get(key(card))
    if not isinstance(row, Mapping):
        return None
    try:
        given = {name: Decimal(str(row[name])) for name in names(card)}
    except (KeyError, InvalidOperation, TypeError, ValueError):
        return None
    if not all(v.is_finite() and v >= 0 for v in given.values()):
        return None
    kind = _kind(card)
    if kind == "image":
        tiers = tuple(dataclasses.replace(r, max_provider_usd=given[_name("tier", r.id)],
                                          max_provider_usd_with_photos=given[_name("tier+photos", r.id)])
                      for r in card.resolutions)
        return dataclasses.replace(card, resolutions=tiers)
    if kind in ("upscaler", "changer"):
        return dataclasses.replace(card, rate=given["rate"])
    pricing = card.pricing
    changes: dict[str, Any] = {
        "rates": {k: given[_name("rate", k)] for k in pricing.rates},
        "reference_rates": {k: given[_name("reference", k)] for k in pricing.reference_rates},
    }
    if hasattr(pricing, "per_image"):
        changes["per_image"] = given["per_image"]
    return dataclasses.replace(card, pricing=dataclasses.replace(pricing, **changes))


__all__ = ["cards", "key", "names", "priced"]
