"""Publishing to Instagram: a photo or video post, a carousel, a reel, a story;
later parts as comments under it.

Instagram publishes in two steps: a media container (``POST /{ig-user-id}/media``,
Meta fetches the file and processes it: ``status_code`` IN_PROGRESS → FINISHED,
or ERROR / EXPIRED after 24 hours), then ``POST /{ig-user-id}/media_publish``.
A carousel is 2-20 item containers (``is_carousel_item``), then a CAROUSEL
container naming them. Both hosts take the same calls
(``instagram_graph.graph_base``). Reference: Meta's Content Publishing docs,
https://developers.facebook.com/docs/instagram-platform/content-publishing/.

**No duplicate on a retry.** The containers of a delivery are remembered in
Redis for their 24-hour life, keyed by the delivery row in flight (a scheduled
row or a direct publish task, ``status`` publishing — one per post and account,
``publish/claims``) and written before ``media_publish``; the media id is
written the moment Instagram returns it. A retry after an unknown result reads
it first: a media id → that post, nothing sent; a container PUBLISHED → the
one media of our kind and caption that is not in the baseline (the account's
newest media, remembered just before ``media_publish``) is the post (none
listed, or the read failed: a retryable 502 that looks again; two or more: a
definite failure — never another post, never the container's id); FINISHED or
still IN_PROGRESS with the same content → publish that one; ERROR, EXPIRED or
changed content → new containers. A comment part journals its send the same
way (``_comment``), never taking an earlier part's comment for its own. A
deliberate second publish is a new row, so a new key. A send with no row (the
synchronous legacy path) has no automatic retry and remembers nothing.

``publish_to_instagram`` reads ``_publish_to_instagram`` from THIS module's
namespace at call time, so a test fakes it here.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import publish_failure_codes as failure_codes
from app.services.connectors.instagram_graph import (
    TRANSIENT_SUBCODES,
    graph_base,
    graph_error,
    media_refusal,
    raise_graph_error,
    status_subcode,
)
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)

#: Container memory: Redis key prefix and life (a container expires in 24 hours).
MEMORY_PREFIX = "ig:container:"
MEMORY_TTL_SECONDS = 24 * 3600
#: A comment part's send journal (same life): ``sent_at``, then its result.
COMMENT_PREFIX = "ig:comment:"
#: How far before ``sent_at`` a found comment may be dated (clock skew).
LOOKBACK_SECONDS = 120
#: How many pages a lookup of a lost send reads before it calls the window unread.
LOOKUP_PAGES = 10
#: How many of the account's newest media the pre-publish baseline keeps.
BASELINE_LIMIT = 10
#: How long one send waits for Meta to process its containers. Under the
#: publisher's 120 s soft limit; past it the send raises a retryable 503 and
#: the retry resumes the remembered containers.
WAIT_SECONDS = 75
POLL_SECONDS = 3


# --------------------------------------------------------------------------- #
# The memory
# --------------------------------------------------------------------------- #


def _first_try(db: Session, connection_id, post_id, key: str) -> str:
    """The key the sends of this post to this account are remembered under.

    A delivery that failed with nothing recorded may still have gone out, and a
    person or an agent publishes the post again as a NEW row: that row takes the
    key of the first one that failed, so what it sent is looked up, not sent
    twice. Not when another delivery of the day ended otherwise: after a success
    the new one is a deliberate second post, a partial thread resumes its own
    row, and ``outcome_unconfirmed`` goes again only once a person checked."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    since = datetime.now(timezone.utc) - timedelta(seconds=MEMORY_TTL_SECONDS)
    failed = []
    for prefix, model, sent in (("sp", ScheduledPost, "published"), ("pt", PublishTask, "success")):
        for row in db.query(
            model.id, model.status, model.failure_code, model.published_part_count, model.updated_at,
        ).filter(
            model.social_connection_id == connection_id, model.post_id == post_id,
            model.status.in_((sent, "failed")), model.updated_at >= since,
        ):
            if row.status == sent or row.published_part_count or row.failure_code == failure_codes.OUTCOME_UNCONFIRMED:
                return key
            failed.append((row.updated_at, f"{prefix}:{row.id}"))
    return min(failed)[1] if failed else key


def _in_flight(db: Session, connection_id, *, post_id=None, root_id=None, own: bool = False) -> tuple[str, int, frozenset[str]] | None:
    """The delivery row in flight for this account, its next part's index
    (``published_part_count``: a part is recorded only after it went out) and
    the platform ids of the parts it recorded (``platform_post_ids``).
    Part 1 finds its row by post; a later part by the root it comments under
    (part 1's id, ``platform_post_id``). ``own``: the row's own key, never the
    failed one's it repeats (:func:`_first_try`)."""
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    try:
        conn_uuid = connection_id if isinstance(connection_id, UUID) else UUID(str(connection_id))
        post_uuid = None if post_id is None else post_id if isinstance(post_id, UUID) else UUID(str(post_id))
    except ValueError:
        return None
    if post_uuid is None and not root_id:
        return None
    for prefix, model, live in (("sp", ScheduledPost, ("publishing",)),
                                ("pt", PublishTask, ("pending", "publishing"))):
        query = db.query(model.id, model.published_part_count, model.platform_post_ids).filter(
            model.social_connection_id == conn_uuid, model.status.in_(live),
        )
        if post_uuid is not None:
            query = query.filter(model.post_id == post_uuid)
        else:
            query = query.filter(model.platform_post_id == str(root_id))
        row = query.first()
        if row is not None:
            key, part = f"{prefix}:{row[0]}", int(row[1] or 0)
            if post_uuid is not None and part == 0 and not own:
                key = _first_try(db, conn_uuid, post_uuid, key)
            return key, part, frozenset(str(i) for i in (row[2] or []) if i)
    return None


def delivery_key(db: Session, post_id, connection_id, digest: str | None = None) -> str | None:
    """The delivery row in flight for (post, account): ``sp:<id>`` / ``pt:<id>`` —
    or the failed one it repeats (:func:`_first_try`), when that one sent the
    same content (``digest``)."""
    if post_id is None:
        return None
    found = _in_flight(db, connection_id, post_id=post_id)
    if found and digest is not None and recall(found[0]).get("digest", digest) != digest:
        found = _in_flight(db, connection_id, post_id=post_id, own=True)
    return found[0] if found else None


def part_in_flight(db: Session, connection_id, *, post_id=None, root_id=None) -> tuple[str | None, frozenset[str]]:
    """The part in flight, ``sp:<id>#<n>`` (a deliberate second publish is a
    new row — one after a failed delivery keeps that one's, :func:`_first_try`
    — a later part a new index), and the ids its delivery's earlier
    parts went out as — a lookup never takes one of them for this part."""
    found = _in_flight(db, connection_id, post_id=post_id, root_id=root_id)
    return (f"{found[0]}#{found[1]}", found[2]) if found else (None, frozenset())


def recall(key: str | None, prefix: str = MEMORY_PREFIX) -> dict:
    if key is None:
        return {}
    from app.services.task_redis import get_redis

    try:
        raw = get_redis().get(prefix + key)
        return json.loads(raw) if raw else {}
    except Exception:
        logger.error("Instagram send memory unreadable for %s", key, exc_info=True)
        return {}


def remember(key: str | None, value: dict, prefix: str = MEMORY_PREFIX) -> None:
    if key is None:
        return
    from app.services.task_redis import get_redis

    try:
        get_redis().set(prefix + key, json.dumps(value), ex=MEMORY_TTL_SECONDS)
    except Exception:
        logger.error("Instagram send memory not written for %s", key, exc_info=True)


def content_digest(**fields) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()[:32]


def _squash(text: str | None) -> str:
    return " ".join((text or "").split())


# --------------------------------------------------------------------------- #
# The send
# --------------------------------------------------------------------------- #


def send_kind(post_type: str | None, media: list) -> str:
    """story | reel | carousel | single (a photo, or a video sent as a reel).

    ``post_type`` is the account's choice (None: unchosen), resolved with the
    media the way preflight resolves it (``InstagramProvider.effective_post_type``):
    unchosen, 2+ items are a carousel."""
    from app.services.networks.instagram import PROVIDER as INSTAGRAM

    post_type = INSTAGRAM.effective_post_type(post_type, len(media))
    if post_type == "story":
        if len(media) != 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An Instagram story takes exactly one photo or video.",
            )
        return "story"
    if post_type == "reel":
        if len(media) != 1 or media[0].media_type != "video":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An Instagram reel is exactly one video.",
            )
        return "reel"
    if post_type == "post" and len(media) > 1:
        end = "."  # preflight's copy (``publish_media_meta``), one registry string
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An Instagram post or story takes one photo or video; choose Carousel for more{end}",
        )
    if len(media) > 20:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An Instagram carousel takes at most 20 photos or videos.",
        )
    return "carousel" if len(media) > 1 else "single"


class _Send:
    def __init__(self, client: httpx.AsyncClient, db: Session, connection: SocialConnection, *, key, digest, kind,
                 caption: str = "", video: bool = False):
        self.client, self.db, self.connection = client, db, connection
        self.base = graph_base(connection)
        self.ig_id = connection.platform_user_id
        self.token = connection.access_token
        self.key, self.digest, self.kind = key, digest, kind
        self.caption = caption
        self.video = video
        #: The account's newest media on the kind's edge just before
        #: ``media_publish`` (``{"ids", "at", "newest"}``; None: unread).
        self.mark: dict | None = None
        self.deadline = time.monotonic() + WAIT_SECONDS

    def fail(self, resp: httpx.Response, what: str):
        raise_graph_error(resp, what, db=self.db, connection=self.connection)

    async def create(self, fields: dict) -> str:
        resp = await self.client.post(f"{self.base}/{self.ig_id}/media", data={**fields, "access_token": self.token})
        if resp.status_code != 200 or not resp.json().get("id"):
            self.fail(resp, "Instagram did not accept the media")
        return str(resp.json()["id"])

    async def status(self, container_id: str) -> tuple[str | None, str | None]:
        """``(status_code, status)``; ``(None, None)`` when Meta did not answer."""
        resp = await self.client.get(
            f"{self.base}/{container_id}", params={"fields": "status_code,status", "access_token": self.token},
        )
        if resp.status_code != 200:
            code, _sub, _t = graph_error(resp)
            from app.services.connectors.meta_oauth import META_TERMINAL_OAUTH_CODES

            if code in META_TERMINAL_OAUTH_CODES or resp.status_code in (401, 403):
                self.fail(resp, "Instagram refused the status read")
            return None, None
        body = resp.json()
        return body.get("status_code"), body.get("status")

    async def wait(self, container_ids: list[str]) -> None:
        """Until every container is FINISHED; ERROR and EXPIRED end the send."""
        pending = list(container_ids)
        while True:
            for cid in list(pending):
                code, detail = await self.status(cid)
                if code in ("FINISHED", "PUBLISHED"):
                    pending.remove(cid)
                elif code == "ERROR":
                    remember(self.key, {})
                    raise _container_error(cid, detail)
                elif code == "EXPIRED":
                    remember(self.key, {})
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Instagram let the media expire before publishing; Postory will try again.",
                    )
            if not pending:
                return
            if time.monotonic() >= self.deadline:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Instagram is still processing the media; Postory will try again.",
                )
            await asyncio.sleep(POLL_SECONDS)

    async def publish(self, creation_id: str) -> str:
        resp = None
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(POLL_SECONDS)
            resp = await self.client.post(
                f"{self.base}/{self.ig_id}/media_publish",
                data={"creation_id": creation_id, "access_token": self.token},
            )
            if resp.status_code == 200 and resp.json().get("id"):
                return str(resp.json()["id"])
            if graph_error(resp)[1] not in TRANSIENT_SUBCODES:
                break
        # Instagram sometimes refuses media_publish and publishes anyway: ask it first.
        code, _detail = await self.status(creation_id)
        if code == "PUBLISHED":
            return await self.recover()
        self.fail(resp, "Instagram did not publish the post")

    def _edge(self) -> str:
        return f"{self.base}/{self.ig_id}/{'stories' if self.kind == 'story' else 'media'}"

    def _shape(self) -> tuple[str, str]:
        """The field and value our post carries on its edge: a story its type,
        a reel (a post's video too) REELS, a carousel CAROUSEL_ALBUM, a photo IMAGE."""
        if self.kind == "story":
            return "media_type", "VIDEO" if self.video else "IMAGE"
        if self.kind == "reel" or (self.kind == "single" and self.video):
            return "media_product_type", "REELS"
        return "media_type", "CAROUSEL_ALBUM" if self.kind == "carousel" else "IMAGE"

    async def baseline(self) -> dict | None:
        """The ids of the account's newest media on the kind's edge, read just
        before ``media_publish``: a lost answer's post is one not among them.
        None when the read failed (recovery then needs a single match)."""
        try:
            resp = await self.client.get(self._edge(), params={
                "fields": "id,timestamp", "limit": BASELINE_LIMIT, "access_token": self.token,
            })
            rows = (resp.json().get("data") or []) if resp.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            rows = None
        if rows is None:
            logger.warning("Instagram: delivery %s publishes without a baseline of the account's media", self.key)
            return None
        stamps = [at for at in (_stamp(r.get("timestamp")) for r in rows) if at is not None]
        return {"ids": [str(r["id"]) for r in rows if r.get("id")], "at": time.time(),
                "newest": max(stamps) if stamps else None}

    async def recover(self, since: float | None = None) -> str:
        """The post a PUBLISHED container made, when its id was lost: on the
        kind's edge, the one media not in the baseline (``self.mark``), made
        after it, of our kind and with the caption we sent (a story has none).
        The edge is read page by page (``window_rows``) back past that floor.
        None listed, a page unread, or the pages ending before the floor: a
        retryable 502 with the memory kept, so the retry looks again — never
        the container's id. Two or more: a
        definite failure, never a guess. With no baseline, the window is the
        10 minutes before ``since``."""
        story = self.kind == "story"
        mark = self.mark or {}
        known = set(mark.get("ids") or [])
        if mark:
            floor = max(float(mark.get("at") or 0) - LOOKBACK_SECONDS, float(mark.get("newest") or 0))
        else:
            floor = (since or time.time()) - 600
        try:
            rows = await window_rows(self.client, self._edge(), {
                "fields": "id,timestamp,media_type,media_product_type" + ("" if story else ",caption"),
                "limit": 25, "access_token": self.token,
            }, since=floor, field="timestamp", unread=_post_unlisted)
        except HTTPException:
            logger.warning("Instagram: delivery %s has a published container but its post is unread", self.key)
            raise
        field, value = self._shape()
        found: list[str] = []
        for item, at in rows:
            mid = str(item.get("id") or "")
            if (at is not None and mid and mid not in known and mid not in found
                    and item.get(field) == value
                    and (story or _squash(item.get("caption")) == _squash(self.caption))):
                found.append(mid)
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            logger.error("Instagram: delivery %s has a published container and %d posts that could be it: %s",
                         self.key, len(found), found)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Instagram published the post, but Postory cannot tell which of the account's new posts it is.",
            )
        logger.warning("Instagram: delivery %s has a published container but its post is not listed yet", self.key)
        raise _post_unlisted()

    async def permalink(self, media_id: str) -> str | None:
        try:
            resp = await self.client.get(
                f"{self.base}/{media_id}", params={"fields": "permalink", "access_token": self.token},
            )
            if resp.status_code == 200:
                return resp.json().get("permalink")
        except httpx.HTTPError:
            pass
        logger.info("Instagram permalink not read for media %s", media_id)
        return None


def _container_error(container_id: str, detail: str | None) -> HTTPException:
    """The terminal 422 for a container Instagram answered ERROR (reason by subcode)."""
    subcode = status_subcode(detail)
    logger.info("Instagram container %s ERROR: subcode=%s", container_id, subcode,
                extra={"container_id": str(container_id), "meta_subcode": subcode})
    refusal = media_refusal(subcode)
    if refusal is not None:
        return refusal
    suffix = f" (Instagram code: {subcode})" if subcode else ""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=f"Instagram could not process this media{suffix}",
    )


#: ``InstagramSettings.trial_reel`` → ``trial_params.graduation_strategy`` (IG User Media reference).
_GRADUATION = {"auto": "SS_PERFORMANCE", "manual": "MANUAL"}


def _post_fields(kind: str, item, text: str, collaborators: list[str], share_to_feed: bool,
                 trial_reel: str = "off", cover=None, cover_frame_ms: int = 0) -> dict:
    """One container's fields: a photo, a reel (a post's video too) or a story. A reel's
    cover: ``cover`` (its prepared picture) as ``cover_url``, else the
    frame ``cover_frame_ms`` as ``thumb_offset``; Meta takes the picture over the frame."""
    if kind == "story":
        return {"media_type": "STORIES", ("video_url" if item.is_video else "image_url"): item.url}
    fields: dict = {"caption": text}
    if item.is_video:
        fields.update(media_type="REELS", video_url=item.url, share_to_feed="true" if share_to_feed else "false")
        if trial_reel != "off":
            fields["trial_params"] = json.dumps({"graduation_strategy": _GRADUATION[trial_reel]})
        if cover is not None:
            fields["cover_url"] = cover.url
        elif cover_frame_ms:
            fields["thumb_offset"] = str(int(cover_frame_ms))
    else:
        fields["image_url"] = item.url
        if item.alt_text:
            fields["alt_text"] = item.alt_text
    if collaborators:
        fields["collaborators"] = json.dumps(collaborators)
    return fields


def _child_fields(item) -> dict:
    if item.is_video:
        return {"media_type": "VIDEO", "video_url": item.url, "is_carousel_item": "true"}
    fields = {"image_url": item.url, "is_carousel_item": "true"}
    if item.alt_text:
        fields["alt_text"] = item.alt_text
    return fields


async def publish_to_instagram(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None = None,
    topic_tag: str | None = None,
    reply_to_id: str | None = None,
    media_ids: list[UUID] | None = None,
    finish_prepare: Callable[[], None] | None = None,
    alt_texts: dict | None = None,
    post_type: str | None = None,
    collaborators: list[str] | None = None,
    share_to_feed: bool = True,
    trial_reel: str = "off",
    answers_comment: bool = False,
    cover_media_id: str | None = None,
    cover_frame_ms: int = 0,
) -> dict:
    """Publish one part to Instagram: ``{"post_id", "permalink"}``.

    Part 1 (``reply_to_id`` None) is the media post; a later part is a comment
    under the post (``reply_to_id`` = its media id). ``answers_comment``: the
    part answers a received comment (``reply_to_id`` = the comment's id) —
    ``POST /{comment-id}/replies``. ``topic_tag`` is accepted
    for the facade's common arguments and unused. ``cover_media_id`` (a library
    file's id) and ``cover_frame_ms``: a reel's cover (:func:`_post_fields`).
    """
    return await _publish_to_instagram(
        db=db, user_id=user_id, text=text, connection_id=connection_id, post_id=post_id,
        reply_to_id=reply_to_id, media_ids=media_ids, finish_prepare=finish_prepare,
        alt_texts=alt_texts, post_type=post_type, collaborators=list(collaborators or []),
        share_to_feed=share_to_feed, trial_reel=trial_reel, edge="replies" if answers_comment else "comments",
        cover_media_id=cover_media_id, cover_frame_ms=cover_frame_ms,
    )


async def _publish_to_instagram(
    db: Session, user_id: UUID, text: str, connection_id: UUID, post_id: UUID | None,
    reply_to_id: str | None, media_ids: list[UUID] | None, finish_prepare: Callable[[], None] | None,
    alt_texts: dict | None, post_type: str | None, collaborators: list[str], share_to_feed: bool,
    trial_reel: str = "off", edge: str = "comments", cover_media_id: str | None = None, cover_frame_ms: int = 0,
) -> dict:
    connection = db.query(SocialConnection).filter(
        SocialConnection.id == connection_id,
        SocialConnection.user_id == user_id,
        SocialConnection.platform == "instagram",
    ).first()
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Instagram connection found. Please connect Instagram first.",
        )
    if not connection.access_token:
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No access token available. Please reconnect Instagram.",
        ), failure_codes.AUTH)
    from app.services.token_refresh_instagram import ensure_instagram_token_fresh

    if not await ensure_instagram_token_fresh(connection, db, finish_prepare=finish_prepare):
        raise with_failure_code(HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account authorization expired. Please reconnect.",
        ), failure_codes.AUTH)

    if reply_to_id:
        return await _comment(db, connection, reply_to_id, text, finish_prepare, edge=edge, post_id=post_id)

    from app.services.publish.media_selection import load_publish_media

    media = load_publish_media(db, user_id, post_id=post_id, media_ids=media_ids, alt_texts=alt_texts)
    if not media:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Instagram needs a photo or a video: nothing was posted.",
        )
    kind = send_kind(post_type, media)
    if kind == "story":
        collaborators = []  # Meta takes none on a story
    video_reel = kind in ("reel", "single") and media[0].media_type == "video"
    cover = _cover(db, user_id, cover_media_id, post_id, connection_id) if video_reel else None
    frame = int(cover_frame_ms or 0) if video_reel and cover is None else 0
    dims = _known_sizes(db, [m.id for m in media if m.media_type != "video"])
    digest = content_digest(
        text=text, media=[str(m.id) for m in media], kind=kind, collaborators=collaborators,
        share_to_feed=share_to_feed, alt=[m.alt_text for m in media], trial_reel=trial_reel,
        **({"cover": str(cover.id)} if cover is not None else {}), **({"frame": frame} if frame else {}),
    )
    key = delivery_key(db, post_id, connection_id, digest)
    if finish_prepare is not None:
        finish_prepare()

    async with httpx.AsyncClient(timeout=60.0) as client:
        send = _Send(client, db, connection, key=key, digest=digest, kind=kind, caption=text,
                     video=media[0].media_type == "video")
        media_id = await _send(send, media, dims, text, collaborators, share_to_feed, trial_reel, cover, frame)
        return {"post_id": media_id, "permalink": await send.permalink(media_id)}


def _cover(db: Session, user_id: UUID, asset_id: str | None, post_id, connection_id):
    """A reel's cover picture (the ``thumbnail_media_id`` setting) as a media item to prepare,
    None when none is set. One that can no longer be the cover (``networks/cover_file``)
    refuses the delivery while nothing of it was sent, as the preflight said; once a
    container exists the delivery goes on without it, never stuck on a picture."""
    if not asset_id:
        return None
    from app.services.networks.cover_file import cover_asset, cover_problem
    from app.services.publish.media_selection import PublishMedia

    asset = cover_asset(db, user_id, asset_id)
    problem = cover_problem(asset, "instagram")
    if problem is not None:
        code, message = problem
        mem = recall(delivery_key(db, post_id, connection_id))
        if mem.get("container") or mem.get("media"):
            logger.warning("Instagram delivery for post %s: its cover can't go (%s); going on without it",
                           post_id, code)
            return None
        raise with_failure_code(HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message),
                                failure_codes.MEDIA_UNAVAILABLE if code == "cover_unavailable"
                                else failure_codes.CLIENT_ERROR)
    return PublishMedia(asset.id, asset.r2_key, asset.media_type, asset.mime_type, asset.file_size)


async def _send(send: _Send, media: list, dims: dict, text: str, collaborators: list[str], share_to_feed: bool,
                trial_reel: str = "off", cover=None, cover_frame_ms: int = 0) -> str:
    """The media id of the published post, from memory or a new publish."""
    mem = recall(send.key)
    if mem.get("media"):
        logger.info("Instagram: delivery %s already published media %s", send.key, mem["media"])
        return mem["media"]
    creation_id = None
    state: dict = {}
    children = mem.get("children") if mem.get("digest") == send.digest else None
    if mem.get("container"):
        code, _detail = await send.status(mem["container"])
        if code == "PUBLISHED":
            send.mark = mem.get("baseline")
            found = await send.recover(mem.get("created_at"))
            logger.warning("Instagram: delivery %s found its container published (media %s)", send.key, found)
            remember(send.key, {**mem, "media": found})
            return found
        if code in ("FINISHED", "IN_PROGRESS", None) and mem.get("digest") == send.digest:
            creation_id = mem["container"]
            state = dict(mem)
        else:
            children = None
    created_at = mem.get("created_at") or time.time()

    if creation_id is None:
        from app.services.connectors.instagram_media import drop_derived, prepare_media

        prepared = []
        try:
            if send.kind == "carousel":
                if not children:
                    prepared = await prepare_media(media, dims, feed=True, owner_id=send.connection.user_id)
                    children = [await send.create(_child_fields(item)) for item in prepared]
                    remember(send.key, {"digest": send.digest, "children": children, "created_at": created_at})
                await send.wait(children)
                fields = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": text}
                if collaborators:
                    fields["collaborators"] = json.dumps(collaborators)
                creation_id = await send.create(fields)
            else:
                prepared = await prepare_media(media, dims, feed=send.kind == "single", owner_id=send.connection.user_id)
                if cover is not None:  # a picture, never the feed's aspect rule
                    prepared += await prepare_media([cover], {}, feed=False, owner_id=send.connection.user_id)
                creation_id = await send.create(_post_fields(
                    send.kind, prepared[0], text, collaborators, share_to_feed, trial_reel,
                    cover=prepared[1] if cover is not None else None, cover_frame_ms=cover_frame_ms,
                ))
        finally:
            # Meta fetches a photo while it creates its container: the JPEG made for it is done.
            await drop_derived(prepared)
        state = {"digest": send.digest, "children": children, "container": creation_id, "created_at": created_at}
        remember(send.key, state)

    await send.wait([creation_id])
    if "baseline" not in state:
        # Taken once per container, before its first media_publish: a later
        # attempt's baseline could already hold the post an earlier one made.
        state["baseline"] = await send.baseline()
        remember(send.key, state)
    send.mark = state["baseline"]
    media_id = await send.publish(creation_id)
    remember(send.key, {**state, "media": media_id})
    return media_id


def _known_sizes(db: Session, image_ids: list) -> dict:
    """``{id: (width, height)}`` of the images whose size the upload recorded."""
    if not image_ids:
        return {}
    from app.models.post_media import PostMedia

    rows = db.query(PostMedia.id, PostMedia.width, PostMedia.height).filter(PostMedia.id.in_(image_ids)).all()
    return {row.id: (row.width, row.height) for row in rows if row.width and row.height}


async def _comment(db: Session, connection: SocialConnection, media_id: str, text: str,
                   finish_prepare: Callable[[], None] | None, *, edge: str = "comments", post_id=None) -> dict:
    """A later part: a comment under the published media (``/{media-id}/comments``);
    ``edge="replies"``: an answer under a received comment (``/{comment-id}/replies``).

    No duplicate on retry: the part in flight (``part_in_flight``) journals
    ``sent_at`` before the POST and the comment after it. A retry returns a
    stored comment; with ``sent_at`` it looks under the target for the
    account's comment with our text that is not an earlier part of this
    delivery — one found, that one; the read failed, did not reach back to
    ``sent_at`` or found two, a retryable 502; none, it is sent."""
    if not text or not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An Instagram comment cannot be empty.",
        )
    base, token = graph_base(connection), connection.access_token
    part, earlier = part_in_flight(db, connection.id, post_id=post_id, root_id=None if post_id else media_id)
    key = content_digest(part=part, edge=edge, target=str(media_id), text=text) if part else None
    if finish_prepare is not None:
        finish_prepare()
    mem = recall(key, COMMENT_PREFIX)
    if mem.get("result"):
        logger.info("Instagram: part %s already added comment %s", part, mem["result"]["post_id"])
        return mem["result"]
    async with httpx.AsyncClient(timeout=30.0) as client:
        if mem.get("sent_at"):
            found = await _find_comment(client, base, token, connection, media_id, edge, text,
                                        since=float(mem["sent_at"]) - LOOKBACK_SECONDS, exclude=earlier)
            if found is not None:
                logger.info("Instagram: the earlier comment landed as %s; not sending again", found["post_id"])
                remember(key, {"result": found}, COMMENT_PREFIX)
                return found
        remember(key, {"sent_at": time.time()}, COMMENT_PREFIX)
        resp = await client.post(f"{base}/{media_id}/{edge}", data={"message": text, "access_token": token})
        if resp.status_code != 200 or not resp.json().get("id"):
            if resp.status_code < 500:
                remember(key, {}, COMMENT_PREFIX)  # Instagram answered: nothing was made
            raise_graph_error(resp, "Instagram did not add the comment", db=db, connection=connection)
        result = {"post_id": str(resp.json()["id"]), "permalink": None}
        remember(key, {"result": result}, COMMENT_PREFIX)
        return result


def _stamp(value) -> float | None:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return None


async def window_rows(client, url: str, params: dict | None, *, since: float, field: str,
                      unread: Callable[[], HTTPException]) -> list[tuple[dict, float | None]]:
    """Every row of a Graph edge dated ``since`` or later (or undated), as
    ``(row, epoch s)``, following ``paging.next`` for up to ``LOOKUP_PAGES``
    pages. The window is read once a page has no next, or a newest-first page
    ends before ``since``; a failed read, or pages that never reach back to
    ``since``, raise ``unread()`` — unknown is not absent."""
    out: list[tuple[dict, float | None]] = []
    for _ in range(LOOKUP_PAGES):
        try:
            resp = await client.get(url, params=params)
            body = resp.json() if resp.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            body = None
        if not isinstance(body, dict):
            raise unread()
        stamps = []
        for row in body.get("data") or []:
            at = _stamp(row.get(field))
            if at is not None:
                stamps.append(at)
            if at is None or at >= since:
                out.append((row, at))
        url, params = (body.get("paging") or {}).get("next"), None
        if not url or (len(stamps) > 1 and stamps[0] > stamps[-1] and stamps[-1] < since):
            return out
    logger.warning("Graph lookup of an earlier send: %d pages did not reach back to it", LOOKUP_PAGES)
    raise unread()


def _post_unlisted() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Instagram published the post but has not listed it yet; Postory checks again before posting twice.",
    )


def _comment_unknown() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Instagram did not say whether the earlier comment landed. Postory checks again before posting twice.",
    )


async def _find_comment(client, base: str, token: str, connection: SocialConnection, target: str, edge: str,
                        text: str, *, since: float, exclude: frozenset[str] = frozenset()) -> dict | None:
    """The account's comment with our text under ``target`` since ``since``,
    not one of ``exclude`` (an earlier part's); None only when the whole window
    was read and it is not there. Two such comments: a retryable 502, never a guess."""
    rows = await window_rows(client, f"{base}/{target}/{edge}", {
        "fields": "id,text,timestamp,username,from", "limit": 50, "access_token": token,
    }, since=since, field="timestamp", unread=_comment_unknown)
    me = (str(connection.platform_user_id), (connection.platform_username or "").lower())
    found = set()
    for row, at in rows:
        author = row.get("from") or {}
        name = (row.get("username") or author.get("username") or "").lower()
        ours = str(author.get("id")) == me[0] or (bool(me[1]) and name == me[1])
        if (at is not None and ours and row.get("id") and str(row["id"]) not in exclude
                and _squash(row.get("text")) == _squash(text)):
            found.add(str(row["id"]))
    if len(found) > 1:
        logger.warning("Instagram: %d unrecorded comments match a lost send under %s; not choosing one", len(found), target)
        raise _comment_unknown()
    return {"post_id": found.pop(), "permalink": None} if found else None


__all__ = ["publish_to_instagram", "delivery_key", "part_in_flight", "send_kind", "MEMORY_PREFIX", "COMMENT_PREFIX"]
