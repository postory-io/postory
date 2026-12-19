"""The repo root, as the tests see it.

On a host checkout it is the checkout itself. Inside the back container (and
wt-back) docker-compose mounts the repo root read-only at ``/repo`` as ONE
directory: a single-file bind pins the file's inode, so an editor that saves by
replace (write a temp file, rename it over) left the container reading a stale
or missing nginx.conf until back was recreated.

Tests that read files owned by other parts of the repo (nginx.conf, the compose
files, front/, scripts/, maintenance/) resolve them from here, and fail rather
than skip when the mount is absent in the dev container.
"""

from __future__ import annotations

from pathlib import Path

_CHECKOUT = Path(__file__).resolve().parents[3]  # tests/support -> back -> repo
_MOUNT = Path("/repo")


def _root() -> Path:
    if (_CHECKOUT / "front").is_dir():
        return _CHECKOUT
    return _MOUNT


REPO_ROOT = _root()
