"""Refuse text Postgres cannot store, at the request model, as a 422.

A JSON body may carry a lone UTF-16 surrogate (``"\\ud800"``): ``json.loads``
turns it into a Python str and pydantic passes it through an unconstrained
``str`` field (one with ``max_length`` refuses it as ``string_unicode``), so it
failed later at the DB write as a 500. A NUL fails there the
same way (psycopg2 refuses it in a string). A valid surrogate PAIR is one code
point by then (``json.loads`` joins it: an emoji), so it never matches.

A model that takes such text subclasses :class:`StorableTextModel`; every str
in it — nested models, list items, dict keys and values — is checked once the
model is built, whatever the field.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel, model_validator
from pydantic_core import PydanticCustomError

#: The 422 error ``type`` (``detail[].type``); ``ctx.field`` names where.
UNSTORABLE_TEXT = "unstorable_text"

_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def unstorable_path(value: Any, path: tuple = ()) -> Optional[tuple]:
    """The path to the first str in ``value`` Postgres cannot store, or None."""
    if isinstance(value, str):
        return path if _UNSTORABLE.search(value) else None
    if isinstance(value, BaseModel):
        items = ((name, getattr(value, name)) for name in type(value).model_fields)
    elif isinstance(value, dict):
        items = value.items()
        for key in value:
            if isinstance(key, str) and _UNSTORABLE.search(key):
                return (*path, key)
    elif isinstance(value, (list, tuple)):
        items = enumerate(value)
    else:
        return None
    for key, item in items:
        found = unstorable_path(item, (*path, key))
        if found is not None:
            return found
    return None


def storable(value: Any) -> Any:
    """``value`` with every unstorable character (above) made U+FFFD, through
    dict keys and values, lists and tuples — for a record that must be written
    whatever the input held (the MCP audit row)."""
    if isinstance(value, str):
        return _UNSTORABLE.sub("\ufffd", value)
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [storable(v) for v in value]
    return value


class StorableTextModel(BaseModel):
    """A request model whose text must be storable (see the module doc)."""

    @model_validator(mode="after")
    def _refuse_unstorable_text(self):
        path = unstorable_path(self)
        if path is not None:
            raise PydanticCustomError(
                UNSTORABLE_TEXT,
                "{field} has a character that can't be saved",
                {"field": ".".join(str(piece) for piece in path)},
            )
        return self
