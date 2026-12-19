"""Freeze the backend's un-typed string contracts into ``back/contracts/``.

``openapi.json`` (see ``dump_openapi.py``) covers everything declared through
``response_model=``. It covers **none** of the bare strings that travel in
``detail`` dicts, product analytics payloads, notification rows or status columns — and
those are exactly what the frontend keys off. Rename one and the FE renders a
blank wall; nothing fails today.

This script derives each set by INTROSPECTING the app (runtime objects where a
declaration exists, an AST walk of ``back/app`` where it does not) and writes one
sorted JSON file per contract. Committing the output turns "somebody renamed a
literal" into a visible line in a diff, gated by ``git diff --exit-code
back/contracts/`` in CI.

The extractors themselves live one per file in ``scripts/contracts/``; this
module is only the assembly step.

Run::

    docker compose exec -T back python -m scripts.dump_contracts
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from scripts.contracts import EXTRACTORS
from scripts.contracts._index import AppIndex
from scripts.contracts._resolver import LiteralResolver
from scripts.contracts._support import APP_DIR, BACK_DIR, OUT_DIR

__all__ = [
    "APP_DIR",
    "BACK_DIR",
    "EXTRACTORS",
    "OUT_DIR",
    "build_contracts",
    "main",
    "serialize",
]


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def build_contracts() -> dict[str, Any]:
    """Every contract, freshly derived from the app. Keyed by output file stem."""
    index = AppIndex()
    resolver = LiteralResolver(index)
    return {name: fn(index, resolver) for name, fn in EXTRACTORS.items()}


def serialize(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    for name, payload in build_contracts().items():
        path = OUT_DIR / f"{name}.json"
        path.write_text(serialize(payload), encoding="utf-8")
        count = len(payload) if not isinstance(payload, dict) else sum(
            len(v) for v in payload.values()
        )
        print(f"wrote {path} ({count} values)")


if __name__ == "__main__":
    main()
