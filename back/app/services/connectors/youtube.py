"""YouTube connect: Google's consent for one channel, the channel's row, refresh, revoke.

The calls, as Google documents them (read 2026-11-25):

- consent and token: ``connectors/google_oauth.py`` with the "Postory YouTube"
  Cloud project's own client and the two narrowest scopes, ``youtube.upload``
  (upload videos, set their thumbnails) and ``youtube.readonly`` (the channel's
  id, title and picture) — plan decision 2;
- the channel: ``GET youtube/v3/channels?part=snippet,statistics&mine=true`` (1
  quota unit; ``fields`` names exactly what is read). Google's account chooser
  picks one channel per consent (a brand channel is its own Google identity), so one consent is one row: its
  ``platform_user_id`` is the channel id (``UC…``), its handle the channel's
  ``@handle`` (``customUrl``), else its title. A Google account with no channel
  answers no item (or ``youtubeSignupRequired``): the connect is refused. Any
  refusal after the consent revokes the fresh grant, so nothing lingers at Google.

Reconnecting the same channel updates its row (``meta_connect.upsert_connection``);
through another Google account, the replaced grant is revoked once no row of its
consent is left. Both, as a disconnect, by the retried ``connector_revoke`` task.
A disconnect revokes the grant at Google once no row of its consent is left. What
we keep, for how long and what deletes it: ``connectors/youtube_data.py``.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services import oauth_attempts
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import google_oauth

logger = logging.getLogger(__name__)

PLATFORM = "youtube"
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
SCOPES = (UPLOAD_SCOPE, READONLY_SCOPE)
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
#: What ``fetch_channel`` reads of ``channels.list``, and nothing else.
CHANNEL_FIELDS = ("items(id,snippet(title,customUrl,thumbnails(default/url,medium/url,high/url)),"
                  "statistics(subscriberCount,hiddenSubscriberCount))")
TOKEN_URL = google_oauth.TOKEN_URL
REVOKE_URL = google_oauth.REVOKE_URL
STATE_PREFIX = "youtube:oauth:state:"

# The codes the routes answer (the front branches on these, never on detail).
NOT_CONFIGURED = "youtube_not_configured"
STATE_INVALID = "youtube_state_invalid"
EXCHANGE_FAILED = "youtube_exchange_failed"
PERMISSIONS_DECLINED = "youtube_permissions_declined"
SIGNUP_REQUIRED = "youtube_signup_required"
REQUEST_FAILED = "youtube_request_failed"

#: YouTube's reason for an account without a channel (``errors[].reason``).
_NO_CHANNEL_REASON = "youtubeSignupRequired"


def credentials() -> dict[str, str]:
    """The YouTube project's own OAuth client; unset: 503."""
    if not settings.youtube_client_id or not settings.youtube_client_secret:
        raise CodedHTTPException(503, detail="Connecting YouTube is not set up yet.", code=NOT_CONFIGURED)
    return {"client_id": settings.youtube_client_id, "client_secret": settings.youtube_client_secret}


def _declined(missing: list[str]) -> CodedHTTPException:
    return CodedHTTPException(
        400, detail="Postory needs to upload videos and see your channel. Connect again and tick both boxes: "
                    "Manage your YouTube videos and View your YouTube account.",
        code=PERMISSIONS_DECLINED, fields={"missing": missing},
    )


def _forget_revoked(db: Session, rows: list[SocialConnection]) -> None:
    from app.services.connectors.youtube_data import forget_revoked  # youtube_data reads this module

    forget_revoked(db, rows)


GOOGLE = google_oauth.GoogleConnect(
    platform=PLATFORM, scopes=SCOPES, credentials=credentials,
    redirect_uri=lambda: settings.youtube_redirect_uri, state_prefix=STATE_PREFIX,
    state_invalid=STATE_INVALID, exchange_failed=EXCHANGE_FAILED, declined=_declined,
    on_revoked=_forget_revoked,
)


def auth_url(user_id) -> dict:
    return GOOGLE.auth_url(user_id)


def _reason(response: httpx.Response) -> str | None:
    """The first ``errors[].reason`` of a failed YouTube answer."""
    try:
        errors = (response.json().get("error") or {}).get("errors") or []
    except (ValueError, AttributeError):
        return None
    return next((e.get("reason") for e in errors if isinstance(e, dict)), None)


def _no_channel() -> CodedHTTPException:
    return CodedHTTPException(400, detail="This Google account has no YouTube channel yet.", code=SIGNUP_REQUIRED)


def _avatar(snippet: dict) -> str | None:
    thumbnails = snippet.get("thumbnails") or {}
    for size in ("high", "medium", "default"):
        url = (thumbnails.get(size) or {}).get("url")
        if url:
            return url
    return None


async def fetch_channel(client: httpx.AsyncClient, token: str) -> dict:
    """The consent's channel: ``id``, ``handle``, ``title``, ``avatar_url``, ``subscribers``. A title or
    handle no text can be told from (``youtube_chats.can_be_told``: "A", an emoji, "YouTube") is never read, so
    nothing stores, shows or tells it: the title is then the handle, else the channel's id."""
    from app.services.connectors.youtube_chats import can_be_told

    response = await client.get(CHANNELS_URL, params={"part": "snippet,statistics", "mine": "true",
                                                      "fields": CHANNEL_FIELDS},
                                headers={"Authorization": f"Bearer {token}"})
    if not response.is_success:
        reason = _reason(response)
        if reason == _NO_CHANNEL_REASON:
            raise _no_channel()
        logger.warning("YouTube channels.list refused: %s %s", response.status_code, reason)
        raise CodedHTTPException(502, detail="YouTube did not share your channel. Try connecting again.",
                                 code=REQUEST_FAILED,
                                 fields={"http_status": response.status_code, "provider_reason": reason})
    items = response.json().get("items") or []
    if not items or not items[0].get("id"):
        raise _no_channel()
    channel = items[0]
    snippet = channel.get("snippet") or {}
    statistics = channel.get("statistics") or {}
    subscribers = statistics.get("subscriberCount")
    handle, title = (snippet.get("customUrl") or "").lstrip("@"), snippet.get("title")
    handle = handle if can_be_told(handle) else None
    return {
        "id": channel["id"],
        "handle": handle,
        "title": title if can_be_told(title) else handle or channel["id"],
        "avatar_url": _avatar(snippet),
        "subscribers": int(subscribers) if subscribers and not statistics.get("hiddenSubscriberCount") else None,
    }


def _held_grant(db: Session, user_id, channel_id: str) -> SocialConnection | None:
    """This user's row of the channel, if any."""
    return db.query(SocialConnection).filter(
        SocialConnection.user_id == user_id, SocialConnection.platform == PLATFORM,
        SocialConnection.platform_user_id == channel_id,
    ).first()


def _revoke_later(row_id, refresh_token: str, platform_auth_meta: str | None) -> None:
    """Revoke a grant no row holds any more, once no row of its consent is left
    (``connector_revoke``: retried; the connect waits for nothing)."""
    from app.services.connector_revoke import RevokeTarget, enqueue_revoke

    enqueue_revoke(RevokeTarget(
        connection_id=str(row_id), platform=PLATFORM, auth_version=None, access_token=None,
        refresh_token=refresh_token, platform_auth_meta=platform_auth_meta,
    ))


async def connect(db: Session, user, code: str, state: str) -> SocialConnection:
    """Spend Google's code and connect (or reconnect) the consent's channel."""
    from app.services.connectors.meta_connect import upsert_connection
    from app.services.connectors.youtube_data import forget_old_names

    GOOGLE.consume(user.id, state)
    db.commit()  # no transaction open across Google's calls
    async with httpx.AsyncClient(timeout=20) as client:
        grant = await GOOGLE.exchange_code(client, code)
        oauth_attempts.mark_exchanged()
        auth_meta = {"consent": grant["consent"]}
        try:
            channel = await fetch_channel(client, grant["access_token"])
            held = _held_grant(db, user.id, channel["id"])
            old_row, old_meta, old_token = (
                (held.id, held.platform_auth_meta, held.refresh_token) if held is not None else (None, None, None))
            if held is not None:
                # Only the channel is read here, not its videos: their re-check keeps its own date.
                from app.services.connectors.youtube_data import VIDEOS_READ_AT, videos_read_at

                auth_meta[VIDEOS_READ_AT] = videos_read_at(held).isoformat()
            connection = upsert_connection(
                db, user.id, PLATFORM,
                platform_user_id=channel["id"], username=channel["handle"] or channel["title"],
                display_name=channel["title"], avatar_url=channel["avatar_url"],
                followers_count=channel["subscribers"],
                access_token=grant["access_token"], refresh_token=grant["refresh_token"],
                expires_in=grant["expires_in"], granted=grant["scopes"],
                auth_meta=auth_meta,
                # With the credentials, never after: the 30-day clock of ``youtube_data`` starts here (its
                # sweep removes a channel by it), and a count hidden now leaves no older one.
                read_fields={"profile_refreshed_at": datetime.now(timezone.utc),
                             "followers_count": channel["subscribers"]},
                before_update=lambda row: forget_old_names(db, row, channel),
            )
        except Exception:
            # No channel, YouTube's failure, the plan's account limit, another user's channel: no row
            # keeps this grant. A live row of the same Google account keeps its own (one grant).
            db.rollback()
            _revoke_later(user.id, grant["refresh_token"], json.dumps(auth_meta))
            raise
    if not getattr(connection, "is_reconnect", False):
        # A new row: what the user wrote for a YouTube channel they disconnected comes back to its drafts.
        from app.services.connectors.youtube_data import adopt_authored

        adopt_authored(db, user.id, connection.id)
    db.commit()
    # Another Google account took the channel over: the old one's grant stays at Google unless revoked.
    # The same account (same consent) holds one grant per client, so revoking its old token would end the new one;
    # a row with no consent key (unknown account) is left alone for the same reason.
    old_consent = json.loads(old_meta or "{}").get("consent")
    if old_token and old_consent and old_consent != grant["consent"]:
        _revoke_later(old_row, old_token, old_meta)
    return connection


def revoke_if_last(platform_auth_meta: str | None, refresh_token: str | None, timeout: float) -> None:
    """Revoke a deleted row's grant at Google once no row of its consent is left
    (``connector_revoke``; raises on a failed call, the caller logs it)."""
    GOOGLE.revoke_if_last(platform_auth_meta, refresh_token, timeout)
