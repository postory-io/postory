"""Connectors service for managing social media platform connections.

A facade: every name the old single ``connectors.py`` exposed to importers is
re-exported here, so ``from app.services.connectors import X`` keeps working.
The code lives in the submodules, lowest first:

- ``errors``              Threads Graph error classification + endpoint constants
- ``analysis``            cross-platform connect-time helpers (vanished check,
                          heartbeat, LLM bio enrichment)
- ``threads_oauth``       authorize URL + code-for-token exchange
- ``threads_fetch``       Graph reads: posts + insights, replies, follower count
- ``background_analysis`` ``run_threads_background_analysis``
- ``lifecycle``           Threads connect / retry, disconnect (all platforms)
- ``threads_publish``     ``publish_to_threads``
- ``read``                DB-backed detail + list reads
- ``meta_signed_request`` verify Meta's ``signed_request`` (which app signed it)
- ``meta_callbacks``      Meta deauthorize (rows revoked) and data deletion
- ``meta_oauth``          Instagram (both ways) + Facebook Pages: authorize URL,
                          state, token exchange, Page listing, dead-token mark
- ``meta_connect``        the Meta callback, the 15-minute pick grant, the rows

Patching: a fake bound on THIS module reaches only callers that look the name
up here at call time (e.g. the publisher's function-local
``from app.services.connectors import publish_to_threads``). Code inside the
package reads its collaborators from its own submodule's namespace, so fake them
there — ``connectors.background_analysis.fetch_threads_*``,
``connectors.analysis.analyze_bio_and_niches``,
``connectors.lifecycle.exchange_threads_token`` /
``run_threads_background_analysis``, ``connectors.threads_publish._publish_to_threads``.
"""

from app.services.connectors.analysis import (
    ANALYSIS_HEARTBEAT_SECONDS,
    BIO_AND_NICHES_PROMPT,
    analyze_bio_and_niches,
    await_with_heartbeat,
    connection_vanished,
    enrich_bio_best_effort,
)
from app.services.connectors.background_analysis import run_threads_background_analysis
from app.services.connectors.errors import (
    THREADS_API_BASE,
    THREADS_AUTH_URL,
    THREADS_GENERIC_ERROR_CODE,
    THREADS_LONG_LIVED_URL,
    THREADS_REFRESH_URL,
    THREADS_TOKEN_URL,
    ThreadsReplyPermissionError,
    ThreadsTokenExpired,
    _check_threads_oauth_error,
    _raise_threads_api_error,
    _raise_threads_write_error,
)
from app.services.connectors.lifecycle import (
    connect_threads,
    disconnect_connection,
    retry_threads_analysis,
)
from app.services.connectors.meta_callbacks import (
    deauthorize_meta_account,
    delete_meta_account_data,
    meta_deletion_code,
    meta_deletion_status,
    meta_deletion_status_url,
)
from app.services.connectors.meta_connect import (
    complete_meta_callback,
    select_meta_candidates,
)
from app.services.connectors.meta_oauth import get_meta_auth_url
from app.services.connectors.meta_signed_request import (
    InvalidSignedRequest,
    configured_secrets,
    parse_signed_request,
)
from app.services.connectors.read import (
    connections_for_list,
    get_connection_detail,
    get_threads_detail,
    get_user_connections_for_list,
)
from app.services.connectors.threads_fetch import (
    fetch_threads_followers_count,
    fetch_threads_posts_and_insights,
    fetch_threads_replies,
)
from app.services.connectors.threads_oauth import (
    THREADS_STATE_PREFIX,
    exchange_threads_token,
    get_threads_auth_url,
)
from app.services.connectors.threads_publish import publish_to_threads
from app.services.connectors.instagram_publish import publish_to_instagram

__all__ = [
    "ANALYSIS_HEARTBEAT_SECONDS",
    "InvalidSignedRequest",
    "BIO_AND_NICHES_PROMPT",
    "THREADS_API_BASE",
    "THREADS_AUTH_URL",
    "THREADS_GENERIC_ERROR_CODE",
    "THREADS_LONG_LIVED_URL",
    "THREADS_REFRESH_URL",
    "THREADS_STATE_PREFIX",
    "THREADS_TOKEN_URL",
    "ThreadsReplyPermissionError",
    "ThreadsTokenExpired",
    "_check_threads_oauth_error",
    "_raise_threads_api_error",
    "_raise_threads_write_error",
    "analyze_bio_and_niches",
    "await_with_heartbeat",
    "complete_meta_callback",
    "connect_threads",
    "configured_secrets",
    "connection_vanished",
    "connections_for_list",
    "deauthorize_meta_account",
    "delete_meta_account_data",
    "disconnect_connection",
    "enrich_bio_best_effort",
    "exchange_threads_token",
    "fetch_threads_followers_count",
    "fetch_threads_posts_and_insights",
    "fetch_threads_replies",
    "get_connection_detail",
    "get_meta_auth_url",
    "get_threads_detail",
    "get_threads_auth_url",
    "get_user_connections_for_list",
    "meta_deletion_code",
    "meta_deletion_status",
    "meta_deletion_status_url",
    "parse_signed_request",
    "publish_to_instagram",
    "publish_to_threads",
    "retry_threads_analysis",
    "select_meta_candidates",
    "run_threads_background_analysis",
]
