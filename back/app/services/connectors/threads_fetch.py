"""Threads Graph reads: posts + insights, replies, and the follower count.

Not to be confused with ``app.services.threads_fetch`` (the per-media insight
fetcher and ``ThreadsFetchItems``), which this module imports.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx

from app.services.connectors.errors import (
    THREADS_API_BASE,
    ThreadsTokenExpired,
    _threads_oauth_error_code,
)
from app.services.threads_fetch import ThreadsFetchItems, fetch_media_insights

logger = logging.getLogger(__name__)


def _is_permission_code(code: object) -> bool:
    """Meta's permission-denied codes: 10 and the 200-299 "API Permission" range.

    The code alone decides; Meta's message wording is never read.
    """
    return isinstance(code, int) and (code == 10 or 200 <= code <= 299)


async def fetch_threads_posts_and_insights(access_token: str, max_posts: int = 200) -> list[dict]:
    """Fetch posts and insights without hiding provider failures as empty data."""
    # graph.threads.net is intermittently slow from prod; the httpx default 5s
    # ReadTimeout is too aggressive and a single slow page read would otherwise
    # abort the whole background analysis. Give it room, and tolerate transient
    # network errors mid-pagination by keeping whatever pages we already have
    # (same graceful-degradation the /me/replies fetcher already uses).
    async with httpx.AsyncClient(timeout=30.0) as client:
        since_date = datetime.now(timezone.utc) - timedelta(days=365)
        all_posts: list[dict] = []
        after_cursor = None
        source_complete = True

        # Paginate to get up to max_posts
        while len(all_posts) < max_posts:
            req_params = {
                "fields": "id,media_type,media_url,text,timestamp,permalink,is_quote_post,topic_tag",
                "since": since_date.strftime("%Y-%m-%d"),
                "limit": "50",
                "access_token": access_token,
            }
            if after_cursor:
                req_params["after"] = after_cursor

            try:
                posts_response = await client.get(
                    f"{THREADS_API_BASE}/me/threads", params=req_params
                )
            except httpx.RequestError as e:
                # ReadTimeout/ConnectError etc. — don't nuke the run. Keep the
                # pages collected so far; if that's zero the caller falls back to
                # the last good sync.
                logger.warning(
                    "Threads /me/threads network error (collected %d posts so far): %r",
                    len(all_posts), e,
                )
                source_complete = False
                break
            if posts_response.status_code != 200:
                logger.warning(
                    "Threads /me/threads returned %d (collected %d posts so far): %s",
                    posts_response.status_code,
                    len(all_posts),
                    posts_response.text[:300],
                )
                source_complete = False
                break

            data = posts_response.json()
            page_posts = data.get("data", [])
            if not page_posts:
                break

            all_posts.extend(page_posts)

            # Check for next page
            paging = data.get("paging", {})
            cursors = paging.get("cursors", {})
            after_cursor = cursors.get("after")
            if not after_cursor or not paging.get("next"):
                break

        # Truncate to max_posts
        all_posts = all_posts[:max_posts]

        # A repost (REPOST_FACADE) is someone else's post: Meta returns no
        # metrics for it, so asking would mark every repost-er's sync partial.
        insights_results = await fetch_media_insights(
            client,
            api_base=THREADS_API_BASE,
            access_token=access_token,
            media_ids=(
                p["id"] for p in all_posts if p.get("media_type") != "REPOST_FACADE"
            ),
            kind="post",
        )
        insights_map = {r["id"]: r for r in insights_results}

        # Merge insights into posts
        for post in all_posts:
            ins = insights_map.get(post["id"], {})
            post["insights_available"] = bool(ins.get("insights_available"))
            post["insights_complete"] = bool(ins.get("insights_complete"))
            post["insights_metrics_available"] = list(
                ins.get("insights_metrics_available") or []
            )
            post["views_available"] = bool(ins.get("views_available"))
            post["views"] = ins.get("views", 0)
            post["likes"] = ins.get("likes", 0)
            post["replies"] = ins.get("replies", 0)
            post["reposts"] = ins.get("reposts", 0)
            post["quotes"] = ins.get("quotes", 0)
            post["shares"] = ins.get("shares", 0)

        return ThreadsFetchItems(
            sorted(
                all_posts,
                key=lambda p: p.get("timestamp", ""),
                reverse=True,
            ),
            source_complete=source_complete,
            insights_complete=all(
                bool(result.get("insights_complete")) for result in insights_results
            ),
        )


async def fetch_threads_replies(
    access_token: str,
    max_replies: int = 200,
) -> tuple[list[dict], bool | None]:
    """Fetch the user's most recent replies via the Threads API ``/me/replies``.

    Mirrors the posts fetcher: paginate up to ``max_replies`` recent replies over
    a 1-year window and store the full reply objects (text/timestamp/permalink).
    We store the recent replies regardless of age — the analyzer derives the
    7-day reply-cadence window from these rows itself, and the rest stay available
    for the connector insights view / future use. Replies are not vectorized.
    Their display metrics are fetched with bounded concurrency.

    Returns ``(replies, reply_permission)`` where ``replies`` is sorted by
    timestamp descending (most recent first) and ``reply_permission`` is the
    empirically-detected ``threads_read_replies`` verdict: ``True`` if
    ``/me/replies`` responded 200 (even with zero replies), ``False`` if Meta
    returned a permission code (10 or 200-299), ``None`` if we couldn't tell
    (transient/other error — caller should leave any stored flag unchanged).
    """
    # Transient Meta errors on /me/replies are common; a single hiccup must not
    # zero out the whole reply set or leave the permission verdict unknown (which
    # would drop the reply-cadence block AND hide it from the reconnect detector).
    # Retry each page a few times on transient (non-200 non-code-10) failures. A
    # code 10 (missing threads_read_replies) is permanent — stop immediately and
    # record the False verdict rather than burning retries on it.
    max_attempts = 3
    retry_backoff = (1.0, 2.0)  # seconds slept before the next retry

    async with httpx.AsyncClient(timeout=30.0) as client:
        since_date = datetime.now(timezone.utc) - timedelta(days=365)
        all_replies: list[dict] = []
        after_cursor = None
        reply_permission: bool | None = None
        source_complete = True

        while len(all_replies) < max_replies:
            req_params = {
                "fields": (
                    "id,media_type,media_url,text,timestamp,permalink,"
                    "is_reply,is_quote_post,root_post{id},"
                    "replied_to{id,text,username,permalink,timestamp}"
                ),
                "since": since_date.strftime("%Y-%m-%d"),
                "limit": "50",
                "access_token": access_token,
            }
            if after_cursor:
                req_params["after"] = after_cursor

            resp = None
            permission_denied = False
            for attempt in range(max_attempts):
                try:
                    resp = await client.get(
                        f"{THREADS_API_BASE}/me/replies", params=req_params
                    )
                except httpx.RequestError as e:
                    logger.warning(
                        "Threads /me/replies request error (attempt %d/%d): %s",
                        attempt + 1, max_attempts, e,
                    )
                    resp = None

                if resp is not None and resp.status_code == 200:
                    break

                if resp is not None:
                    try:
                        err = resp.json().get("error", {})
                    except Exception:
                        err = {}
                    if _is_permission_code(err.get("code")):
                        # Missing threads_read_replies — permanent until the user
                        # reconnects. Record the verdict and stop; retrying the
                        # same denied scope is futile.
                        reply_permission = False
                        permission_denied = True
                        break
                    logger.warning(
                        "Threads /me/replies returned %d (attempt %d/%d, collected %d): %s",
                        resp.status_code, attempt + 1, max_attempts,
                        len(all_replies), resp.text[:300],
                    )

                if attempt < max_attempts - 1:
                    await asyncio.sleep(retry_backoff[min(attempt, len(retry_backoff) - 1)])

            if permission_denied:
                break
            if resp is None or resp.status_code != 200:
                # Exhausted retries on a transient failure — stop with whatever we
                # collected. Leave reply_permission unchanged (None on the first
                # page) so a transient blip never masquerades as a missing scope.
                logger.warning(
                    "Threads /me/replies gave up after %d attempts (collected %d)",
                    max_attempts, len(all_replies),
                )
                source_complete = False
                break

            # A 200 (even with an empty page) proves the token carries
            # threads_read_replies.
            if reply_permission is None:
                reply_permission = True

            data = resp.json()
            page = data.get("data", [])
            if not page:
                break
            all_replies.extend(page)

            paging = data.get("paging", {})
            after_cursor = paging.get("cursors", {}).get("after")
            if not after_cursor or not paging.get("next"):
                break

        all_replies = all_replies[:max_replies]

        insights_results = await fetch_media_insights(
            client,
            api_base=THREADS_API_BASE,
            access_token=access_token,
            media_ids=(r["id"] for r in all_replies),
            kind="reply",
        )
        insights_map = {r["id"]: r for r in insights_results}

        for reply in all_replies:
            ins = insights_map.get(reply["id"], {})
            reply["insights_available"] = bool(ins.get("insights_available"))
            reply["insights_complete"] = bool(ins.get("insights_complete"))
            reply["insights_metrics_available"] = list(
                ins.get("insights_metrics_available") or []
            )
            reply["views_available"] = bool(ins.get("views_available"))
            reply["views"] = ins.get("views", 0)
            reply["likes"] = ins.get("likes", 0)
            reply["replies"] = ins.get("replies", 0)
            reply["reposts"] = ins.get("reposts", 0)
            reply["quotes"] = ins.get("quotes", 0)
            reply["shares"] = ins.get("shares", 0)

            # Map the replied-to post into the `parent` shape the insights UI
            # renders ("Replying to @author" + the parent's text). The Threads
            # API expands these subfields inline, so no extra request is needed.
            rt = reply.get("replied_to") or {}
            if rt.get("id"):
                reply["parent"] = {
                    "id": rt.get("id"),
                    "text": rt.get("text"),
                    "author_username": rt.get("username"),
                    "permalink": rt.get("permalink"),
                    "timestamp": rt.get("timestamp"),
                }

        logger.info(
            "fetch_threads_replies: collected %d replies (max=%d, reply_permission=%s)",
            len(all_replies),
            max_replies,
            reply_permission,
        )
        return (
            ThreadsFetchItems(
                sorted(
                    all_replies,
                    key=lambda r: r.get("timestamp", ""),
                    reverse=True,
                ),
                source_complete=source_complete,
                insights_complete=all(
                    bool(result.get("insights_complete"))
                    for result in insights_results
                ),
            ),
            reply_permission,
        )


async def fetch_threads_followers_count(
    access_token: str, user_id: str
) -> int | None:
    """Fetch just the Threads follower count (one call, no engagement window).

    Used to persist ``followers_count`` on the connection during a refresh so
    the detail/insights page can read it from the DB instead of making a live
    call on every page view. Returns None on any failure (caller keeps the
    last-known stored value).
    """
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{THREADS_API_BASE}/{user_id}/threads_insights",
                params={"metric": "followers_count", "access_token": access_token},
            )
        if resp.status_code != 200:
            logger.warning("Threads followers_count fetch failed: %s", resp.text[:200])
            if _threads_oauth_error_code(resp) in (102, 190):
                raise ThreadsTokenExpired()
            return None
        for m in resp.json().get("data", []):
            if m.get("name") == "followers_count":
                tv = m.get("total_value", {}).get("value")
                if tv is not None:
                    return int(tv)
    except ThreadsTokenExpired:
        raise
    except Exception:
        logger.exception("Failed to fetch Threads followers_count")
    return None
