"""Bluesky (AT Protocol) OAuth connector: connect, analyze, publish.

Thin facade that re-exports the connector's public and internal symbols from the
split ``app.services.bluesky.*`` modules so existing
``from app.services.bluesky_connector import X`` call sites keep working
unchanged. The implementation now lives in:

- ``core``         config, session meta, authed PDS request, shared helpers
- ``metadata``     public OAuth client-metadata + JWKS documents
- ``connect_flow`` OAuth authorize URL (PAR) + code exchange
- ``feed``         public AppView feed fetch + normalization
- ``publish``      media upload (blob/video) + post publishing
- ``analysis``     connect persistence + background analysis + retry + detail
"""

from __future__ import annotations

from app.services.bluesky.core import (  # noqa: F401
    OAUTH_SCOPE,
    _client_id_and_redirect,
    _client_secret_jwk,
    _dump_auth_meta,
    _load_auth_meta,
    _pds_req,
    _persist_session,
    _session_user,
    grapheme_len,
    post_url,
)
from app.services.bluesky.metadata import (  # noqa: F401
    client_metadata_document,
    jwks_document,
)
from app.services.bluesky.connect_flow import (  # noqa: F401
    DEFAULT_AUTH_SERVER,
    exchange_bluesky_token,
    get_bluesky_auth_url,
)
from app.services.bluesky.feed import (  # noqa: F401
    BSKY_PUBLIC_API,
    _get_author_feed,
    _normalize_feed_item,
    fetch_bluesky_posts,
    fetch_bluesky_profile,
    fetch_bluesky_replies,
)
from app.services.bluesky.publish import (  # noqa: F401
    MAX_IMAGE_BYTES,
    MAX_IMAGES,
    MAX_VIDEO_BYTES,
    VIDEO_SERVICE,
    _get_service_auth,
    _prepare_image,
    _upload_blob,
    _upload_video,
    publish_to_bluesky,
)
from app.services.bluesky.reply_parent import _get_record, _parse_at_uri  # noqa: F401
from app.services.bluesky.analysis import (  # noqa: F401
    AUTH_VERSION,
    _post_within_30d,
    connect_bluesky,
    get_bluesky_detail,
    retry_bluesky_analysis,
    run_bluesky_background_analysis,
)

__all__ = [
    # core
    "OAUTH_SCOPE",
    "_client_id_and_redirect",
    "_client_secret_jwk",
    "_dump_auth_meta",
    "_load_auth_meta",
    "_pds_req",
    "_persist_session",
    "_session_user",
    "grapheme_len",
    "post_url",
    # metadata
    "client_metadata_document",
    "jwks_document",
    # connect_flow
    "DEFAULT_AUTH_SERVER",
    "exchange_bluesky_token",
    "get_bluesky_auth_url",
    # feed
    "BSKY_PUBLIC_API",
    "_get_author_feed",
    "_normalize_feed_item",
    "fetch_bluesky_posts",
    "fetch_bluesky_profile",
    "fetch_bluesky_replies",
    # publish
    "MAX_IMAGE_BYTES",
    "MAX_IMAGES",
    "MAX_VIDEO_BYTES",
    "VIDEO_SERVICE",
    "_get_record",
    "_get_service_auth",
    "_parse_at_uri",
    "_prepare_image",
    "_upload_blob",
    "_upload_video",
    "publish_to_bluesky",
    # analysis
    "AUTH_VERSION",
    "_post_within_30d",
    "connect_bluesky",
    "get_bluesky_detail",
    "retry_bluesky_analysis",
    "run_bluesky_background_analysis",
]
