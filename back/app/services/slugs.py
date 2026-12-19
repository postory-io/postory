"""The slug rules skills (``/slug``) and elements (``@slug``) share.

A slug is kebab-case and never UUID-shaped: an item is looked up by id or slug, so a
UUID-shaped slug would read as an id. ``prefix`` names the kind ("skill", "element"): it
leads a slug that would otherwise be empty or UUID-shaped.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Callable

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# Cyrillic to Latin for derived slugs: Ukrainian's national romanization, Russian's
# own letters added ("…" -> "pryvit-svit").
_CYRILLIC = dict(zip(
    "абвгґдеєжзиіїйклмнопрстуфхцчшщьюяёыэъ",
    "a b v h g d e ye zh z y i yi y k l m n o p r s t u f kh ts ch sh shch _ yu ya yo y e _".split(),
    strict=True,
))
_APOSTROPHES = "'’ʼ`"


def as_uuid(value: object) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def is_uuid_shaped(value: str) -> bool:
    """Whether ``value`` parses as a UUID (with or without its hyphens)."""
    return as_uuid(value) is not None


def _romanize(text: str) -> str:
    out = []
    for ch in text:
        latin = _CYRILLIC.get(ch.lower())
        if latin is None:
            out.append("" if ch in _APOSTROPHES else ch)
        else:
            latin = "" if latin == "_" else latin
            out.append(latin.capitalize() if ch.isupper() else latin)
    return "".join(out)


def slugify(name: str, *, prefix: str, max_length: int) -> str:
    """A kebab-case slug from a name ("Hook first!" -> "hook-first", "…" ->
    "pryvit-svit"); ``<prefix>-<short id>`` when no Latin letter or digit is left."""
    ascii_name = unicodedata.normalize("NFKD", _romanize(name)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    slug = slug[:max_length].rstrip("-") or f"{prefix}-{uuid.uuid4().hex[:6]}"
    return f"{prefix}-{slug}"[:max_length] if is_uuid_shaped(slug) else slug


def not_uuid_shaped(slug: str, *, prefix: str, max_length: int) -> str:
    """``slug``, or ``<prefix>-<slug>`` when it parses as a UUID; the hyphens dropped
    when the prefix would pass ``max_length``."""
    if not is_uuid_shaped(slug):
        return slug
    prefixed = f"{prefix}-{slug}"
    return prefixed if len(prefixed) <= max_length else f"{prefix}-{slug.replace('-', '')}"


def free_slug(base: str, taken: Callable[[str], bool], *, prefix: str, max_length: int) -> str:
    """``base``, or ``base-2``, ``base-3``… — the first that is not ``taken``."""
    slug, n = not_uuid_shaped(base, prefix=prefix, max_length=max_length), 1
    while taken(slug):
        n += 1
        suffix = f"-{n}"
        # "<31 hex>-2" parses as a UUID: the final slug is checked, not only the base (R2-20).
        slug = not_uuid_shaped(
            base[: max_length - len(suffix)].rstrip("-") + suffix, prefix=prefix, max_length=max_length
        )
    return slug
