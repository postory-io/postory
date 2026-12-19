"""Reading an X account through the official X API v2, with the account's own OAuth 2.0 token.

Every read of a connected account's X data comes through here: its posts and
replies timelines (``GET /2/users/:id/tweets``), the replies other people left
(``GET /2/tweets/search/recent`` over one conversation), the mentions that hint at
new ones (``GET /2/users/:id/mentions``) and a handle's profile
(``GET /2/users/by/username/:username``). The scopes every connection already
holds (``tweet.read users.read``) cover them all.

The X developer account pays per item read, so a page asks for at most
:data:`MAX_RESULTS` items and only the expansions its reader uses.

What a refusal means is read from the HTTP status and X's problem ``type``,
never from its prose:

* **429** — X's window for this app is spent: :class:`XReadStop` ``http_429``,
  and ``x_read_capacity`` holds the wall until ``x-rate-limit-reset``;
* **401** — the grant is dead: ``token_expired`` (the reconnect prompt);
* an answer with no ``data`` whose only errors say the user is not found or not
  readable — ``user_unavailable``, X's verdict on the account, not a defect;
* anything else that is not a 200 — ``http_<code>``; a body that is not JSON
  raises ``ValueError`` (the caller's ``invalid_response``).
"""

from __future__ import annotations

import logging
from typing import Optional

import httpx

from app.services import x_read_capacity
from app.services.x_connector_auth import X_API_BASE

logger = logging.getLogger(__name__)

#: The most items one request may ask for (X's maximum on these endpoints).
MAX_RESULTS = 100
#: X's floor on ``max_results`` for timelines and search.
MIN_RESULTS = 5

TOKEN_EXPIRED = "token_expired"
USER_UNAVAILABLE = "user_unavailable"
ON_CLOUD = "account_on_postory_cloud"

TWEET_FIELDS = (
    "created_at,author_id,conversation_id,referenced_tweets,in_reply_to_user_id,"
    "public_metrics,attachments,entities,note_tweet,possibly_sensitive,lang,withheld"
)
USER_FIELDS = (
    "username,name,profile_image_url,description,public_metrics,verified_type,"
    "pinned_tweet_id,protected"
)
MEDIA_FIELDS = "type,url,preview_image_url,variants"

#: X's problem types that say a user (or a post) is not there for this reader.
_NOT_THERE = ("/2/problems/resource-not-found", "/2/problems/not-authorized-for-resource")


class XReadStop(Exception):
    """X answered in a way that ends this read; ``reason`` is the walk's stop reason."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def results(limit: Optional[int]) -> int:
    """``max_results`` for a page: the ask, inside X's bounds."""
    if not limit:
        return MAX_RESULTS
    return max(MIN_RESULTS, min(MAX_RESULTS, int(limit)))


async def read_token(connection) -> str:
    """The account's access token, refreshed first when it is about to expire.

    Raises :class:`XReadStop` ``token_expired`` when the grant is known dead
    (the refresh is ``token_refresh.ensure_x_token_fresh``, the one publishing
    uses), ``transport`` when X could not be reached for the refresh, and
    ``account_on_postory_cloud`` for an account whose token the cloud holds.
    """
    from sqlalchemy.orm import object_session

    from app.services.cloud_accounts import on_cloud
    from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh
    from app.services.x_connector_auth import x_requires_reauth

    if on_cloud(connection):
        raise XReadStop(ON_CLOUD)
    if x_requires_reauth(connection) or not connection.access_token:
        raise XReadStop(TOKEN_EXPIRED)
    if connection.token_status not in (None, "valid"):
        raise XReadStop(TOKEN_EXPIRED)
    db = object_session(connection)
    if db is not None:
        try:
            usable = await ensure_x_token_fresh(connection, db)
        except XTokenRefreshTransient as exc:
            raise XReadStop("transport") from exc
        token = connection.access_token
        db.commit()  # the refresh may have written the row; no transaction across the reads
        if not usable:
            raise XReadStop(TOKEN_EXPIRED)
        return token
    return connection.access_token


def mark_token_dead(connection) -> None:
    """Flag a connection whose token X refused (401), so the user is asked to reconnect."""
    from sqlalchemy.orm import object_session

    if connection is None or connection.token_status == "expired":
        return
    connection.token_status = "expired"
    db = object_session(connection)
    if db is not None:
        db.commit()
    logger.info("X refused the token of connection %s on a read: marked expired", connection.id)


def _not_there(body) -> bool:
    """No ``data``, and X's errors say the subject is not found or not readable."""
    if not isinstance(body, dict) or body.get("data"):
        return False
    errors = [e for e in body.get("errors") or [] if isinstance(e, dict)]
    return bool(errors) and all(
        isinstance(e.get("type"), str) and e["type"].endswith(_NOT_THERE) for e in errors
    )


async def get(client: httpx.AsyncClient, path: str, params: dict, token: str) -> dict:
    """One GET of the X API; the JSON body of a 200, else :class:`XReadStop`.

    Transport errors propagate (``httpx.HTTPError``): the caller tells a first
    page's loss from a later one's.
    """
    resp = await client.get(
        f"{X_API_BASE}{path}", params=params, headers={"Authorization": f"Bearer {token}"}
    )
    if resp.status_code == 429:
        try:
            reset = int(resp.headers.get("x-rate-limit-reset") or 0)
        except ValueError:
            reset = 0
        x_read_capacity.note_rate_limited(reset or None)
        logger.warning(
            "X API %s answered 429 (reset %s)", path.split("/")[-1], reset or "unknown",
            extra={"failure_kind": "x_read_rate_limited", "platform": "x"},
        )
        raise XReadStop("http_429")
    if resp.status_code == 401:
        raise XReadStop(TOKEN_EXPIRED)
    try:
        body = resp.json()
    except ValueError:
        if resp.status_code == 200:
            raise
        body = None
    if _not_there(body):
        raise XReadStop(USER_UNAVAILABLE)
    if resp.status_code != 200:
        logger.warning(
            "X API %s answered %s: %s", path.split("/")[-1], resp.status_code, resp.text[:300],
            extra={"failure_kind": "x_data_provider", "platform": "x"},
        )
        raise XReadStop(f"http_{resp.status_code}")
    if not isinstance(body, dict):
        raise ValueError("X API answered no JSON object")
    return body


def timeline_params(
    *, limit: Optional[int], cursor: Optional[str], exclude: tuple[str, ...], parents: bool,
) -> dict:
    """``GET /2/users/:id/tweets`` parameters. ``parents`` expands the replied-to,
    quoted and reposted posts (and their authors): a replies or repost reader needs
    them, the posts stream does not, and every expanded post is a read."""
    expansions = ["author_id", "attachments.media_keys"]
    if parents:
        expansions += ["referenced_tweets.id", "referenced_tweets.id.author_id"]
    params = {
        "max_results": str(results(limit)),
        "tweet.fields": TWEET_FIELDS,
        "user.fields": USER_FIELDS,
        "media.fields": MEDIA_FIELDS,
        "expansions": ",".join(expansions),
    }
    if exclude:
        params["exclude"] = ",".join(exclude)
    if cursor:
        params["pagination_token"] = cursor
    return params


def search_params(query: str, *, limit: Optional[int], cursor: Optional[str] = None,
                  since_id: Optional[int] = None) -> dict:
    """``GET /2/tweets/search/recent`` and ``/2/users/:id/mentions`` parameters:
    each post with its author and the post it replies to."""
    params = {
        "max_results": str(results(limit)),
        "tweet.fields": TWEET_FIELDS,
        "user.fields": USER_FIELDS,
        "media.fields": MEDIA_FIELDS,
        "expansions": "author_id,attachments.media_keys,referenced_tweets.id,"
                      "referenced_tweets.id.author_id",
    }
    if query:
        params["query"] = query
    if cursor:
        params["next_token" if query else "pagination_token"] = cursor
    if since_id:
        params["since_id"] = str(since_id)
    return params


def next_cursor(payload: dict) -> Optional[str]:
    """The page's ``meta.next_token``, or None at the end."""
    meta = (payload or {}).get("meta") or {}
    token = meta.get("next_token")
    return str(token) if token else None


__all__ = [
    "MAX_RESULTS",
    "ON_CLOUD",
    "TOKEN_EXPIRED",
    "USER_UNAVAILABLE",
    "XReadStop",
    "get",
    "mark_token_dead",
    "next_cursor",
    "read_token",
    "results",
    "search_params",
    "timeline_params",
]
