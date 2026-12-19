"""The profile half of an Instagram or Facebook Page refresh (``refresh_profile``).

* **Instagram** — ``GET /{ig-user-id}?fields=followers_count,follows_count,
  media_count,username,name,profile_picture_url,biography`` on the row's own host:
  name, avatar, bio and the three counts (followers, following, posts).
* **Facebook Page** — ``GET /{page-id}?fields=followers_count,fan_count,name,
  username,picture,about``: the Page's name, picture, about text and its follower
  count (``followers_count``; ``fan_count``, its likes, only when Meta gives no
  follower count).

Each answers ``refresh_profile.FRESH``, ``FAILED`` or ``TOKEN_EXPIRED`` (a
190/102: the row is marked dead, ``meta_oauth.mark_token_dead``). The counts
land through ``metric_days.record_followers``, the one setter of audience counts.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from .metric_days import record_followers
from .pages_instagram import terminal

logger = logging.getLogger(__name__)

IG_FIELDS = "followers_count,follows_count,media_count,username,name,profile_picture_url,biography"
FB_FIELDS = "followers_count,fan_count,name,username,picture.type(large),about"


async def _get(url: str, params: dict) -> httpx.Response:
    async with httpx.AsyncClient(timeout=30.0) as client:
        return await client.get(url, params=params)


def _dead(db: Session, connection, response: httpx.Response) -> str:
    from app.services.connectors.meta_oauth import mark_token_dead, oauth_error_code

    from .refresh_profile import TOKEN_EXPIRED

    mark_token_dead(db, connection, error_code=oauth_error_code(response))
    return TOKEN_EXPIRED


async def read_instagram(db: Session, connection, token, user_id) -> str:
    from app.services.connectors.instagram_graph import graph_base

    from .refresh_profile import FAILED, FRESH

    base = graph_base(connection)
    db.commit()  # no transaction across the call
    response = await _get(f"{base}/{user_id}", {"fields": IG_FIELDS, "access_token": token})
    if response.status_code != 200:
        if terminal(response):
            return _dead(db, connection, response)
        logger.warning("x_data: instagram profile answered %s", response.status_code)
        return FAILED
    body = response.json()
    if body.get("followers_count") is None:
        return FAILED
    connection.platform_username = body.get("username") or connection.platform_username
    connection.platform_display_name = body.get("name") or connection.platform_display_name
    connection.platform_avatar_url = body.get("profile_picture_url") or connection.platform_avatar_url
    if body.get("biography") is not None:
        connection.bio = body.get("biography")
    now = datetime.now(timezone.utc)
    record_followers(
        connection, body.get("followers_count"), now,
        following=body.get("follows_count"), posts=body.get("media_count"),
    )
    connection.profile_refreshed_at = now
    db.commit()
    return FRESH


async def read_facebook(db: Session, connection, token, page_id) -> str:
    from app.services.connectors.meta_oauth import FACEBOOK_GRAPH

    from .refresh_profile import FAILED, FRESH

    response = await _get(f"{FACEBOOK_GRAPH}/{page_id}", {"fields": FB_FIELDS, "access_token": token})
    if response.status_code != 200:
        if terminal(response):
            return _dead(db, connection, response)
        logger.warning("x_data: facebook page profile answered %s", response.status_code)
        return FAILED
    body = response.json()
    followers = body.get("followers_count")
    if followers is None:
        followers = body.get("fan_count")
    if followers is None:
        return FAILED
    connection.platform_display_name = body.get("name") or connection.platform_display_name
    connection.platform_username = body.get("username") or connection.platform_username
    picture = ((body.get("picture") or {}).get("data") or {}).get("url")
    connection.platform_avatar_url = picture or connection.platform_avatar_url
    if body.get("about") is not None:
        connection.bio = body.get("about")
    now = datetime.now(timezone.utc)
    record_followers(connection, followers, now)
    connection.profile_refreshed_at = now
    db.commit()
    return FRESH


__all__ = ["FB_FIELDS", "IG_FIELDS", "read_facebook", "read_instagram"]
