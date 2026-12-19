"""Celery task: a provider-side revoke, retried until it goes through.

``services/connector_revoke.enqueue_revoke`` queues it after a disconnect, an
account deletion or a replaced grant commits. The argument is the row's snapshot sealed with
``TOKEN_ENCRYPTION_KEY`` (``connector_revoke.seal``): the broker holds it, so it
is never a plaintext token. A failed call is retried with backoff (1, 2, 4, 8,
16, 32 minutes, then every 30: about a day); the last failure is an error in
Product analytics, never a silent loss. Every delay stays under the broker's one-hour
visibility timeout, so a waiting retry is never delivered twice; a second
delivery after a worker's crash only revokes again.
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)

FIRST_RETRY_SECONDS = 60
#: The delay doubles this many times, then stays at ``STEADY_RETRY_SECONDS``.
DOUBLINGS = 6
STEADY_RETRY_SECONDS = 1800
#: Retries after the first attempt: 63 minutes of doubling, then 46 half hours.
MAX_RETRIES = DOUBLINGS + 46


def retry_delay(retries: int) -> int:
    """Seconds until the next attempt after ``retries`` retries."""
    return FIRST_RETRY_SECONDS * 2 ** retries if retries < DOUBLINGS else STEADY_RETRY_SECONDS


@shared_task(
    bind=True,
    name="app.tasks.connector_revoke.revoke_connection_task",
    ignore_result=True,
    max_retries=MAX_RETRIES,
)
def revoke_connection_task(self, sealed: str) -> None:
    from app.services.connector_revoke import reconnected, revoke_or_raise, unseal

    target = unseal(sealed)
    try:
        if self.request.retries and reconnected(target):
            logger.info("Revoke of %s connection %s dropped: the account is connected again", target.platform,
                        target.connection_id)
            return
        revoke_or_raise(target)
    except Exception as exc:
        if self.request.retries < MAX_RETRIES:
            logger.info("Revoke of %s connection %s failed (%s); retrying", target.platform,
                        target.connection_id, type(exc).__name__)
            raise self.retry(exc=exc, countdown=retry_delay(self.request.retries))
        logger.error(
            "Provider token revocation failed after %d attempts", MAX_RETRIES + 1,
            exc_info=True,
            extra={"failure_kind": "oauth_revoke", "platform": target.platform,
                   "connection_id": target.connection_id},
        )
