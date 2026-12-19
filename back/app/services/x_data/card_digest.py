"""The connector card's one-liner — every account on the page, in ONE query.

Split out of ``read.py``: that module had reached the
500-line cap and this is the one section in it
with a seam of its own — a single hand-written aggregate SQL statement and the
function that shapes its rows. ``read.py`` re-exports
``data_summaries_for_connections``, so every caller keeps the spelling it has
always had (``read.data_summaries_for_connections``, the ``x_data`` façade, the
accounts' data route).

The accounts page polls this list once a second while a connection is
processing, so a query per card is not acceptable — hence the one
statement below rather than a loop over ``summary``.
"""

from __future__ import annotations


from sqlalchemy import text
from sqlalchemy.orm import Session


# --------------------------------------------------------------------------- #
# The accounts list — ONE query for every card
# --------------------------------------------------------------------------- #
_SUMMARIES_SQL = text(
    """
    WITH ids AS (SELECT unnest(CAST(:ids AS uuid[])) AS cid),
    p AS (
        SELECT social_connection_id AS cid, count(*) AS n, max(posted_at) AS newest
          FROM x_imported_posts
         WHERE social_connection_id IN (SELECT cid FROM ids)
         GROUP BY 1
    ),
    r AS (
        SELECT social_connection_id AS cid, count(*) AS n, max(posted_at) AS newest
          FROM x_imported_replies
         WHERE social_connection_id IN (SELECT cid FROM ids)
         GROUP BY 1
    ),
    a AS (
        -- The live run, for the card's "Refreshing…" line (`mode` is null on
        -- every run since the import product went, 2026-11-21).
        SELECT DISTINCT ON (social_connection_id)
               social_connection_id AS cid, id AS run_id, kind, mode, progress_pct
          FROM x_import_runs
         WHERE social_connection_id IN (SELECT cid FROM ids)
           AND status IN ('pending', 'running')
         ORDER BY social_connection_id, created_at DESC
    ),
    l AS (
        -- `error_code` and `error_message` ride along with the status because a
        -- red card that cannot say why is a card the user has to open the
        -- drawer to read. Both columns are written only by
        -- `run_state.finalize_run`'s callers, all of which store a user-safe
        -- sentence — the same reason `read.serialize_run` now carries the
        -- message on the run LIST.
        SELECT DISTINCT ON (social_connection_id)
               social_connection_id AS cid, status AS last_status, completed_at,
               error_code, error_message
          FROM x_import_runs
         WHERE social_connection_id IN (SELECT cid FROM ids)
           AND status IN ('completed', 'partial', 'failed', 'cancelled')
         ORDER BY social_connection_id, created_at DESC
    ),
    f AS (
        -- When the account's data was last refreshed: the START of its last
        -- successful refresh (or pre-refresh connect) — `refresh.refreshed_at`.
        SELECT social_connection_id AS cid,
               max(COALESCE(started_at, created_at)) AS refreshed_at
          FROM x_import_runs
         WHERE social_connection_id IN (SELECT cid FROM ids)
           AND kind IN ('refresh', 'connect')
           AND status IN ('completed', 'partial')
         GROUP BY 1
    ),
    d AS (
        -- When the held data was last fetched by a run of ANY kind (an import
        -- from before refreshes too): the card says "Data from …" for posts
        -- held while nothing has refreshed. A style profile fetches nothing.
        SELECT social_connection_id AS cid,
               max(COALESCE(completed_at, started_at, created_at)) AS data_from
          FROM x_import_runs
         WHERE social_connection_id IN (SELECT cid FROM ids)
           AND kind NOT IN ('voice', 'voice_refresh', 'reset')
           AND status IN ('completed', 'partial')
         GROUP BY 1
    )
    SELECT c.id AS cid,
           COALESCE(p.n, 0) AS posts,
           COALESCE(r.n, 0) AS replies,
           GREATEST(p.newest, r.newest) AS last_updated_at,
           f.refreshed_at, d.data_from,
           a.run_id, a.kind, a.mode, a.progress_pct,
           l.last_status, l.completed_at,
           l.error_code AS last_error_code, l.error_message AS last_error_message
      FROM social_connections c
      LEFT JOIN p ON p.cid = c.id
      LEFT JOIN r ON r.cid = c.id
      LEFT JOIN a ON a.cid = c.id
      LEFT JOIN l ON l.cid = c.id
      LEFT JOIN f ON f.cid = c.id
      LEFT JOIN d ON d.cid = c.id
     WHERE c.id IN (SELECT cid FROM ids)
    """
)


def data_summaries_for_connections(
    db: Session,
    connection_ids,
    **_retired,
) -> dict:
    """``{connection_id: ConnectorDataSummary}`` for the accounts list.

    One round trip for every card on the page. Non-archive connections may be
    passed in freely — they come back with zero counts and no refresh stamp.

    ``refreshed_at`` is the card's "Data refreshed …" line.
    ``autoupdate`` is the retired schedule, always off, kept until
    the card stops reading it.
    """
    ids = [str(cid) for cid in connection_ids or []]
    if not ids:
        return {}
    rows = db.execute(_SUMMARIES_SQL, {"ids": ids}).fetchall()
    out = {}
    for row in rows:
        out[row.cid] = {
            "posts": row.posts,
            "replies": row.replies,
            "last_updated_at": row.last_updated_at,
            "refreshed_at": row.refreshed_at,
            "data_from": row.data_from,
            "autoupdate": {
                "enabled": False, "interval_days": None, "next_run_at": None,
                "paused_reason": None, "slowed": None,
            },
            "active_run": (
                {
                    "id": str(row.run_id),
                    "kind": row.kind,
                    "mode": row.mode,
                    "pct": row.progress_pct,
                }
                if row.run_id
                else None
            ),
            "last_status": row.last_status,
            # Named after `last_status`, which is how this digest spells every
            # last-run field: the card explains a failed run in its own words.
            "last_error_code": row.last_error_code,
            "last_error_message": row.last_error_message,
        }
    return out
