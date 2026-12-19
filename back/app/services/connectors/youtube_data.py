"""What Postory keeps from the YouTube API, how long, and what deletes it.

YouTube API Services Developer Policies III.D.2 and III.E.4 (read 2026-11-30):
a client deletes a user's API data within 7 days of a revoke, refreshes or
deletes every other stored API field at least every 30 days, and checks every 30
days that it is still authorized to hold statistics (the subscriber count). Privacy
§14k and /data-deletion say the same; this module is the code they describe.

What we keep while a channel is connected (``social_connections``): the
channel id, title, @handle, picture URL and subscriber count (``channels.list``),
the Google account's ``sub`` (``platform_auth_meta.consent``) and the tokens,
encrypted; per upload, the video id, its link and the upload's state
(``confirmed_settings["youtube_state"]``) on the delivery row.

- **Disconnect** deletes the row and every delivery row of it, and clears the
  video ids, links and upload state from the direct-publish rows that outlive
  it as the plan meter (``scrub_deliveries`` from ``lifecycle.disconnect_connection``),
  what AI apps were answered about the channel (``forget_call_log``), and what the
  Postory Agent's chats hold of it as data (``youtube_chats.forget``); the token is revoked at Google (``connector_revoke``, retried for a day). A draft keeps
  what the user wrote for the channel (title, tags, description), which names no channel
  or video, for the next YouTube connect to take back (``keep_authored``,
  ``adopt_authored``).
- **A grant Google reports dead** (``invalid_grant``: the user removed Postory at
  myaccount.google.com/permissions, or the grant lapsed) clears at once the
  tokens, the subscriber count, the picture, the Google ``sub``, the video ids
  of finished uploads and the channel's webhook events with their deliveries,
  sent or pending (``forget_revoked``); a failed upload YouTube already holds keeps
  its state, so a retry after a reconnect never uploads it twice. The next pass, at
  most 6 hours on, removes a channel not reconnected since as a Disconnect would, and
  tells its owner (``connection_auth_alerts``): designed so that, with a pass missed, all of it
  is gone within a day of the revoke, and out of every backup (6 days) within 7.
- **Four passes a day** ask Google for a fresh token for each channel (free: a
  revoke shows within hours, not on the next use) — a broken one (``expired``,
  ``refresh_failed``) too, by ``GoogleConnect.probe_grant``, which changes nothing
  but on ``invalid_grant``. Three of them do that alone (``probe``).
- **The daily one** (``sweep``) also, every ``REFRESH_DAYS``, re-reads a live channel's
  data and asks YouTube for each of its stored video ids (``refresh_channel``: 1
  quota unit, and 1 per 50 videos); an id YouTube no longer returns goes with its
  link and upload state. A title, handle or picture that changed is cleared where the old one
  was copied, in the transaction that writes the new one (``forget_old_names``, a reconnect too);
  a clearing that failed leaves the old values in the row, unread, for the next daily pass.
  A reconnect reads the channel alone and leaves the videos' date (``VIDEOS_READ_AT``), as a
  dead grant does; at ``HARD_DAYS`` unchecked their ids and links go.
- **A channel that cannot be re-read** is designed to keep nothing past 30 days, backups included: each limit
  below, a day of the daily sweep, one sweep and one 3-hourly backup cleanup missed and a backup's
  6 days 3 hours stay under it (``tests/integration/services/test_youtube_data``). Unread for
  ``EXPIRE_DAYS`` it is marked ``expired``, so its owner is told to reconnect it
  (``connection_auth_alerts``); unread for ``STALE_DAYS`` it is removed as a
  Disconnect would, its grant revoked. Both need evidence about that channel — YouTube's
  own answer about it, or another channel read meanwhile — so a failure of ours
  (our quota, our client, Google down) only holds it: ``held``, an error in the sweep from
  its second failed day, its count and picture dropped at ``STALE_DAYS``. Unread for
  ``HARD_DAYS`` it is removed whatever the cause (III.E.4 makes no exception).
- **The removal is fail-closed**: a step that raises (a read at Google, the revoke, a clearing of copies, ``_apart``)
  is logged, queued again for a day where copies are left, and never keeps the row, its tokens or its stored
  values; a removal that itself raises blanks the row (``_blank``) and the next pass removes it; one bad row
  stops no other (``_each``). Alarms: an error for data held a day past ``HARD_DAYS`` (``_alarm_overdue``, every
  pass), and the heartbeats of both passes and of the backups' cleanup.
  What no code covers is the scheduler or the backup host being down: the pages say "designed".
- **No copy outside these names the channel**: a review link keeps a reference (``post_review/snapshot``), a
  failed delivery's reason says "your YouTube channel" (``dead_connection_deliveries``). A review copy from
  before that loses its names in the daily sweep (``post_review.forget_names``).
- **A delivery's upload state** (session URI, offsets) goes ``STALE_DAYS`` after its
  last attempt (``drop_old_state``): a retry of one that never became a video then
  starts a new upload. A video's id stays with it, re-checked weekly as above.
- **A chat's copy** of the handle, picture or a video link goes ``STALE_DAYS`` after the
  chat or turn that holds it was written (``forget_chats``), and what an AI app was answered about
  the channel ``STALE_DAYS`` after the call (``forget_call_log``). Until then the weekly re-read
  above keeps a copy true: it goes when its name or video does.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
from fastapi import HTTPException
from sqlalchemy import String, cast, func, null, or_, select, text
from sqlalchemy.orm import Session

from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.services import post_variants
from app.services.coded_http_error import CodedHTTPException
from app.services.connectors import youtube
from app.services.connectors.google_oauth import _DEAD as GOOGLE_DEAD

logger = logging.getLogger(__name__)

PLATFORM = youtube.PLATFORM
STATE_KEY = f"{PLATFORM}_state"
#: A live channel's data is re-read this often (well inside the 30 days).
REFRESH_DAYS = 7
#: A channel unread this long asks its owner to reconnect it, a week before it goes.
EXPIRE_DAYS = 12
#: A channel unread this long is removed, and upload state and chat copies this old dropped:
#: inside the 30 days with the daily sweep's lag and the backups' 6 days 3 hours.
STALE_DAYS = 19
#: A channel unread this long is removed whatever the cause.
HARD_DAYS = 20
#: A daily sweep meets an age some seconds short of its days: that counts as the days.
_SWEEP_JITTER = timedelta(hours=1)
#: ``platform_auth_meta``: when the stored videos were last re-checked, kept by a reconnect (it reads the
#: channel alone) and a dead grant until the next full re-read. Absent: with the channel (``profile_refreshed_at``).
VIDEOS_READ_AT = "videos_read_at"
#: A video uploaded this recently is not judged by ``videos.list`` yet.
_NEW_VIDEO_SECONDS = 24 * 3600
#: ``videos.list`` takes up to this many ids a call.
_IDS_PER_CALL = 50
#: What an upload's state keeps past ``STALE_DAYS`` once its video exists: our own
#: record of the delivery, and the id the weekly re-read checks.
_KEPT_STATE = frozenset({"phase", "video_id", "post_id", "permalink", "uploaded_at", "started_at", "size",
                         "unfinished_copies", "thumbnail", "note"})
_IN_FLIGHT = ("pending", "publishing")
#: YouTube's reasons about this channel or its Google account: no retry of ours changes them.
_CHANNEL_REASONS = frozenset({
    "authenticatedUserAccountClosed", "authenticatedUserAccountSuspended", "authenticatedUserNotChannel",
    "accountClosed", "accountSuspended", "accountDelegationForbidden", "channelClosed", "channelSuspended",
    "channelForbidden", "channelNotFound", "insufficientPermissions",
})
#: YouTube's reasons about our project (quota, key, API switched off): every channel meets them.
_OUR_REASONS = frozenset({
    "quotaExceeded", "dailyLimitExceeded", "dailyLimitExceededUnreg", "rateLimitExceeded", "userRateLimitExceeded",
    "accessNotConfigured", "keyInvalid", "keyExpired", "ipRefererBlocked",
})

# What a re-read of a channel came to (``refresh_channel``).
REFRESHED, FORGOTTEN = "refreshed", "forgotten"
#: YouTube's own answer about this channel, our project's failure, no answer either way.
CHANNEL_REFUSED, OUR_FAILURE, NO_ANSWER = "channel", "ours", "unknown"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _retry_needs_state(row, settings: dict | None) -> bool:
    """A failed delivery whose upload YouTube already holds (a session made, the last
    byte sent, the video accepted): a retry after a reconnect resumes it from this
    state (``YouTubeProvider.rearm_checkpoint``); without it, it uploads the video again."""
    from app.services.networks.youtube import PROVIDER

    state = (settings or {}).get(STATE_KEY)
    return row.status == "failed" and isinstance(state, dict) and PROVIDER.transfer_committed(state)


def scrub_deliveries(db: Session, connection_id, *, settled_only: bool) -> int:
    """Clear the YouTube video ids, links and upload state from a channel's delivery
    rows (no commit). ``settled_only`` leaves alone an upload still in flight, and a
    failed one YouTube already holds (``_retry_needs_state``): their state is what
    stops a retry uploading the video twice; the channel's removal
    clears them. A published post keeps its status and parts
    count; only its link to YouTube goes."""
    cleared = 0
    for model in (ScheduledPost, PublishTask):
        query = db.query(model).filter(model.social_connection_id == connection_id)
        if settled_only:
            query = query.filter(model.status.notin_(_IN_FLIGHT))
        for row in query.all():
            settings = row.confirmed_settings if isinstance(row.confirmed_settings, dict) else None
            if settled_only and _retry_needs_state(row, settings):
                continue
            cleared += _clear_delivery(row)
    return cleared


def _clear_delivery(row) -> bool:
    """One delivery row without its video id, link and upload state. False: it held none."""
    settings = row.confirmed_settings if isinstance(row.confirmed_settings, dict) else None
    if not (row.platform_post_id or row.platform_post_url or row.platform_post_ids
            or (settings and STATE_KEY in settings)):
        return False
    row.platform_post_id = None
    row.platform_post_url = None
    row.platform_post_ids = []
    if settings and STATE_KEY in settings:
        rest = {key: value for key, value in settings.items() if key != STATE_KEY}
        row.confirmed_settings = rest or None
    return True


def _state(row) -> dict:
    """The delivery's upload state (``confirmed_settings["youtube_state"]``)."""
    settings = row.confirmed_settings if isinstance(row.confirmed_settings, dict) else {}
    state = settings.get(STATE_KEY)
    return state if isinstance(state, dict) else {}


def _video_ids(row) -> set[str]:
    """The YouTube video ids a delivery row holds (its id, its parts, its upload state)."""
    from app.services.networks.youtube import PROVIDER

    held = {row.platform_post_id, _state(row).get("video_id"), *(row.platform_post_ids or [])}
    return {vid for vid in held if isinstance(vid, str) and PROVIDER.post_url(vid)}


def _settled(db: Session, model, connection_id):
    return db.query(model).filter(model.social_connection_id == connection_id, model.status.notin_(_IN_FLIGHT))


def stored_video_ids(db: Session, connection_id, now: datetime) -> list[str]:
    """The video ids a channel's finished deliveries hold, sent or failed; one uploaded
    within the day is left for the next re-read."""
    ids: set[str] = set()
    for model in (ScheduledPost, PublishTask):
        for row in _settled(db, model, connection_id).all():
            if float(_state(row).get("uploaded_at") or 0) <= now.timestamp() - _NEW_VIDEO_SECONDS:
                ids |= _video_ids(row)
    return sorted(ids)


def forget_videos(db: Session, connection_id, gone: set[str]) -> int:
    """Clear the delivery rows of videos YouTube no longer returns (no commit): id, link
    and upload state go, the post's status stays. A row another run holds is left for
    the next re-read. Their links go from the chats too, while their ids are still known."""
    from app.services.connectors import youtube_chats

    db.flush()  # the locked read below re-reads each row's channel too: the caller's write to it goes first
    cleared = 0
    connection = db.get(SocialConnection, connection_id) if gone else None
    if connection is not None:
        _apart(db, "the clearing of a gone video's links in the chats",
               lambda: youtube_chats.forget(db, connection, gone, links_only=True))
        _apart(db, "the clearing of a gone video in the AI app log",
               lambda: clear_call_log(db, connection.user_id, gone))
    for model in (ScheduledPost, PublishTask):
        rows = (_settled(db, model, connection_id).populate_existing().with_for_update(skip_locked=True).all()
                if gone else [])
        for row in rows:
            if _video_ids(row) & gone:
                cleared += _clear_delivery(row)
    return cleared


def drop_old_state(db: Session, connection_id, now: datetime) -> int:
    """Upload state ``STALE_DAYS`` old goes from finished deliveries (no commit): all of
    it without a video (counted from its last attempt), all but ``_KEPT_STATE`` with one
    (from its upload)."""
    cut, dropped = now - timedelta(days=STALE_DAYS), 0
    for model in (ScheduledPost, PublishTask):
        rows = (_settled(db, model, connection_id).filter(model.confirmed_settings.has_key(STATE_KEY))  # noqa: W601
                .populate_existing().with_for_update(skip_locked=True).all())
        for row in rows:
            state, kept = _state(row), {}
            since = row.attempted_at or row.created_at
            if state.get("video_id"):
                kept = {key: value for key, value in state.items() if key in _KEPT_STATE}
                if state.get("uploaded_at"):
                    since = datetime.fromtimestamp(float(state["uploaded_at"]), timezone.utc)
            if since > cut or (kept and kept == state):
                continue
            rest = {key: value for key, value in row.confirmed_settings.items() if key != STATE_KEY}
            row.confirmed_settings = {**rest, **({STATE_KEY: kept} if kept else {})} or None
            dropped += 1
    return dropped


def _all_video_ids(db: Session, connection_id) -> set[str]:
    ids: set[str] = set()
    for model in (ScheduledPost, PublishTask):
        for row in db.query(model).filter(model.social_connection_id == connection_id).all():
            ids |= _video_ids(row)
    return ids


def _apart(db: Session, what: str, clear) -> bool:
    """``clear()`` in a savepoint of its own: one that raises is undone and logged, and what else goes in
    the caller's transaction still goes. (The connection's savepoint: the session's would run the commit
    hooks of ``youtube_chats``, whose repeat, queued by the clearing's first line, tries again for a day.)"""
    db.flush()  # the caller's own writes stay outside it
    try:
        with db.connection().begin_nested():
            clear()
    except Exception as exc:  # noqa: BLE001 — its text may hold the data (a SQL statement's parameters)
        logger.error("YouTube: %s failed (%s); the rest went on", what, type(exc).__name__)
        return False
    return True


def forget_copies(db: Session, connection: SocialConnection) -> None:
    """The copies of the channel's data outside its row and deliveries (no commit): the AI app log, the chats, the
    webhook events (ones from before carry the handle and links). Read before its
    deliveries are scrubbed: they name its videos. Each apart: none that fails keeps the row and its tokens."""
    from app.services.webhooks.events import drop_connection_events

    _apart(db, "the clearing of the AI app log", lambda: forget_call_log(db, connection))
    _apart(db, "the clearing of the chats", lambda: forget_chats(db, connection))
    _apart(db, "the clearing of the webhook events",
           lambda: drop_connection_events(db, connection.user_id, connection.id))


def forget_chats(db: Session, connection: SocialConnection, before: datetime | None = None) -> int:
    """What the Postory Agent's chats hold of the channel as data (no commit); ``before``:
    only copies older than that."""
    from app.services.connectors import youtube_chats

    return youtube_chats.forget(db, connection, _all_video_ids(db, connection.id),
                                before=before.astimezone(timezone.utc).replace(tzinfo=None) if before else None)


def forget_old_names(db: Session, row: SocialConnection, channel: dict) -> None:
    """Before ``channel`` (``youtube.fetch_channel``) replaces the locked row's title, handle and
    picture (no commit: the caller's writes them): the old ones it changes go from the chats, as on a
    Disconnect, and from the AI app log, while the row still knows them."""
    from app.services.connectors import youtube_chats

    still = {v for v in (channel["handle"] or channel["title"], channel["title"], channel["avatar_url"],
                         row.platform_user_id) if v}
    names = [n for n in (row.platform_username, row.platform_display_name) if n and n not in still]
    path = youtube_chats.picture_path(row.platform_avatar_url)
    picture = row.platform_avatar_url if path != youtube_chats.picture_path(channel["avatar_url"]) else None
    if not names and not picture:
        return
    old = SimpleNamespace(
        id=row.id, user_id=row.user_id, platform=PLATFORM, platform_user_id=None, platform_avatar_url=picture,
        platform_username=names[0] if names else None, platform_display_name=names[-1] if names else None)
    youtube_chats.forget(db, old, (), still=still)
    clear_call_log(db, row.user_id, {*names, path if picture else None})


def forget_call_log(db: Session, connection: SocialConnection, before: datetime | None = None) -> int:
    """What the user's AI apps sent and were answered about this channel (``clear_call_log``), or only
    in calls made ``before``."""
    from app.services.connectors.youtube_chats import picture_path

    return clear_call_log(
        db, connection.user_id, {connection.platform_user_id, connection.platform_username,
                                 connection.platform_display_name, picture_path(connection.platform_avatar_url),
                                 *_all_video_ids(db, connection.id)},
        since=connection.created_at, before=before)


def clear_call_log(db: Session, user_id, names, *, since: datetime | None = None,
                   before: datetime | None = None) -> int:
    """A call in the user's 30-day log (``mcp/call_log``) holding one of ``names`` (a channel's, its
    picture's path, a video's id) keeps its tool, time and outcome, and loses its content (no commit)."""
    from app.models.mcp_oauth import McpCallLog

    # As JSON text writes it too: a title may hold a quote or a backslash.
    marks = {mark for name in names if name for mark in (name, json.dumps(name, ensure_ascii=False)[1:-1])}
    if not marks:
        return 0
    times = [*([McpCallLog.created_at >= since] if since else []), *([McpCallLog.created_at < before] if before else [])]
    return db.query(McpCallLog).filter(
        McpCallLog.user_id == user_id, *times,
        or_(*(func.strpos(column, mark) > 0 for mark in sorted(marks)
              for column in (McpCallLog.response_text, cast(McpCallLog.args, String)))),
    ).update({McpCallLog.response_text: null(), McpCallLog.args: null()}, synchronize_session=False)


#: Marks a disconnected YouTube channel's entry kept on a draft (``keep_authored``).
KEPT_FROM = post_variants.KEPT_FROM_KEY
_OPEN_POSTS = ("draft", "scheduled")


def _authored_keys() -> frozenset[str]:
    from app.services.networks.youtube import PROVIDER
    from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY

    return frozenset({*PROVIDER.setting_keys(), CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY})


def keep_authored(db: Session, user_id, connection_id) -> None:
    """On a Disconnect (no commit): the draft and scheduled posts keep what the user
    wrote for the channel — its title, tags, description and choices — under the gone
    key, marked ``KEPT_FROM``; its other keys (``target``) go. It names no channel or
    video (privacy §14k), the composer shows only live accounts' entries, a save
    keeps it (``prune_dead_variant_keys``) and it is no account the draft is for
    (``draft_target_ids``); a reconnect brings it back (``adopt_authored``)."""
    from app.models.post import Post

    key, authored = str(connection_id), _authored_keys()
    posts = db.query(Post).filter(
        Post.user_id == user_id, Post.status.in_(_OPEN_POSTS),
        Post.per_connection_settings.has_key(key),  # noqa: W601 — JSONB ``?``
    ).all()
    for post in posts:
        settings = dict(post.per_connection_settings or {})
        entry = settings.pop(key, None) or {}
        kept = {name: value for name, value in entry.items() if name in authored}
        if kept:
            settings[key] = {**kept, KEPT_FROM: PLATFORM}
        post.per_connection_settings = settings


def adopt_authored(db: Session, user_id, connection_id) -> int:
    """On a YouTube connect (no commit): a post's one kept entry of a gone YouTube
    channel (``keep_authored``) becomes the connected channel's, unless that channel
    already has its own. A post with two kept entries is ambiguous and left as it is."""
    from app.models.post import Post

    live = {str(cid) for (cid,) in db.query(SocialConnection.id).filter(SocialConnection.user_id == user_id)}
    new_key, moved = str(connection_id), 0
    posts = db.query(Post).filter(
        Post.user_id == user_id, Post.status.in_(_OPEN_POSTS),
        text("posts.per_connection_settings::text LIKE :marker").bindparams(marker=f'%"{KEPT_FROM}"%'),
    ).all()
    for post in posts:
        settings = dict(post.per_connection_settings or {})
        kept = [key for key, entry in settings.items() if key not in live and isinstance(entry, dict)
                and entry.get(KEPT_FROM) == PLATFORM]
        if len(kept) != 1 or new_key in settings:
            continue
        entry = settings.pop(kept[0])
        settings[new_key] = {name: value for name, value in entry.items() if name != KEPT_FROM}
        post.per_connection_settings = settings
        moved += 1
    return moved


def forget_revoked(db: Session, rows: list[SocialConnection]) -> None:
    """A dead grant's rows keep only what a reconnect before the next pass needs (no commit:
    ``GoogleConnect._revoke_grant`` commits with its status)."""
    stamp = _now().isoformat()
    for row in rows:
        forget_copies(db, row)  # reads the video ids the next lines clear
        row.access_token = None
        row.refresh_token = None
        row.followers_count = None
        row.platform_avatar_url = None
        # A failed upload keeps its video id (``scrub_deliveries``): the date it was last checked stays with it.
        row.platform_auth_meta = json.dumps({"revoked_at": stamp, VIDEOS_READ_AT: videos_read_at(row).isoformat()})
        scrub_deliveries(db, row.id, settled_only=True)
    logger.info("YouTube: forgot the data of %d channel(s) whose grant Google ended", len(rows))


def _revoked_at(row: SocialConnection) -> datetime | None:
    try:
        return datetime.fromisoformat(json.loads(row.platform_auth_meta or "{}")["revoked_at"])
    except (KeyError, TypeError, ValueError):
        return None


async def _grant(db: Session, row: SocialConnection) -> str | None:
    """A fresh token for ``row`` (Google refreshes it free): None, it may be used now.
    ``FORGOTTEN``: Google ended the grant; ``CHANNEL_REFUSED``: the row holds no grant to
    refresh; ``NO_ANSWER``: Google's token endpoint did not answer (the next sweep asks again)."""
    from app.services.token_refresh_youtube import ensure_youtube_token_fresh

    try:
        if await ensure_youtube_token_fresh(row, db):
            return None
    except HTTPException:
        db.rollback()
        return NO_ANSWER
    return FORGOTTEN if row.token_status == "revoked" else CHANNEL_REFUSED


def _locked(db: Session, row_id) -> SocialConnection | None:
    """The channel's row re-read ``FOR UPDATE`` (None: it was deleted)."""
    return db.execute(select(SocialConnection).where(SocialConnection.id == row_id)
                      .execution_options(populate_existing=True).with_for_update()).scalar_one_or_none()


def _forgotten(row: SocialConnection | None) -> bool:
    """Deleted, or its grant ended (``forget_revoked`` ran): nothing is written to it."""
    return row is None or row.token_status == "revoked" or not row.access_token or _revoked_at(row) is not None


def _refusal(status: int | None, reason: str | None) -> str:
    """Whose a failed YouTube answer is: this channel's, ours, or neither for sure."""
    if reason in _CHANNEL_REASONS:
        return CHANNEL_REFUSED
    return OUR_FAILURE if reason in _OUR_REASONS or status == 429 else NO_ANSWER


class _NotRead(Exception):
    """A re-read YouTube did not answer in full; ``outcome`` says whose that is."""

    def __init__(self, outcome: str, why: str):
        super().__init__(why)
        self.outcome = outcome


async def _read_channel(client: httpx.AsyncClient, token: str) -> dict:
    try:
        return await youtube.fetch_channel(client, token)
    except CodedHTTPException as exc:
        if exc.code == youtube.SIGNUP_REQUIRED:
            raise _NotRead(CHANNEL_REFUSED, "no channel") from None
        fields = exc.fields or {}
        raise _NotRead(_refusal(fields.get("http_status"), fields.get("provider_reason")),
                       str(fields.get("provider_reason") or fields.get("http_status"))) from None
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:  # no answer, or no channel in it
        raise _NotRead(NO_ANSWER, type(exc).__name__) from None


async def _gone_videos(client: httpx.AsyncClient, token: str, ids: list[str]) -> set[str]:
    """The ids ``videos.list`` no longer returns. Only a 200 whose body lists videos is
    an answer: anything else raises, and nothing is judged by it."""
    gone: set[str] = set()
    for start in range(0, len(ids), _IDS_PER_CALL):
        asked = ids[start:start + _IDS_PER_CALL]
        try:
            response = await client.get(youtube.VIDEOS_URL, headers={"Authorization": f"Bearer {token}"}, params={
                "part": "id", "id": ",".join(asked), "fields": "nextPageToken,items(id)"})
            body = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError) as exc:
            raise _NotRead(NO_ANSWER, type(exc).__name__) from None
        if response.status_code != 200:
            reason = youtube._reason(response)
            raise _NotRead(_refusal(response.status_code, reason), str(reason or response.status_code))
        items = body.get("items") if isinstance(body, dict) else None
        if (not isinstance(items, list) or body.get("nextPageToken")
                or not all(isinstance(i, dict) and isinstance(i.get("id"), str) for i in items)):
            raise _NotRead(NO_ANSWER, "not a video list")
        gone |= set(asked) - {item["id"] for item in items}
    return gone


async def refresh_channel(db: Session, row: SocialConnection) -> str:
    """Re-read the channel's title, handle, picture and subscriber count and ask YouTube
    for each stored video id, then write both: ``REFRESHED``. Anything else leaves the
    channel as it was, unread: ``FORGOTTEN`` (the grant is dead — ``forget_revoked`` ran —
    or the channel was forgotten or removed while Google answered), else whose the
    failure is (``CHANNEL_REFUSED``, ``OUR_FAILURE``, ``NO_ANSWER``)."""
    if (failed := await _grant(db, row)) is not None:
        return failed
    row_id, token = row.id, row.access_token
    asked = stored_video_ids(db, row_id, _now())
    db.commit()  # no transaction open across Google's calls
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            channel = await _read_channel(client, token)
            gone = await _gone_videos(client, token, asked)
    except _NotRead as exc:
        logger.info("YouTube: channel of %s not re-read (%s: %s)", row_id, exc.outcome, exc)
        return exc.outcome
    row = _locked(db, row_id)
    if _forgotten(row):
        db.commit()
        logger.info("YouTube: channel of %s forgotten while re-read; nothing written", row_id)
        return FORGOTTEN
    if channel["id"] != row.platform_user_id:
        db.commit()
        logger.error("YouTube: the grant of %s now names another channel; left as it was", row_id)
        return CHANNEL_REFUSED
    forget_old_names(db, row, channel)
    row.platform_username = channel["handle"] or channel["title"]
    row.platform_display_name = channel["title"]
    row.platform_avatar_url = channel["avatar_url"]
    row.followers_count = channel["subscribers"]
    row.profile_refreshed_at = _now()
    meta = json.loads(row.platform_auth_meta or "{}")
    if meta.pop(VIDEOS_READ_AT, None):
        row.platform_auth_meta = json.dumps(meta)
    cleared = forget_videos(db, row_id, gone)
    db.commit()
    if cleared:
        logger.info("YouTube: cleared %d deliveries of %s whose video YouTube no longer has", cleared, row_id)
    return REFRESHED


def _due_removal(row: SocialConnection, now: datetime) -> bool:
    """A channel an earlier pass, or a use of its token, found revoked, and nobody reconnected."""
    return row.token_status == "revoked" and _revoked_at(row) is not None


def _unread(row: SocialConnection, now: datetime, days: int) -> bool:
    """The channel's data is ``days`` old or more."""
    return (row.profile_refreshed_at or row.created_at) <= now - timedelta(days=days) + _SWEEP_JITTER


def _due_stale_removal(row: SocialConnection, now: datetime) -> bool:
    """A broken channel nobody reconnected, its data as old as we may keep it."""
    return row.token_status in GOOGLE_DEAD and row.token_status != "revoked" and _unread(row, now, STALE_DAYS)


def videos_read_at(row: SocialConnection) -> datetime:
    """When YouTube last said which of the channel's stored videos it has."""
    try:
        return datetime.fromisoformat(json.loads(row.platform_auth_meta or "{}")[VIDEOS_READ_AT])
    except (KeyError, TypeError, ValueError):
        return row.profile_refreshed_at or row.created_at


def _videos_unread(row: SocialConnection, now: datetime, days: int) -> bool:
    return videos_read_at(row) <= now - timedelta(days=days) + _SWEEP_JITTER


def _forget_unchecked_videos(db: Session, row: SocialConnection, now: datetime) -> None:
    """Videos never re-checked for ``HARD_DAYS``: their ids and links go, the channel stays (no commit).
    One uploaded since is younger than that."""
    if _videos_unread(row, now, HARD_DAYS):
        forget_videos(db, row.id, set(stored_video_ids(db, row.id, now - timedelta(days=HARD_DAYS - 1))))


def _due_hard_removal(row: SocialConnection, now: datetime) -> bool:
    """A channel unread as long as any may be kept, whatever the cause."""
    return row.token_status != "revoked" and _unread(row, now, HARD_DAYS)


def _others_read(db: Session, row: SocialConnection, now: datetime) -> bool:
    """Another channel was read within the last week's re-reads: Postory's side works."""
    return db.query(SocialConnection.id).filter(
        SocialConnection.platform == PLATFORM, SocialConnection.id != row.id,
        SocialConnection.profile_refreshed_at >= now - timedelta(days=REFRESH_DAYS + 1),
    ).first() is not None


async def remove(db: Session, row: SocialConnection, now: datetime | None = None, *,
                 due=_due_removal, revoke: bool = False) -> bool:
    """A channel past its time (``due``): removed as a Disconnect removes it (its scheduled
    posts go back to drafts). ``revoke``: its grant is not known dead, so it is revoked
    at Google. The row is locked and read again first, and stays locked through the
    delete: a reconnect that committed since the sweep read it keeps the channel (False)."""
    from app.services.connectors.lifecycle import disconnect_connection

    row_id, user_id = row.id, row.user_id
    locked = _locked(db, row_id)
    if locked is None or not due(locked, now or _now()):
        db.commit()
        logger.info("YouTube: channel of %s reconnected or gone since the sweep read it; not removed", row_id)
        return False
    await disconnect_connection(db, user_id, row_id, None, revoke=revoke)
    logger.info("YouTube: removed the channel of %s (%s)", row_id, "not re-read" if revoke else "revoked")
    return True


async def _revoked_pass(db: Session, row: SocialConnection) -> str:
    """A revoked channel: forgotten now if nothing forgot it yet, else its owner is told and it goes."""
    if _revoked_at(row) is None:  # revoked before this module
        forget_revoked(db, [row])
        db.commit()
        return "forgotten"
    row_id = row.id
    try:
        from app.models.user import User
        from app.tasks.connection_auth_alerts import notify_connection_auth_episode

        # Once per episode (the 5-minute scan usually told them). Off the loop: the letter runs its own.
        await asyncio.to_thread(notify_connection_auth_episode, db, db.get(User, row.user_id), row)
    except Exception:  # noqa: BLE001 — a notice that failed never keeps the data
        db.rollback()
        logger.error("YouTube: the owner of %s was not told of its removal", row_id, exc_info=True)
        row = db.get(SocialConnection, row_id)
    return "removed" if row is not None and await remove(db, row) else "kept"


async def probe_one(db: Session, row: SocialConnection) -> str:
    """One channel's pass between the daily ones: is its grant alive (free), and nothing else."""
    if row.token_status == "revoked":
        return await _revoked_pass(db, row)
    if row.token_status in GOOGLE_DEAD:
        ended = await youtube.GOOGLE.probe_grant(row, db) is False
    else:
        ended = await _grant(db, row) == FORGOTTEN
    return "forgotten" if ended else "kept"


async def _asked(db: Session, row: SocialConnection, now: datetime) -> str:
    """What Google says of a channel today (``refresh_channel``'s outcomes)."""
    if row.token_status in GOOGLE_DEAD:
        # ``expired``/``refresh_failed``: no refresh reaches it, but its stored grant
        # can still be removed by the user; only Google's invalid_grant forgets it.
        # Alive (or no grant left to ask about): only a reconnect brings it back.
        held_grant = bool(row.refresh_token)
        alive = await youtube.GOOGLE.probe_grant(row, db)
        if alive is False:
            return FORGOTTEN
        return CHANNEL_REFUSED if alive or not held_grant else NO_ANSWER
    if row.profile_refreshed_at is None or _unread(row, now, REFRESH_DAYS) or _videos_unread(row, now, REFRESH_DAYS):
        return await refresh_channel(db, row)
    return await _grant(db, row)


async def sweep_one(db: Session, row: SocialConnection, now: datetime) -> str:
    """One channel's daily pass; returns what it did. No step that raises keeps the limits below from being checked."""
    row_id = row.id
    if row.token_status == "revoked":
        return await _revoked_pass(db, row)
    old = now - timedelta(days=STALE_DAYS)
    _apart(db, "the clearing of old upload state", lambda: drop_old_state(db, row_id, now))
    _apart(db, "the clearing of old chat copies", lambda: forget_chats(db, row, before=old))
    _apart(db, "the clearing of old AI app calls", lambda: forget_call_log(db, row, before=old))
    db.commit()
    broken = row.token_status in GOOGLE_DEAD
    try:
        outcome = await _asked(db, row, now)
    except Exception:  # noqa: BLE001 — a fault of ours, never evidence about the channel
        db.rollback()
        logger.error("YouTube: the read of the channel of %s failed", row_id, exc_info=True)
        outcome = OUR_FAILURE
    if outcome == REFRESHED:
        return "refreshed"
    # Read again, locked: Google's calls above took time, and a reconnect, a refresh or
    # a forget may have committed meanwhile.
    row = _locked(db, row_id)
    if row is None:
        db.commit()
        return "gone"
    if row.token_status == "revoked":
        db.commit()
        return "forgotten"
    if not _unread(row, now, HARD_DAYS):  # else the channel goes below, and its removal reads the ids first
        _apart(db, "the clearing of unchecked videos", lambda: _forget_unchecked_videos(db, row, now))
    proven = outcome == CHANNEL_REFUSED or (outcome == NO_ANSWER and _others_read(db, row, now))
    if _unread(row, now, HARD_DAYS):
        db.commit()
        if not await remove(db, row, now, due=_due_hard_removal, revoke=True):
            return "kept"
        return "removed" if proven else "timed_out"
    if not _unread(row, now, EXPIRE_DAYS):
        db.commit()
        # One failed day is a blip, the second in a row is reported. Another channel read last
        # week says nothing here: an outage that began since leaves it standing.
        return "held" if outcome != CHANNEL_REFUSED and _unread(row, now, REFRESH_DAYS + 1) else "kept"
    if proven and row.token_status not in GOOGLE_DEAD:
        row.token_status = "expired"  # the reconnect alert tells its owner, a week before it goes
        db.commit()
        logger.warning("YouTube: channel of %s not re-read for %d days; its owner is asked to reconnect it",
                       row_id, EXPIRE_DAYS)
        return "expired"
    if not _unread(row, now, STALE_DAYS) or row.token_status in GOOGLE_DEAD and not broken:
        db.commit()
        return "kept" if proven else "held"
    if proven:
        db.commit()
        return "removed" if await remove(db, row, now, due=_due_stale_removal, revoke=True) else "kept"
    same = {"handle": row.platform_username, "title": row.platform_display_name, "avatar_url": None}
    _apart(db, "the clearing of an old picture", lambda: forget_old_names(db, row, same))
    row.followers_count = None
    row.platform_avatar_url = None
    db.commit()
    return "held"


def _blank(db: Session, row_id) -> bool:
    """The last resort for a channel whose pass raised: one due to go (revoked, or unread for ``HARD_DAYS``)
    loses its tokens, names, picture, counts, ids and links now, and its row waits, revoked, for the next
    pass to remove it (``_revoked_pass``). True: there was one."""
    from app.services.connector_revoke import enqueue_revoke, snapshot_connection

    row = _locked(db, row_id)
    if row is None or not (row.token_status == "revoked" or _unread(row, _now(), HARD_DAYS)):
        db.commit()
        return False
    grant = snapshot_connection(row) if row.token_status != "revoked" else None
    stamp = _revoked_at(row) or _now()
    forget_copies(db, row)
    row.access_token = row.refresh_token = row.token_expires_at = None
    row.platform_username = row.platform_display_name = row.platform_user_id = None
    row.platform_avatar_url = row.followers_count = None
    row.token_status, row.platform_auth_meta = "revoked", json.dumps({"revoked_at": stamp.isoformat()})
    _apart(db, "the clearing of the deliveries", lambda: scrub_deliveries(db, row_id, settled_only=False))
    db.commit()
    if grant is not None:
        enqueue_revoke(grant)
    return True


def _alarm_overdue(db: Session, now: datetime) -> None:
    """An error when a channel, or a video id, is held a day past ``HARD_DAYS``: a removal should have run."""
    last = now - timedelta(days=HARD_DAYS + 1)
    over = [row.id for row in db.query(SocialConnection).filter(SocialConnection.platform == PLATFORM)
            if (row.profile_refreshed_at or row.created_at) < last
            or videos_read_at(row) < last and stored_video_ids(db, row.id, last)]
    if over:
        logger.error("YouTube data: %d channel(s) held past %d days unchecked: %s", len(over), HARD_DAYS + 1,
                     ", ".join(str(one) for one in over[:5]))


async def _each(one) -> dict[str, int]:
    """``one(db, row)`` over every YouTube channel, none stopping the others; how many came to what."""
    from app.database import SessionLocal

    counts: dict[str, int] = {}
    with SessionLocal() as db:
        ids = [cid for (cid,) in db.query(SocialConnection.id).filter(SocialConnection.platform == PLATFORM)
               .order_by(SocialConnection.profile_refreshed_at.asc().nulls_first())]
        db.commit()
        for cid in ids:
            try:
                row = db.get(SocialConnection, cid)
                if row is None:
                    continue
                outcome = await one(db, row)
            except Exception:
                db.rollback()
                logger.error("YouTube data pass failed for %s", cid, exc_info=True)
                outcome = "failed"
                try:
                    if _blank(db, cid):
                        logger.error("YouTube: the data of %s was cleared; its row waits for the next pass", cid)
                except Exception:
                    db.rollback()
                    logger.error("YouTube: the data of %s could not be cleared", cid, exc_info=True)
            counts[outcome] = counts.get(outcome, 0) + 1
        try:
            _alarm_overdue(db, _now())
            db.commit()
        except Exception:
            db.rollback()
            logger.error("YouTube: the check for overdue data failed", exc_info=True)
            counts["failed"] = counts.get("failed", 0) + 1
    return counts


async def probe() -> dict[str, int]:
    """The passes between the daily ones (``tasks/youtube_data``): each channel's grant alone."""
    counts = await _each(probe_one)
    logger.info("YouTube grant probe: %s", counts)
    return counts


async def sweep() -> dict[str, int]:
    """The daily pass over every YouTube channel (``tasks/youtube_data``)."""
    from app.database import SessionLocal
    from app.services import post_review

    now = _now()
    counts = await _each(lambda db, row: sweep_one(db, row, now))
    try:
        with SessionLocal() as db:
            if cleared := post_review.forget_names(db):
                logger.info("YouTube: %d review copies no longer name a channel", cleared)
    except Exception:
        logger.error("YouTube: the names in old review copies could not be cleared", exc_info=True)
        counts["failed"] = counts.get("failed", 0) + 1
    if counts.get("held"):
        logger.error("YouTube data sweep: %d channel(s) not re-read for over %d days with no answer about them; "
                     "Postory's own YouTube access may be broken, and at %d days each is removed",
                     counts["held"], REFRESH_DAYS, HARD_DAYS)
    if counts.get("timed_out"):
        logger.error("YouTube data sweep: %d channel(s) removed unread for %d days with no answer about them",
                     counts["timed_out"], HARD_DAYS)
    logger.info("YouTube data sweep: %s", counts)
    return counts
