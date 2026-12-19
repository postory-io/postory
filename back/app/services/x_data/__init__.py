"""X account data — one archive, one activity list, one voice store.

Every path that touches a connected account's own data goes through this
package: the free refresh at connect, every paid channel refresh (1 credit,
cached an hour) and the voice rebuild. They share one activity table
(``x_import_runs``) and one price list (2026-11-21: the import
product, its auto-update, scans and "Remove all" are gone).

**Three streams, two stores.** ``posts`` and ``replies`` are CONTENT: they land
in ``x_imported_*``, they are embedded, they feed the voice, and they settle on
rows SAVED. ``received_replies`` (replies other people left) lands in
``x_received_replies`` and is never in the voice corpus. The follow-graph
streams (``following``/``followers``) left with account health.

``classify.MODELS`` has exactly two entries: that is what makes
``voice.py`` structurally incapable of
ever seeing a received reply.

Module map — each under 500 lines, split on what it owns:

``classify``        the three streams, what the archive keeps, the column values
``pages``           the X timeline page walker
``ingest``          the content upsert (never rewrites)
``placeholders``    provisional rows and legacy stubs: what an ingestion upgrades
``profile``         the free profile refresh every ingestion carries
``voice``           the text style profile build, the post counts, the archive text search
``pricing``         hold and settlement arithmetic — the only money here
``runs``            gate, hold, progress, cancel, ONE settlement, reaper
``walk``            one content stream's walk: page loop, seen budget, ceiling
``execute``         what one refresh walks (90 days, 200 posts, a week's comments) and how it lands
``refresh``         THE entry: the hour's cache, the live run, the balance, the run
``refresh_profile`` the profile half of a refresh: name, avatar, bio, follower count
``connect``         the free refresh at connect
``read``            what the Data page and the connector card read

Nothing here is imported at ``app.main`` import time beyond the models — the
LLM/embedding entry points are all lazy (litellm costs ~7 s to import).
"""

from .classify import (  # noqa: F401
    CONTENT_STREAMS,
    IMPORT_MAX_ITEMS,
    PAGE_SIZE,
    UPDATE_MAX_ITEMS,
    STREAMS,
    classify_post,
    classify_reply,
    content_fields,
)
from .execute import run_connect_ingestion, run_x_data_run  # noqa: F401
from .profile import apply_timeline_profile  # noqa: F401
from .read import data_summaries_for_connections, list_content, summary  # noqa: F401
from .runs import (  # noqa: F401
    ActiveRunConflict,
    XDataRunCancelled,
    create_run,
    fail_stale_runs,
    finalize_run,
    reap_stale_runs_once,
    request_cancel,
)
from .voice import (  # noqa: F401
    refresh_voice_if_due,
    voice_post_count,
    voice_reply_count,
)

__all__ = [
    "ActiveRunConflict",
    "CONTENT_STREAMS",
    "IMPORT_MAX_ITEMS",
    "PAGE_SIZE",
    "STREAMS",
    "UPDATE_MAX_ITEMS",
    "XDataRunCancelled",
    "apply_timeline_profile",
    "classify_post",
    "classify_reply",
    "content_fields",
    "create_run",
    "data_summaries_for_connections",
    "fail_stale_runs",
    "finalize_run",
    "list_content",
    "reap_stale_runs_once",
    "refresh_voice_if_due",
    "request_cancel",
    "run_connect_ingestion",
    "run_x_data_run",
    "summary",
    "voice_post_count",
    "voice_reply_count",
]
