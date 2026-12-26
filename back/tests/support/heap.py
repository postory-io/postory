"""The collector's share of a run: what is imported once and lives to the end is never garbage."""

from __future__ import annotations

import gc


def keep_out_of_gc() -> None:
    """Move every live object out of the collector's reach; new ones are still collected."""
    gc.collect()
    gc.freeze()
    gc.set_threshold(20_000, 20, 20)
    gc.enable()
