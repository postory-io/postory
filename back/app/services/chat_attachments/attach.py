"""A chat photo onto a board post's media.

One path for the agent (``agents/graph/pipeline/post_photos``) and the manual
"Add to post" (``api/routes/chat_attachments``):

* **the target** is the card's post (``sessions/posts.card_post_id``): its saved
  draft once saved — refused when that draft was deleted, archived or published
  (``studio_actions.saved_draft``) — else its media shadow, created here when the
  post has none (``post_shadow_create.new_shadow_post``) and handed back for the
  caller to write as the post's ``db_post_id``;
* **the copy** is the ``_attach_copy`` path of ``posts/media_from_url``: the
  platform's media rule (``_check_x_rule``), ``claim_row`` (the web's own
  ``request_upload``: status, count, quota) — committed before the copy, so no
  transaction is held across R2 — then ``store_and_confirm`` with a server-side
  ``copy_object``. As on every web media change, a delivery in flight refuses
  (``refuse_if_mid_publish``) and an MCP-frozen delivery is released to send the
  post as it now stands (``release_for_owner_edit``). The copy joins the library
  like every post image (``register_media``) and lives with its post;
* **the limit** is the writing destination's network catalog image limit. What a connected account takes is judged at scheduling,
  as today. Over the limit, the first photos go on and the rest are named.

A copy's ``file_name`` is :func:`photo_file_name` — the chat photo's id, written by
this code — so a photo already on the post (or its library file there, :func:`is_photo`) is not copied twice, "use this one
instead" takes off the chat photos it replaces (:func:`replaced_media`), and an
image card reads which board posts hold its image now (:func:`file_photo_key`,
``sessions/image_offers``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services.chat_attachments.sanitize import FORMATS
from app.services.coded_http_error import SAVED_DRAFT_GONE, CodedHTTPException
from app.services.networks.registry import PROVIDERS

logger = logging.getLogger(__name__)

#: Photos one post takes, by the network it is written for.
PHOTO_LIMITS = {name: provider.media.max_images for name, provider in PROVIDERS.items()}
#: A post written for no network is held to X's rules, as a draft with no account is.
DEFAULT_PLATFORM = "x"
_EDITABLE = ("draft", "scheduled", "session_shadow", "archived")
FILE_PREFIX = "chat-photo-"
_EXTENSIONS = {**dict(FORMATS.values()), "video/mp4": "mp4", "video/quicktime": "mov"}

POST_FULL = "chat_photo_post_full"
NOT_ALLOWED = "chat_photo_not_allowed"
UNAVAILABLE = "chat_photo_unavailable"
NOT_TAKEN_OFF = "Some of the earlier media couldn't be taken off the post. Remove it from the post's media row."


class AttachRefused(CodedHTTPException):
    """A refusal the user reads: the route answers it, the agent says its line."""

    def __init__(self, status_code: int, message: str, code: str, **fields) -> None:
        super().__init__(status_code, message, code=code, fields=fields or None)
        self.message = message


@dataclass
class Outcome:
    """What one post got: its card post, the photo numbers added, the ones already on
    it, the ones left out by the limit, and the lines the reply owes (English)."""

    post_id: str
    created_shadow: bool = False
    added: list[int] = field(default_factory=list)
    already: list[int] = field(default_factory=list)
    left_out: list[int] = field(default_factory=list)
    video_numbers: set[int] = field(default_factory=set)
    removed_media: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # ``(number, why)`` of each photo or video the post refused (the network's rule, a quota): the reply's line
    # names the post (``post_photos.receipt_lines``), "add video 2 to all posts" telling which one kept out.
    refused: list[tuple[int, str]] = field(default_factory=list)
    # The post had gone out: the new draft copying it that took the photos, with
    # ``source_id``, ``why`` and ``network`` (``new_draft``; the reply's line).
    made: Optional[dict] = None

    @property
    def removed(self) -> int:
        return len(self.removed_media)


@dataclass
class _Swap:
    """A replace under way: the media that come off (``{id: type}``), and the new ones stored meanwhile
    (``(chat number, row)``), on no part (``unplaced``) until those are off (:func:`_swap_in`)."""

    going: dict[UUID, str]
    stored: list[tuple[int, PostMedia]] = field(default_factory=list)


def photo_platform(state: Optional[dict], post: dict, destination: Optional[str] = None) -> str:
    """The network the post is written for: this turn's destination, else the post's
    own, else the chat's account; else X."""
    name = destination or post.get("content_platform") or (state or {}).get("social_connection_platform")
    name = (name or "").casefold()
    return name if name in PHOTO_LIMITS else DEFAULT_PLATFORM


def photo_limit(platform: str, max_items: int | None = None) -> int:
    provider = PROVIDERS.get(platform) or PROVIDERS[DEFAULT_PLATFORM]
    return provider.media_for_limit(max_items).max_images


def board_media_limit(state, board, platform: str) -> int | None:
    """An account version takes that account's limit; a shared photo must fit all matching accounts."""
    from app.services.sessions.accounts import CONTEXTS_KEY

    state = state or {}
    primary = str(state.get("social_connection_id") or "")
    owner = str(board.get("social_connection_id") or primary) if board is not None else ""
    caps = []
    if (not owner or owner == primary) and state.get("social_connection_platform") == platform:
        caps.append((state.get("_social_connection_data") or {}).get("media_item_limit"))
    for account_id, context in (state.get(CONTEXTS_KEY) or {}).items():
        if (not owner or owner == str(account_id)) and context.get("platform") == platform:
            caps.append(context.get("media_item_limit"))
    return min((cap for cap in caps if cap is not None), default=None)


def post_media_limit(db, post, platform: str) -> int | None:
    from app.services.posts.media_url_rules import rule_targets

    return min((t.max_items for t in rule_targets(db, post)
                if t.platform == platform and t.max_items is not None), default=None)


def platform_label(platform: str) -> str:
    provider = PROVIDERS.get(platform)
    return provider.label if provider else platform


def photo_key(photo_id: UUID) -> str:
    """The part of a copy's :func:`photo_file_name` that names its chat photo."""
    return photo_id.hex[:12]


def photo_file_name(photo: ChatAttachment, number: int) -> str:
    ext = _EXTENSIONS.get(photo.mime_type, "bin")
    return f"{FILE_PREFIX}{number}-{photo_key(photo.id)}.{ext}"


def file_photo_key(file_name: Optional[str]) -> Optional[str]:
    """The chat photo a post media's file name says it was copied from
    (:func:`photo_key`), read back from the name this module writes; None for any other file."""
    if not file_name or not file_name.startswith(FILE_PREFIX):
        return None
    number, _, rest = file_name[len(FILE_PREFIX):].partition("-")
    key = rest.split(".", 1)[0]
    return key if number.isdigit() and len(key) == 12 else None


def is_photo(media: PostMedia, photo: ChatAttachment) -> bool:
    """Whether a post's media is this chat photo: a copy of it (its file name), or the same library file (an
    image drawn on the post outside a chat turn; a copy taken from the library)."""
    return file_photo_key(media.file_name) == photo_key(photo.id) \
        or (photo.source_asset_id is not None and media.asset_id == photo.source_asset_id)


def live_photos(db: Session, user_id, session_id: str, ids: list[str]) -> dict[str, ChatAttachment]:
    """This chat's photos among ``ids`` that still have a file (not deleted, not expired)."""
    wanted = []
    for raw in ids:
        try:
            wanted.append(UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if not wanted:
        return {}
    now = datetime.now(timezone.utc)
    rows = db.query(ChatAttachment).filter(
        ChatAttachment.id.in_(wanted), ChatAttachment.user_id == user_id,
        ChatAttachment.session_id == session_id, ChatAttachment.status == "uploaded",
    ).all()
    return {str(r.id): r for r in rows if r.source_asset_id or r.expires_at is None or r.expires_at > now}


def card_target(db: Session, user: User, state: Optional[dict], session_post: dict) -> tuple[Post, bool]:
    """``(post, created)``: the post the card's media lives on; a new shadow is committed."""
    from app.services.sessions.post_shadow_create import new_shadow_post
    from app.services.studio_actions import saved_draft

    if session_post.get("saved_draft_id"):
        draft, gone = saved_draft(db, user, session_post)
        if gone is not None:
            raise AttachRefused(
                status.HTTP_409_CONFLICT,
                "This post's draft was deleted or already published, so photos can't be added to it.",
                SAVED_DRAFT_GONE,
            )
        if draft is not None:
            return draft, False
    try:
        shadow_id = UUID(str(session_post.get("db_post_id")))
    except (TypeError, ValueError):
        shadow_id = None
    if shadow_id is not None:
        shadow = db.query(Post).filter(Post.id == shadow_id, Post.user_id == user.id).first()
        if shadow is not None and went_out(db, user.id, shadow):
            raise went_out_refusal()  # a delivered shadow: a new draft copying it takes the photo
        if shadow is not None:
            return shadow, False
    shadow = new_shadow_post(db, user.id, state or {}, session_post)
    db.commit()
    return shadow, True


def went_out(db: Session, user_id, post: Post) -> bool:
    """The post is out on a network — published, or archived or a shadow after a delivery (a
    settlement archives a delivered shadow): as it is it takes no new media and loses none; a new
    draft copying it does (``new_draft``). Read off the post itself, so a card linked by its shadow
    alone (``db_post_id``) is caught as its saved draft is."""
    from app.services.post_status import was_ever_delivered

    return post.status == "published" or (
        post.status in ("archived", "session_shadow") and was_ever_delivered(db, post.id, user_id)
    )


def went_out_refusal() -> AttachRefused:
    """:data:`SAVED_DRAFT_GONE` marked ``went_out``: the callers' ``new_draft.refused_why`` routes it
    to a new draft copying the post."""
    return AttachRefused(
        status.HTTP_409_CONFLICT,
        "This post's draft was deleted or already published, so photos can't be added to it.",
        SAVED_DRAFT_GONE, went_out=True,
    )


def _locked(db: Session, user: User, post_id: UUID) -> Post:
    """The post under its row locks, still one that takes media (never one that went out:
    :func:`went_out`, rechecked here) and not mid-publish."""
    from app.services import post_generation_receipts
    from app.services.posts import get_post, refuse_if_mid_publish

    post, _connection = get_post(db, user, post_id, for_update=True)
    if went_out(db, user.id, post):
        raise went_out_refusal()
    if post.status not in _EDITABLE:
        raise AttachRefused(
            status.HTTP_409_CONFLICT, "This post can't take photos any more.", SAVED_DRAFT_GONE,
        )
    post_generation_receipts.begin(db, post.id)  # a generation's run changes drafts alone
    refuse_if_mid_publish(db, [post.id], user.id)
    return post


def room_refusal(platform: str, held: list, candidate=None, *, max_items: int | None = None) -> Optional[AttachRefused]:
    """Why one more media (``candidate``, an image by default) can't join part 1 of a post
    holding ``held`` (``PostMedia`` rows or stand-ins with ``media_type``, ``mime_type``,
    ``file_size``), else None: the network's photo limit, then its media rule (X's video
    goes alone). One check for the copy and for an image before it is drawn and charged
    (``images.chat_turn.request``, ``image_offer_card.room_on``).

    A post holding its item limit is full when the network would take the new media
    in place of one it holds — a mixed album (videos or GIFs beside photos) too;
    where the mix itself is refused (X's video goes alone), the
    media rule answers."""
    from app.services.posts.media_url_rules import _Candidate

    limit = photo_limit(platform, max_items)
    candidate = candidate or _Candidate("image", "image/png")
    media = [*held, candidate]
    if len(held) >= limit and all(item.media_type == "image" and item.mime_type != "image/gif" for item in media):
        return AttachRefused(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{platform_label(platform)} takes {_photos(limit)} per post, and this post already has {len(held)}.",
            POST_FULL, platform=platform_label(platform), limit=limit,
        )
    items = (PROVIDERS.get(platform) or PROVIDERS[DEFAULT_PLATFORM]).media_for_limit(max_items).max_items_per_part
    if len(held) >= items and _fits_in_place(platform, held, candidate, max_items, items):
        return AttachRefused(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{platform_label(platform)} takes {items} {'item' if items == 1 else 'items'} per post, "
            f"and this post already has {len(held)}.",
            POST_FULL, platform=platform_label(platform), limit=items,
        )
    if platform not in PROVIDERS:
        return None
    # Only what the new media brings is its refusal: its own file limits, and a media-rule issue
    # the post's media did not have already. A held video over the network's length is that video's problem
    # (its post's issue line says so), never a photo's: a photo the network takes beside that video is not refused
    # for the video's length.
    from app.services.publish_media_networks import file_limit_issues

    provider, field = PROVIDERS[platform], "media.parts[0]"
    had = {issue.code for issue in provider.part_media_issues(held, "", field=field, max_items=max_items)}
    issues = file_limit_issues(provider.platform, [candidate], field) or [
        issue for issue in provider.part_media_issues(media, "", field=field, max_items=max_items)
        if issue.code not in had
    ]
    if issues:
        return AttachRefused(status.HTTP_422_UNPROCESSABLE_CONTENT, issues[0].message, NOT_ALLOWED)
    return None


def _fits_in_place(platform: str, held: list, candidate, max_items: int | None, items: int) -> bool:
    """Whether the network's media rule takes ``candidate`` in place of one held media
    (one of each kind tried): the count, not the mix, is what keeps it out."""
    from app.services.posts.media_url_rules import _issues_for

    if platform not in PROVIDERS or items < 1:
        return False
    tried = set()
    for index, item in enumerate(held):
        kind = (item.media_type, item.mime_type)
        if kind in tried:
            continue
        tried.add(kind)
        rest = [*held[:index], *held[index + 1:]][:items - 1]
        if not _issues_for(platform, [*rest, candidate], "", "media", max_items):
            return True
    return False


def photo_alt(state: Optional[dict], photo: ChatAttachment, platform: str, db: Optional[Session] = None) -> Optional[str]:
    """The alt a copy starts with: what a generated image shows (the image
    planner's ``alt``, ``IMAGE_ALTS_KEY``), else its prompt when that describes the whole
    picture — never an edit's prompt, an instruction (its generation row has bases) — else
    what the agent read on the photo (its note's summary); cut to the network's alt limit,
    None where it takes none. The user edits it on the post."""
    from app.agents.graph.pipeline.photo_notes import notes
    from app.agents.shared.constants import IMAGE_ALTS_KEY
    from app.services.chat_attachments import registry
    from app.services.media_library import ALT_TEXT_MAX

    provider = PROVIDERS.get(platform)
    limit = min(provider.media.alt_text_max or 0, ALT_TEXT_MAX) if provider is not None else 0
    if not limit:
        return None
    state = state or {}
    entry = registry.by_id(state).get(str(photo.id)) or {}
    generated, generation_id, prompt, edit = bool(entry.get("generated")), entry.get("generation_id"), entry.get("prompt"), False
    if db is not None:
        from app.models.image_generation import ImageGeneration

        row = (db.query(ImageGeneration.id, ImageGeneration.prompt, ImageGeneration.references)
               .filter(ImageGeneration.chat_attachment_id == photo.id).limit(1).first())
        if row is not None:
            # An edit of a base (an example only followed is no base).
            edit = any((r or {}).get("role") != "example" for r in row.references or [])
            generated, generation_id, prompt = True, generation_id or row.id, prompt or row.prompt
    # A carousel slide, or a redo or retry of one, keeps the slide's words and scene.
    from app.agents.graph.pipeline.carousel import SLIDES_KEY, slide_alt

    slide = slide_alt((state.get(SLIDES_KEY) or {}).get(str(generation_id)) or {}) if generated else ""
    if slide:
        text = slide
    elif generated:
        alts = state.get(IMAGE_ALTS_KEY) or {}
        text = alts.get(str(generation_id)) or (None if edit else prompt)
    else:
        note = notes(state).get(str(photo.id)) or {}
        text = None if note.get("failed") else note.get("summary")
    text = " ".join(str(text or "").split())
    return text[:limit].rstrip() or None


def attach_chat_photo(
    db: Session, user: User, post_id: UUID, photo: ChatAttachment, *, number: int, platform: str,
    relock: Optional[Callable[[], Post]] = None, replacing: Optional[UUID] = None, state: Optional[dict] = None,
    part: int = 1, place: Optional[tuple[Optional[UUID], bool]] = None, swap: Optional[_Swap] = None,
) -> Optional[PostMedia]:
    """Copy one chat photo onto part 1 of the post (``part``: that thread part, its room checked);
    None when it is already there (:func:`is_photo`). ``place``: the composer's ``(segment_id, unplaced)`` for the
    Edit Post window — placed as its library picks are (``media_library_attach.placement``), with
    neither the network's room nor the already-there check: the window's own unsaved media decides both.
    Raises :class:`AttachRefused` (the limit, the network's rule), the web's own
    refusals (``HTTPException``: quota, mid-publish) and ``storage_unavailable``.
    ``replacing``: a media the copy is about to take the place of (an image turn's
    replace, ``images.chat_turn``) — left out of the limit and the network's rule.
    ``swap``: a replace's copy — its room is the part's once the replace is done, and it waits on no part
    (:func:`attach_photos`).
    ``state``: the chat's, for the copy's alt (:func:`photo_alt`)."""
    from app.services import media_library, r2_storage
    from app.services.chat_attachments.library import picked
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.posts.media_claim import claim_row, store_and_confirm
    from app.services.media_library_attach import _segment_for, placement
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_url_rules import _Candidate

    source_key, name = photo.r2_key, photo_file_name(photo, number)
    mime, size, dims = photo.mime_type, photo.file_size, (photo.width, photo.height)
    sent = picked(photo)
    post = (relock or (lambda: _locked(db, user, post_id)))()
    segment_id, unplaced = placement(post, *place) if place is not None else (None, False)
    if place is None:
        segment_id = _segment_for(post, part)  # 422 part_out_of_range for a part the post does not have
        held = [m for m in _existing_part_media(db, post, part) if replacing is None or m.id != replacing]
        if swap is not None:
            held = [*(m for m in held if m.id not in swap.going), *(row for _n, row in swap.stored)]
        if any(is_photo(m, photo) for m in held):
            db.commit()
            return None
        refused = room_refusal(platform, held, _Candidate("video" if mime.startswith("video/") else "image", mime, size),
                               max_items=post_media_limit(db, post, platform))
        if refused is not None:
            db.commit()
            raise refused
        if swap is not None:
            segment_id, unplaced = None, True
    alt = photo_alt(state, photo, platform, db)
    release_for_owner_edit(db, user_id=user.id, post_id=post.id)
    if photo.source_asset_id:
        from app.services.media_library_attach import attach_from_library

        return attach_from_library(db, user, post.id, photo.source_asset_id, chat_photo=photo, file_name=name,
                                   alt_text=alt, part=part,
                                   **({"segment_id": segment_id, "unplaced": unplaced}
                                      if place is not None or swap is not None else {}))
    row = claim_row(db, user, post, file_name=name, mime_type=mime, file_size=size, segment_id=segment_id,
                    commit=True, unplaced=unplaced)
    target_key = row.r2_key
    db.rollback()  # no transaction across the copy
    store_and_confirm(db, user, row, lambda: r2_storage.copy_object(source_key, target_key), "copy", source="chat")
    if dims[0] or alt:
        if dims[0]:
            row.width, row.height = dims
        row.alt_text = alt or row.alt_text
        db.commit()
    media_library.register_media(db, row, original=sent, source="chat")  # best effort, as every attached image
    db.refresh(row)
    return row


def replaced_media(db: Session, user: User, post_id: UUID, keep: set[str], *, any_image: bool = False,
                   part_only: bool = False, segment_id: Optional[UUID] = None,
                   keep_assets: frozenset = frozenset(), any_video: bool = False) -> dict[UUID, str]:
    """``{media id: type}`` of the post's chat photos (by their :func:`photo_file_name`) a replace takes off: all but
    ``keep`` (and those of the library files ``keep_assets``: the same photos, :func:`is_photo`). ``any_image``: the
    post's own images too, whatever their source (a library file, a drawn image) — "replace the photo with photo 1"
    replaces the photo the post shows (a library image stayed and the chat photo went on beside
    it). ``part_only``: only the thread part ``segment_id`` names (None: part 1), a chat copy on another part stays; else
    every part's chat copies and part 1's images, as before. ``any_video``: with ``any_image``, its videos too — a
    video put on in their place replaces the post's media whatever it is (a network takes one video, alone)."""
    from sqlalchemy import and_, or_

    on_part = PostMedia.segment_id.is_(None) if segment_id is None else PostMedia.segment_id == segment_id
    chat_copy = and_(PostMedia.file_name.startswith(FILE_PREFIX), on_part) if part_only \
        else PostMedia.file_name.startswith(FILE_PREFIX)
    kinds = ("image", "video") if any_video else ("image",)
    its_image = and_(PostMedia.media_type.in_(kinds), on_part, PostMedia.unplaced.is_(False))
    return {
        media_id: kind for media_id, file_name, kind, asset_id in db.query(
            PostMedia.id, PostMedia.file_name, PostMedia.media_type, PostMedia.asset_id,
        ).filter(
            PostMedia.post_id == post_id, PostMedia.user_id == user.id,
            PostMedia.status.in_(("pending", "uploaded")), or_(chat_copy, its_image) if any_image else chat_copy,
        ).order_by(PostMedia.position).all()
        if file_photo_key(file_name) not in keep and (asset_id is None or asset_id not in keep_assets)
    }


def remove_chat_photos(db: Session, user: User, post_id: UUID, keep: set[str], *, any_image: bool = False) -> list[str]:
    """Take off the post's chat photos but ``keep`` (:func:`replaced_media`); return the media types removed
    (:func:`remove_media`)."""
    going = replaced_media(db, user, post_id, keep, any_image=any_image)
    remove_media(db, user, post_id, list(going))
    return list(going.values())


def remove_media(db: Session, user: User, post_id: UUID, media_ids: list) -> None:
    """Take ``media_ids`` off the post — the web's own delete: a post that went out refuses
    (:func:`went_out_refusal`, under its lock), mid-publish refuses (``HTTPException`` 409), a frozen
    delivery is released. The library keeps its copy."""
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.media import delete_media
    from app.services.posts import get_post, refuse_if_mid_publish

    if not media_ids:
        db.commit()
        return
    from app.services import post_generation_receipts

    post, _connection = get_post(db, user, post_id, for_update=True)
    if went_out(db, user.id, post):  # never off a post that went out
        raise went_out_refusal()
    post_generation_receipts.begin(db, post_id)
    refuse_if_mid_publish(db, [post_id], user.id)
    release_for_owner_edit(db, user_id=user.id, post_id=post_id)
    for media_id in media_ids:
        delete_media(db, user.id, media_id)


def _limit_note(platform: str, limit: int, added: int, left_out: list[int]) -> str:
    from app.services.chat_attachments.registry import numbers_label

    label = platform_label(platform)
    noun = "photo" if len(left_out) == 1 else "photos"
    takes = f"{label} takes {_photos(limit)} per post"
    if added:
        kept = "only the first was added" if added == 1 else f"the first {added} were added"
        return f"{takes}, so {kept}; {noun} {numbers_label(left_out)} left out."
    was = "was" if len(left_out) == 1 else "were"
    return f"{takes} and this post already has {limit}, so {noun} {numbers_label(left_out)} {was} not added."


def _photos(count: int) -> str:
    """``1 photo`` / ``4 photos``."""
    return f"{count} photo" if count == 1 else f"{count} photos"


def _why(exc: Exception) -> str:
    """Why a photo did not go on, for its ``Outcome.refused`` line."""
    from app.mcp.errors import McpFailure
    from app.services.plan_limits import LimitExceeded

    if isinstance(exc, AttachRefused):
        return exc.message
    if isinstance(exc, McpFailure):
        return "storage is unavailable right now" if exc.code == "storage_unavailable" else exc.message
    said = exc.detail if isinstance(exc, HTTPException) else exc.upgrade_message if isinstance(exc, LimitExceeded) else None
    return said if isinstance(said, str) and said else "it could not be added"


def attach_photos(
    db: Session, user: User, state: Optional[dict], session_post: dict,
    photos: list[tuple[int, ChatAttachment]], *, platform: str, replace: bool = False, part: int = 1,
) -> Outcome:
    """Copy ``photos`` (``(chat number, row)``, in order) onto the post's card — onto thread part ``part`` (
    422 ``part_out_of_range`` raises for a part it does not have); with ``replace`` that part's earlier chat
    photos make room for them, taken off only once a new one is stored (:func:`_swap_in`). A refusal of the post
    itself (its draft gone) raises, and so does a failure that left the post as it was; one of a photo becomes a
    line of the outcome."""
    from app.services.media_library_attach import _segment_for

    # An audio sent in the chat is only ever a video's sound: never a post's media.
    audio = [(n, p) for n, p in photos if str(p.mime_type or "").startswith("audio/")]
    photos = [(n, p) for n, p in photos if not str(p.mime_type or "").startswith("audio/")]
    post, created = card_target(db, user, state, session_post)
    post_id = post.id
    segment_id = _segment_for(post, part)
    outcome = Outcome(post_id=str(post_id), created_shadow=created)
    outcome.refused += [(n, "an audio file sent in the chat is only a video's sound") for n, _p in audio]
    outcome.video_numbers = {number for number, photo in photos if photo.mime_type.startswith("video/")}
    swap: Optional[_Swap] = None
    if replace:
        going = replaced_media(db, user, post_id, {photo_key(photo.id) for _, photo in photos},
                               any_image=True, part_only=True, segment_id=segment_id,
                               keep_assets=frozenset(p.source_asset_id for _, p in photos if p.source_asset_id),
                               any_video=bool(outcome.video_numbers))
        if going:
            _locked(db, user, post_id)  # a post that went out, or is going out now, refuses before anything is stored
            swap = _Swap(going)
        db.commit()
    failed: Optional[Exception] = None
    for index, (number, photo) in enumerate(photos):
        try:
            row = attach_chat_photo(db, user, post_id, photo, number=number, platform=platform, state=state,
                                    part=part, swap=swap)
        except AttachRefused as refused:
            db.rollback()
            if refused.code == POST_FULL:
                outcome.left_out = [n for n, _p in photos[index:]]
                on = len(outcome.added if swap is None else swap.stored)
                outcome.notes.append(_limit_note(platform, refused.fields["limit"], on, outcome.left_out))
                break
            outcome.refused.append((number, refused.message))
            continue
        except HTTPException as exc:
            db.rollback()
            outcome.refused.append((number, _why(exc)))
            if exc.status_code == status.HTTP_409_CONFLICT:
                break  # the post is being published: nothing more goes on now
            continue
        except Exception as exc:  # storage, a plan's limit: said beside what did go on
            db.rollback()
            logger.exception("chat photo %s not stored for post %s", number, post_id)
            failed = exc
            outcome.refused.append((number, _why(exc)))
            continue
        if row is None:
            outcome.already.append(number)
        elif swap is not None:
            swap.stored.append((number, row))
        else:
            outcome.added.append(number)
    if swap is not None and (swap.stored or outcome.already and failed is None):
        _swap_in(db, user, post_id, outcome, swap, platform=platform, part=part)
    if failed is not None and not (outcome.added or outcome.already or outcome.removed):
        raise failed
    return outcome


def _swap_in(db: Session, user: User, post_id: UUID, outcome: Outcome, swap: _Swap, *, platform: str, part: int) -> None:
    """A replace's second half, its new files stored: the media they replace come off, then each new one goes on
    ``part``. The outcome names what came off and what went on, whatever fails between; a post that refuses the
    first removal (it went out, it is being published) raises, nothing changed on it. A media the user took off
    meanwhile (404) is off already: the new ones still go on, and it is not said as taken off here."""
    from app.services.posts.media_claim import compensate

    for media_id, kind in swap.going.items():
        try:
            remove_media(db, user, post_id, [media_id])
        except Exception as exc:
            db.rollback()
            if isinstance(exc, HTTPException) and exc.status_code == status.HTTP_404_NOT_FOUND:
                continue
            if isinstance(exc, HTTPException) and not outcome.removed:
                for _number, row in swap.stored:
                    compensate(db, row)
                raise
            logger.exception("media %s not taken off post %s", media_id, post_id)
            outcome.notes.append(NOT_TAKEN_OFF)
            break
        outcome.removed_media.append(kind)
    for number, row in swap.stored:
        try:
            _place(db, user, post_id, row, platform=platform, part=part)
        except Exception as exc:
            db.rollback()
            if not isinstance(exc, HTTPException):
                logger.exception("chat photo %s not placed on post %s", number, post_id)
            compensate(db, row)
            outcome.refused.append((number, _why(exc)))
            continue
        outcome.added.append(number)


def _place(db: Session, user: User, post_id: UUID, row: PostMedia, *, platform: str, part: int) -> None:
    """A stored, ``unplaced`` file onto the post's ``part``, its room read again under the post's lock."""
    from app.services import post_generation_receipts as receipts
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.media_library_attach import _segment_for
    from app.services.posts.media_from_url import _existing_part_media
    from app.services.posts.media_url_rules import _Candidate

    post = _locked(db, user, post_id)
    segment_id = _segment_for(post, part)
    refused = room_refusal(platform, _existing_part_media(db, post, part),
                           _Candidate(row.media_type, row.mime_type, row.file_size),
                           max_items=post_media_limit(db, post, platform))
    if refused is not None:
        raise refused
    release_for_owner_edit(db, user_id=user.id, post_id=post_id)
    change = receipts.begin(db, post_id)
    row.segment_id, row.unplaced = segment_id, False
    receipts.end(db, change)
    db.commit()


__all__ = [
    "AttachRefused", "Outcome", "PHOTO_LIMITS", "attach_chat_photo", "attach_photos", "card_target",
    "file_photo_key", "is_photo", "live_photos", "photo_file_name", "photo_key", "photo_limit", "photo_platform",
    "photo_alt", "remove_chat_photos", "remove_media", "room_refusal", "went_out", "went_out_refusal",
]
