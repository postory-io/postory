"""Postory MCP release identity, independent of the API and MCP SDK versions.

The production image writes its revision file after COPY from the
same POSTORY_BUILD_REV that stamps the image's OCI label. Runtime environment
variables and the server checkout cannot change which image answered.
"""

import re
from pathlib import Path

MCP_VERSION = "4.29.1"
BUILD_REVISION_FILE = Path(__file__).resolve().parents[2] / ".postory-build-revision"


def build_revision(revision_file: Path = BUILD_REVISION_FILE) -> str | None:
    """The validated revision baked into the image; absent outside a build."""
    try:
        revision = revision_file.read_text(encoding="ascii").strip().lower()
    except (OSError, UnicodeError):
        revision = ""
    return revision if re.fullmatch(r"[0-9a-f]{40}", revision) else None


def server_version(revision_file: Path = BUILD_REVISION_FILE) -> str:
    """Return the intentional release plus its baked Git revision, or dev."""
    revision = build_revision(revision_file)
    # Prefix g identifies the build metadata as a Git revision.
    build = f"g{revision}" if revision else "dev"
    return f"{MCP_VERSION}+{build}"
