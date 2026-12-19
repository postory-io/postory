"""Every exact pin in requirements.txt is in constraints.txt at the same version.

constraints.txt is the lock every install path inherits (its header). A direct pin added to
requirements.txt alone installs unlocked and leaves the lock stale: added av==19.0.2
that way (found 2026-12-07 at the google-adk 2.16.0 bump); a bump made in one file only fails
the image build instead.
"""
import re
from pathlib import Path

import pytest

BACK = Path(__file__).resolve().parents[3]
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;#]+)")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins(path: Path) -> dict[str, str]:
    pins = {}
    for line in path.read_text().splitlines():
        m = PIN.match(line.strip())
        if m:
            pins[_norm(m.group(1))] = m.group(2)
    return pins


# The core's pair, and the cloud's own on top of it where the tree has the cloud half.
PAIRS = [(name, lock) for name, lock in (("requirements.txt", "constraints.txt"),
                                         ("requirements-cloud.txt", "constraints-cloud.txt"))
         if (BACK / name).exists()]


@pytest.mark.parametrize(("requirements", "constraints"), PAIRS)
def test_every_direct_pin_is_locked_at_its_version(requirements, constraints):
    locked = _pins(BACK / constraints)
    direct = _pins(BACK / requirements)
    assert direct, f"no pins read from {requirements}"
    wrong = {name: (ver, locked.get(name)) for name, ver in direct.items() if locked.get(name) != ver}
    assert not wrong, f"{requirements} pin -> (its version, {constraints}'s): {wrong}"


def test_the_core_installs_nothing_of_the_cloud():
    """The open edition installs requirements.txt alone: the cloud's packages are not in it or its lock."""
    core = {**_pins(BACK / "requirements.txt"), **_pins(BACK / "constraints.txt")}
    assert not {"posthog", "stripe"} & set(core)
