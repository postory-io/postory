"""The committed contract dump must still describe the app that is running.

``back/contracts/*.json`` freezes the string contracts the frontend keys off but
OpenAPI cannot see: ``detail.code`` / ``detail.metric`` on a 4xx, the three
post-pipeline status columns, product analytics event names, lifecycle-email campaign keys
and notification types. Renaming any of them is invisible today — the FE just
stops matching and renders nothing.

This test regenerates every contract in memory and diffs it against the file on
disk, so the rename becomes a red test and then a reviewed line in a diff.
"""

from __future__ import annotations

import json

import pytest

from scripts.dump_contracts import EXTRACTORS, OUT_DIR, build_contracts, serialize

REDUMP = (
    "Contract drift. If the change is intended, re-dump and commit it:\n"
    "    docker compose exec -T back python -m scripts.dump_contracts\n"
    "then review the diff under back/contracts/ — every line there is a string "
    "the frontend matches on."
)

CONTRACT_NAMES = sorted(EXTRACTORS)

# Keep every test in this module on ONE xdist worker.
#
# `build_contracts()` is `@lru_cache(maxsize=1)`, but the cache lives in a worker
# process. Under `--dist loadgroup` the parametrized cases are handed out per-test,
# so each one landed on a different worker and paid the full cold build: measured at
# ~85 s EACH, five times over, for a result that is identical every time. Pinning the
# module to one worker means one cold build and four cache hits.
pytestmark = pytest.mark.xdist_group("contracts_appindex")


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_committed_contract_matches_the_live_app(name):
    path = OUT_DIR / f"{name}.json"

    regenerated = serialize(build_contracts()[name])

    assert path.read_text(encoding="utf-8") == regenerated, f"{path.name}: {REDUMP}"


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_every_extractor_has_a_committed_file(name):
    path = OUT_DIR / f"{name}.json"

    exists = path.is_file()

    assert exists, f"{path} is missing. {REDUMP}"


def test_contracts_dir_holds_no_orphan_files():
    expected = {f"{name}.json" for name in CONTRACT_NAMES}

    actual = {p.name for p in OUT_DIR.glob("*.json")}

    assert actual == expected, (
        f"back/contracts/ holds files no extractor produces: {sorted(actual - expected)}. "
        "Delete them or add the extractor back."
    )


@pytest.mark.parametrize("name", CONTRACT_NAMES)
def test_committed_contract_is_sorted_and_reloadable(name):
    """A dump nobody can diff line-by-line is worthless, so pin the shape too."""
    raw = (OUT_DIR / f"{name}.json").read_text(encoding="utf-8")

    reserialized = json.dumps(json.loads(raw), indent=2, sort_keys=True) + "\n"

    assert raw == reserialized, f"{name}.json is not stably formatted. {REDUMP}"
