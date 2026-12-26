"""Celery task: revoke a deleted account's connector grant at the user's MCP server.

``services/tool_connectors/account_revoke.enqueue_revoke`` queues it after the deletion
commits; the argument is the grant sealed with ``TOKEN_ENCRYPTION_KEY``. ``oauth.revoke``
answers one ``False`` for a refusal and for an outage, so the tries are few. A second
delivery only revokes again.
"""

import logging

from celery import shared_task

from app.services.llm.litellm_clients import run_closing

logger = logging.getLogger(__name__)

RETRY_SECONDS = (60, 1800)


@shared_task(
    bind=True,
    name="app.tasks.tool_connector_revoke.revoke_tool_grant",
    ignore_result=True,
    max_retries=len(RETRY_SECONDS),
)
def revoke_tool_grant(self, sealed: str) -> None:
    from app.services.tool_connectors import oauth, outbound
    from app.services.tool_connectors.account_revoke import unseal

    grant = unseal(sealed)
    if run_closing(oauth.revoke(*grant)):
        return
    if self.request.retries < len(RETRY_SECONDS):
        raise self.retry(countdown=RETRY_SECONDS[self.request.retries])
    logger.warning("Connector grant of a deleted account was not revoked at %s", outbound.host_of(grant[0]))
