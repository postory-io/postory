"""A delivery that spans several publish-task runs (youtube-plan decision 4).

A network that takes a post over longer than one task run (TikTok processing a
pulled transfer, a resumable upload) sets ``NetworkProvider.async_delivery``. Both
publish paths then hand its ``publish_part`` the delivery row —
``scheduled_delivery_id`` on the scheduled path, ``publish_task_id`` on Publish now
(:func:`row_settings`) — and the provider keeps its checkpoint in that row's
``confirmed_settings["<platform>_state"]`` (:func:`mark`). Until the network has
the post it answers :func:`pending`; the task then parks the row on the part
cursor (:func:`wait_for_status`) and the continuation scanner
(``tasks/publisher/continuation.py``) runs it again after ``retry_in``. A pending
answer is never recorded as a sent part, never charged and never settled; the
run that gets the network's final answer records the part, and the path settles
and charges it once, as any delivery.

A started transfer (:func:`transfer_started`) may already be at the network:
stuck recovery keeps the row mid-delivery and the credit gate no longer holds
it — the work is out. A cancel only records the request once the transfer is
committed (:func:`transfer_committed`: the network holds something of it, as
YouTube's video from its upload session on); before that (a YouTube delivery
still waiting out a quota before its session) it ends the delivery
(:func:`cancel_abandons`). An owner's retry keeps what the provider says of
the old checkpoint (:func:`rearm`), and an owner's release of an AI app's
frozen copy keeps every checkpoint (:func:`checkpoints_of`).
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

#: How long a pending delivery waits for its next run when the provider names no time.
DEFAULT_RETRY_SECONDS = 30


def is_async(platform: str | None) -> bool:
    """The network's delivery may span several runs (``NetworkProvider.async_delivery``)."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return bool(provider is not None and provider.async_delivery)


def state_key(platform: str) -> str:
    """Where a row keeps the provider's checkpoint: ``confirmed_settings[<platform>_state]``."""
    return f"{platform}_state"


def state(row, platform: str) -> dict:
    """The provider's checkpoint on this row (empty before its first mark)."""
    return dict((getattr(row, "confirmed_settings", None) or {}).get(state_key(platform)) or {})


def _checkpoints(row):
    """``(provider, checkpoint)`` for each async provider's mark on the row."""
    from app.services.networks.registry import PROVIDERS

    stored = getattr(row, "confirmed_settings", None) or {}
    for platform, provider in PROVIDERS.items():
        checkpoint = stored.get(state_key(platform)) if provider.async_delivery else None
        if isinstance(checkpoint, dict) and checkpoint.get("phase"):
            yield provider, checkpoint


def transfer_started(row) -> bool:
    """A provider checkpoint exists: the transfer may already be at the network,
    even before the provider saved the network's id for it."""
    return any(True for _ in _checkpoints(row))


def transfer_committed(row) -> bool:
    """A cancel can no longer abandon the transfer (``NetworkProvider.transfer_committed``):
    it is only recorded and the delivery runs to its end. A started transfer
    not committed yet (YouTube's before its upload session) is abandoned by a
    cancel instead (:func:`cancel_abandons`)."""
    return any(provider.transfer_committed(checkpoint) for provider, checkpoint in _checkpoints(row))


def cancel_abandons(row) -> bool:
    """A cancel recorded on a started, uncommitted transfer with nothing
    published: the path ends the delivery as cancelled before its next send."""
    return (
        getattr(row, "cancel_requested_at", None) is not None
        and (getattr(row, "published_part_count", 0) or 0) == 0
        and transfer_started(row) and not transfer_committed(row)
    )


def checkpoints_of(stored: dict | None) -> dict:
    """Only the async providers' checkpoints of a row's ``confirmed_settings``.

    What a release of the rest (``delivery_rearm.release_confirmed_snapshot``)
    keeps: a checkpoint names what the network already holds (a YouTube video
    id, a TikTok publish id), and a retry without it posts a second copy."""
    from app.services.networks.registry import PROVIDERS

    stored = stored if isinstance(stored, dict) else {}
    keys = {state_key(platform) for platform, provider in PROVIDERS.items() if provider.async_delivery}
    return {key: value for key, value in stored.items() if key in keys}


#: A note a provider leaves on a delivery that went out, shown to its owner
#: (``delivery_note``): YouTube's refused cover (``connectors/youtube_publish.set_cover``).
SHOWN_NOTES = frozenset({"thumbnail_refused"})


def note(row) -> str | None:
    """What the owner should know of a delivery that went out (one of
    :data:`SHOWN_NOTES`, the provider's own code), or None."""
    return next((n for _provider, checkpoint in _checkpoints(row)
                 if (n := checkpoint.get("note")) in SHOWN_NOTES), None)


def stage(row) -> str | None:
    """What a pending delivery is doing (``NetworkProvider.transfer_stage``), or None."""
    return next((s for provider, checkpoint in _checkpoints(row)
                 if (s := provider.transfer_stage(checkpoint))), None)


def rearm(row) -> None:
    """An owner's retry of an ended delivery: each checkpoint becomes what its
    provider keeps for a new attempt (``NetworkProvider.rearm_checkpoint``).
    No commit; a row still ``publishing`` is a worker's and is left alone."""
    if getattr(row, "status", None) == "publishing":
        return
    stored = dict(getattr(row, "confirmed_settings", None) or {})
    changed = dict(stored)
    for provider, checkpoint in _checkpoints(row):
        kept = provider.rearm_checkpoint(dict(checkpoint))
        if kept:
            changed[state_key(provider.platform)] = kept
        else:
            changed.pop(state_key(provider.platform), None)
    if changed != stored:
        row.confirmed_settings = changed


def row_settings(platform: str, *, scheduled_delivery_id=None, publish_task_id=None) -> dict:
    """The delivery row an async provider's ``publish_part`` reads, as
    ``PartRequest.settings`` keys; nothing for any other network."""
    if not is_async(platform):
        return {}
    if scheduled_delivery_id:
        return {"scheduled_delivery_id": scheduled_delivery_id}
    return {"publish_task_id": publish_task_id} if publish_task_id else {}


def pending(retry_in: int = DEFAULT_RETRY_SECONDS) -> dict:
    """A provider's answer while the network does not have the post yet."""
    return {"delivery_pending": True, "retry_in": int(retry_in)}


def is_pending(result) -> bool:
    return isinstance(result, dict) and bool(result.get("delivery_pending"))


def retry_seconds(result) -> int:
    return max(1, int(result.get("retry_in") or DEFAULT_RETRY_SECONDS))


def locked(db, model, row_id):
    """The delivery row re-read ``FOR UPDATE`` (a ``ScheduledPost`` or ``PublishTask``)."""
    return db.execute(select(model).where(model.id == row_id)
                      .execution_options(populate_existing=True).with_for_update()).scalar_one_or_none()


def mark(db, row, platform: str, phase: str, **fields) -> None:
    """Merge ``fields`` and ``phase`` into the row's checkpoint and commit."""
    stored = dict(row.confirmed_settings or {})
    checkpoint = {**(stored.get(state_key(platform)) or {}), **fields, "phase": phase}
    row.confirmed_settings = {**stored, state_key(platform): checkpoint}
    db.commit()


def drop(db, row, platform: str) -> None:
    """Remove the checkpoint (the network created nothing) and commit."""
    key = state_key(platform)
    row.confirmed_settings = {k: v for k, v in (row.confirmed_settings or {}).items() if k != key}
    db.commit()


def wait_for_status(db, row, *, generation: int, retry_in: int = DEFAULT_RETRY_SECONDS) -> dict:
    """Park a pending delivery on the part cursor for ``retry_in`` seconds.

    The continuation scanner re-dispatches it then (and after a restart); every
    pending answer releases the claim, so ``MAX_CONTINUATION_ATTEMPTS`` counts
    only runs that got no answer. ``stale`` when the row moved on meanwhile."""
    row = locked(db, type(row), row.id)
    if row is None or row.status != "publishing" or (row.continuation_attempts or 0) != generation:
        db.commit()
        return {"status": "stale"}
    row.next_part_at = datetime.now(timezone.utc) + timedelta(seconds=retry_in)
    row.continuation_claimed_at = None
    row.continuation_attempts = 0
    db.commit()
    return {"status": "processing"}
