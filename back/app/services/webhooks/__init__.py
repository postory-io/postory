"""Outgoing webhooks.

``events`` — the event types, their scopes and payloads, and the outbox
(``emit`` / ``emit_now``) every emit point writes through; ``signing`` — the
Standard Webhooks headers; ``deliver`` — one attempt, its outcome and the retry
schedule; ``endpoints`` — the user's endpoints, the test send and the delivery
log. Sent by ``tasks/webhooks`` (after the commit, and the 60 s sweep).
"""

from app.services.webhooks.events import emit, emit_now

__all__ = ["emit", "emit_now"]
