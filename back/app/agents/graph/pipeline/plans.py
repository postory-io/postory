"""Generic tolerant parser for planner structured outputs.

Every posts-pipeline branch (create/edit/thread/manage) has a small LLM planner
whose structured output must be coerced back into its Pydantic schema. The
planners return that output as a model instance, another BaseModel, a dict, or a
JSON string (gemini-flash occasionally wraps or stringifies it). This one helper
replaces the four near-identical ``coerce_*_plan`` parsers — one place to fix
tolerant-parse bugs, with per-branch debuggability preserved via the model name.
"""

import json
import logging
from typing import Optional, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def coerce_plan(raw: object, model_cls: type[T]) -> Optional[T]:
    """Parse a planner node's output into ``model_cls``, tolerantly.

    Accepts a ``model_cls`` instance, any other ``BaseModel`` (dumped to a dict),
    a dict, or a string containing JSON. Returns ``None`` when unparseable.
    Behavior matches the per-branch coerce parsers it replaced.
    """
    if isinstance(raw, model_cls):
        return raw
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if isinstance(raw, dict):
        try:
            return model_cls(**raw)
        except Exception:
            logger.exception(f"[GRAPH] coerce {model_cls.__name__}: invalid plan payload")
            return None
    return None
