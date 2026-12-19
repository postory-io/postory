"""How an async provider's checkpoint reads to the delivery paths (``services/publish/async_delivery``).

A provider with ``async_delivery`` keeps its checkpoint in the delivery row's
``confirmed_settings["<platform>_state"]``. These hooks let the shared paths
decide without knowing the network:

* :meth:`AsyncTransfer.transfer_committed` — can a cancel no longer abandon the
  transfer? Once the network holds something of it (TikTok's pulled post,
  YouTube's video made with its upload session) a cancel is only recorded and
  the delivery runs to its end — abandoning would leave a copy the user must
  remove by hand; before that a cancel ends it cleanly
  (``async_delivery.cancel_abandons``).
* :meth:`AsyncTransfer.rearm_checkpoint` — what an owner's retry of a failed or
  cancelled delivery keeps of it (``async_delivery.rearm``).
* :meth:`AsyncTransfer.transfer_stage` — what the waiting delivery is doing, for
  the status read: ``uploading``, ``processing``, or waiting for the network's
  ``daily_limit`` (all its uploads) or ``account_limit`` (this account's).

The defaults keep the first async network's (TikTok's) behaviour: a pulled
transfer is the network's once started, and a retry keeps its checkpoint.
"""

from __future__ import annotations

from typing import Literal

TransferStage = Literal["uploading", "processing", "daily_limit", "account_limit"]


class AsyncTransfer:
    def transfer_committed(self, checkpoint: dict) -> bool:
        """A cancel can no longer abandon the transfer: from the first mark on, by default."""
        return bool(checkpoint.get("phase"))

    def rearm_checkpoint(self, checkpoint: dict) -> dict | None:
        """The checkpoint a retried delivery starts from; None drops it."""
        return checkpoint

    def transfer_stage(self, checkpoint: dict) -> TransferStage | None:
        """What a pending delivery waits on; None once nothing is pending."""
        phase = checkpoint.get("phase")
        if not phase or phase in {"complete", "failed", "inbox"}:
            return None
        return "uploading" if phase == "starting" else "processing"
