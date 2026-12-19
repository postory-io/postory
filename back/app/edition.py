"""Which edition runs: the open core alone, or the core with the cloud edition's modules over it.

The cloud edition is the folder ``back/cloud/app``, laid out as ``back/app`` is. A module there takes the
place of the core's module of the same path, and a path only it has is added, so every import stays
``app.…`` whichever file answers it. The open edition has no such folder, and runs on the core's own files.

Nothing in the core names the cloud edition: what the core needs from it is a core module with a plain
answer of its own (no plan limits, no product analytics), which the cloud edition replaces.

``POSTORY_EDITION``
    ``cloud``   refuse to start without the overlay. Every hosted process sets it: without the overlay
                nothing is limited and nothing is charged, which must never happen quietly.
    ``open``    run the core alone even where the folder exists.
    unset       the overlay when it is there.
"""

import importlib.util
import os
import sys
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parent
OVERLAY_DIR = CORE_DIR.parent / "cloud" / "app"


def _chosen() -> bool:
    asked = os.environ.get("POSTORY_EDITION", "").strip().lower()
    if asked not in ("", "cloud", "open"):
        raise RuntimeError(f"POSTORY_EDITION is {asked!r}: use 'cloud' or 'open', or leave it unset")
    present = (OVERLAY_DIR / "edition_parts.py").is_file()
    if asked == "cloud" and not present:
        raise RuntimeError(f"POSTORY_EDITION=cloud, but its modules are not at {OVERLAY_DIR}")
    return present and asked != "open"


CLOUD = _chosen()


class _PackageFinder:
    """Gives each ``app`` package both folders to look in, the overlay's first."""

    @staticmethod
    def find_spec(fullname: str, path=None, target=None):
        if not fullname.startswith("app."):
            return None
        parts = fullname.split(".")[1:]
        folders = [root.joinpath(*parts) for root in (OVERLAY_DIR, CORE_DIR)]
        # A single module in the overlay wins over a core package of its name.
        if folders[0].with_suffix(".py").is_file():
            return None
        folders = [f for f in folders if f.is_dir()]
        for folder in folders:
            init = folder / "__init__.py"
            if init.is_file():
                return importlib.util.spec_from_file_location(
                    fullname, init, submodule_search_locations=[str(f) for f in folders]
                )
        return None


def lay_overlay() -> None:
    if not CLOUD or any(finder is _PackageFinder for finder in sys.meta_path):
        return
    sys.meta_path.insert(0, _PackageFinder)
    sys.modules["app"].__path__.insert(0, str(OVERLAY_DIR))


def source_files(under: str = "", pattern: str = "*.py") -> list[Path]:
    """The files that run in this edition, for what reads the source: a path in both folders is the overlay's."""
    found: dict[Path, Path] = {}
    for root in (CORE_DIR, *([OVERLAY_DIR] if CLOUD else [])):
        for path in (root / under).rglob(pattern):
            if path.is_file():
                found[path.relative_to(root)] = path
    return [found[rel] for rel in sorted(found)]


def source_path(path: Path) -> Path:
    """``app/…`` of a file of either folder."""
    root = OVERLAY_DIR if path.is_relative_to(OVERLAY_DIR) else CORE_DIR
    return Path("app") / path.relative_to(root)
