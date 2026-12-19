"""What ``answer_replies`` does, and the pieces both of its calls share.

The tool is ``mcp/tools_reply.py``; the work is split the way the call is:
``reply_plan_ops.py`` is call 1 (plan, create the drafts, mint one proposal, send
nothing) and ``reply_send_ops.py`` is call 2 (consume the token, send). This
module holds the design they both obey and the four things they both use.

One tool, two calls, and the shapes are deliberately not the publish tools':

* **call 1 never sends.** It creates one real ``Post`` per item, attaches the
  received reply each answers, preflights it, and mints ONE proposal over the
  batch. Real rows because everything downstream takes a ``Post`` —
  ``dispatch_direct_publish``, ``schedule_post``, ``pacing``'s accumulators,
  ``reply_target``'s claim check, ``get_publish_status`` — and because creating
  them is what lets a second batch see a competing claim on the same reply at
  all. ``status="draft"``, never ``session_shadow``:
  ``publish_ops.post_and_target`` refuses the hidden status and
  ``services/mcp_approvals._reconfirm`` goes through it, so every reply proposal
  would read as ``changed`` on the approval page;
* **call 2 consumes and sends or queues.** Each item takes the next legal
  account slot. Item 0 uses the direct publisher only if immediately free;
  otherwise every item is an ordinary ``scheduled_posts`` row.

The three rules that are easy to get wrong:

* **the payload stores OFFSETS, not times.** A proposal lives ten minutes and
  the delivery fingerprint includes ``scheduled_at``, so minting ``now + k*gap``
  at call 1 would queue overdue rows for a batch approved three minutes later —
  and recomputing the times at call 2 would fail ``reconfirm``'s fingerprint
  compare, which is exactly the control that must not be weakened. So every item
  fingerprints as a publish-now delivery (``scheduled_at=None``) and the spacing
  is a separate, explicitly approved property of the batch;
* **the pace lock is re-taken per item, deliberately.** ``account_pace_lock`` is
  a transaction-scoped advisory lock and ``schedule_post`` is one commit, so a
  single ``with`` around N inserts holds nothing after the first. Each item takes
  it, checks the reply pace at its own resolved instant, and inserts under it.
  The batch is not atomic across items — a concurrent batch can interleave — but
  every row it writes is correctly paced, and per-item partial failure is
  already this surface's contract (``bulk_delivery_ops.run``);
* **a retried call 2 is answered from the DATABASE, not from a cache.** Each
  item carries a derived ``uuid5`` idempotency key, so a retry re-derives the
  same N keys and reconstructs the answer from the rows that exist. A crash
  between two commits is recoverable without Redis holding anything.

Nothing here knows the wire: refusals are ``McpFailure`` / ``RateLimited`` and
``mcp/errors.py`` renders them.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.services.publish import reply_pacing

#: The tool's own name — for the refusals that tell an agent what to call again,
#: and for ``spend_token``'s "the token you spent was minted by" compare.
TOOL_NAME = "answer_replies"

#: How many items one batch may hold. The surface caps ``items`` at this too;
#: it lives here because the replay reconstruction probes this many slots and
#: the two must not drift.
MAX_ITEMS = 10

#: Namespace for the per-item DELIVERY idempotency keys, derived from the spent
#: token. Fixed forever: a retry of a call 2 whose response was lost must derive
#: the same keys this process did, in a later process, after a restart.
REPLY_NS = uuid.UUID("6f3f6a4a-6f1f-5a3e-9f1a-1f0a7b4d9c21")

#: Namespace for the DRAFT idempotency key of call 1 — see
#: ``reply_plan_ops.draft_key``. Fixed for the same reason.
DRAFT_NS = uuid.UUID("2b7c1d90-4c5e-5b8a-9d33-7a1e0c6f2b44")

#: Said once, in the answer, rather than implied by a timestamp: a stamped time
#: is a plan, and the publisher's own reply gate can push a row later.
SPACING_NOTE = (
    "Accepted replies use the account queue, at least a minute apart. "
    "A queued reply is not published yet and may go out later than its "
    "scheduled_at if the account is already at its reply pace."
)


def spacing() -> timedelta:
    """The batch cadence, which IS the reply pace floor.

    One number, owned by ``services/publish/reply_pacing.py`` and read live, so
    a settings change moves both the spacing and the check that enforces it —
    a batch that stamped a hard-coded 60 s against a 90 s floor would refuse
    every item after the first.
    """
    return reply_pacing.reply_min_gap()


def derived_key(token: str, index: int) -> UUID:
    """This item's delivery idempotency key, derived from the approved token.

    N DISTINCT keys from one token, so each row satisfies its own partial unique
    index and both tables replay a duplicate instead of erroring. The token
    itself never leaves this process: only its SHA256 goes into the uuid5 name,
    exactly as ``confirm_store`` stores a derived key rather than the secret.
    """
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return uuid.uuid5(REPLY_NS, f"{digest}:{index}")


def session():
    from app.database import SessionLocal

    return SessionLocal()


def now() -> datetime:
    return datetime.now(timezone.utc)


__all__ = [
    "DRAFT_NS",
    "MAX_ITEMS",
    "REPLY_NS",
    "SPACING_NOTE",
    "TOOL_NAME",
    "derived_key",
    "now",
    "session",
    "spacing",
]
