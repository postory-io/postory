"""AI image generations: the request, the worker's run, the read.

``request_generation`` (``POST /api/images/generate``) validates before any
provider call — an empty prompt is 422 ``prompt_required``, over
:data:`models.PROMPT_MAX` 422 ``prompt_too_long``, a resolution tier the model
lacks 422 ``unknown_resolution`` (none asked: the model's default tier) — checks the balance against
the price the dialog showed (the same availability every per-event debit
reads, ``publish_credits_available``, which holds out what the user's open
generations may still take — :func:`held_credits` — under the per-user credits lock) and writes a ``queued`` row.
A shortfall is the standard ``CreditShortfall`` (:class:`ImageCreditShortfall`, which also
names the cheaper tier of the model the balance covers) (429 ``credit_limit``: the
upgrade dialog). The same ``idempotency_key`` answers the same row.

``run_generation`` (the Celery task) claims a queued row, calls the provider
with no transaction open, converts the image to JPEG, stores it on the post
through the web's own media rules (``media_claim.claim_row`` +
``store_and_confirm``) with no alt text (a prompt is an instruction, not a
description: the user adds their own alt, as for an upload), and only then charges:
``models.credits_for`` — one ``image`` ledger row per generation
(``on_conflict_do_nothing`` on the partial unique index, the
``charge_publish`` pattern). Every failure is a code on the row and charges
nothing. Enforcement off (the ops switch) or an unlimited plan stores
the image free, as every metered action does.

Input photos and destinations: ``references`` (at most 3,
``references.validate``) price the generation at ``price_credits_for(n)`` and
allow ``aspect="match"`` (resolved here from the first base photo's size, else by
the worker from its bytes; an example photo — ``"role": "example"``,
never sets the shape, so "match" needs a base); ``replace_media_id`` (a post only) makes the image
take that media's place (``store.on_post``); ``target="chat"`` with a
``session_id`` and no post lands it as a sent chat photo (``store.in_chat``) —
the service's own path for the chat turn, never the REST route. Both paths
share one hourly limit, :data:`HOURLY_LIMIT` starts per user
(:func:`_require_hourly_room`: 429 ``rate_limited`` with ``retry_after``).

The media library as destination (``generate_image`` with no post):
``target="library"`` with an optional ``folder_id`` (checked as the user's) and no
post, part, replace or chat, refused up front when the library has no room for it
(:func:`require_library_room`); the worker stores the JPEG as a library file
(``store.in_library``) and points ``asset_id`` at it.

A queued row past :data:`STALE_AFTER` has lost its hold: the claim closes it as
``timeout`` and never draws it (:func:`_claim`).
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.edition import CLOUD
from app.models.chat_attachment import ChatAttachment
from app.models.image_generation import ImageGeneration
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.user import User
from app.services import generation_scope
from app.services.coded_http_error import CodedHTTPException
from app.services.images import generate, post_chat, store
from app.services.images import references as _references
from app.services.images.models import ASPECTS, MATCH, PROMPT_MAX, credits_for, get_model
from app.services.llm import key_reserve
from app.services.plan_limits.extra_credits import top_up_line
from app.services.plan_limits.shortfall import CreditShortfall

logger = logging.getLogger(__name__)

#: A generation still queued this long after it was asked for, or still running this
#: long after a worker claimed it, is over: the task's hard limit (270 s:
#: ``tasks/images.py``, the longest (180 s) provider deadline plus reading and
#: storing) is inside it, so nothing can still be drawing it (R08: a running one is
#: measured from its claim, never from the request — a job queued four minutes is
#: not stale a minute after it starts).
STALE_AFTER = timedelta(minutes=5)
_EDITABLE = store.EDITABLE
_OPEN = ("queued", "running")
#: Generations one user may start per rolling hour, by any path (the post's
#: dialog and the chat); the route's own ``IMAGE_GENERATE_RATE_LIMIT`` stays too.
HOURLY_LIMIT = 30
_HOUR = timedelta(hours=1)
TARGETS = ("post", "chat", "library")


def _refuse(code: str, status_code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _live_clause(now: datetime):
    """An open generation not yet stale (:data:`STALE_AFTER`, from its claim when running)."""
    cutoff = now - STALE_AFTER
    return or_(
        and_(ImageGeneration.status == "queued", ImageGeneration.created_at > cutoff),
        and_(
            ImageGeneration.status == "running",
            func.coalesce(ImageGeneration.started_at, ImageGeneration.created_at) > cutoff,
        ),
    )


def _is_stale(row: ImageGeneration, now: datetime) -> bool:
    if row.status == "queued":
        return row.created_at < now - STALE_AFTER
    if row.status == "running":
        return (row.started_at or row.created_at) < now - STALE_AFTER
    return False


def held_credits(
    db: Session, user_id, *, since: Optional[datetime] = None, until: Optional[datetime] = None
) -> Decimal:
    """What the user's open generations may still take (their shown prices) —
    held out of every spender's balance by ``publish_credits_available``."""
    total = (
        db.query(func.coalesce(func.sum(ImageGeneration.price_credits), 0))
        .filter(
            ImageGeneration.user_id == user_id, _live_clause(_now()),
            *([ImageGeneration.created_at >= since, ImageGeneration.created_at < until] if since else []),
        )
        .scalar()
    )
    return Decimal(total or 0)


def held_of_generation(db: Session, post_generation_id) -> Decimal:
    """:func:`held_credits` of one post generation's own images (its ``max_credits``)."""
    total = db.query(func.coalesce(func.sum(ImageGeneration.price_credits), 0)).filter(
        ImageGeneration.generation_id == post_generation_id, _live_clause(_now())).scalar()
    return Decimal(total or 0)


class ImageCreditShortfall(CreditShortfall):
    """``credit_limit`` for an image, with the cheaper tier of its model the balance
    covers (``affordable_resolution`` and its ``affordable_price_credits``; both None
    when there is none): the web and the chat card say "or pick 1K" from these fields,
    never from the message."""

    def __init__(self, *, affordable_resolution: Optional[str] = None,
                 affordable_price_credits: Optional[int] = None, **kw) -> None:
        super().__init__(**kw)
        self.affordable_resolution = affordable_resolution
        self.affordable_price_credits = affordable_price_credits

    def to_dict(self) -> dict:
        return {**super().to_dict(), "affordable_resolution": self.affordable_resolution,
                "affordable_price_credits": self.affordable_price_credits}


def _require_budget(db: Session, user: User, price: Decimal) -> None:
    """The image's price against what its post generation's ``max_credits`` leaves, its text's
    message counted (a run that saves a post owes it); read and reserved under that generation's
    lock, whatever the balance."""
    from app.plans import get_plan
    from app.services import post_generations, turn_credits
    from app.services.plan_limits import BudgetExceeded

    left = post_generations.over_budget(db, float(price), message=True)
    if left is not None:
        db.rollback()
        turn_credits.refused_by_budget()
        post_generations.note_refusal(post_generations.BUDGET_EXCEEDED, price, left)
        raise BudgetExceeded(balance=left, cost=price, plan=get_plan(user.plan).slug)


def _require_credits(db: Session, user: User, price: Decimal, model=None, references: int = 0,
                     resolution: Optional[str] = None) -> None:
    from app.plans import get_plan
    from app.services import post_generations
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    if not enforcement_active(user):
        return
    # Already less what the user's open generations may still take.
    available = publish_credits_available(db, user)
    if math.isinf(available):
        return
    spendable = max(0.0, available)
    if spendable >= float(price):
        return
    db.rollback()
    post_generations.note_refusal(post_generations.CREDIT_LIMIT, price, spendable)
    cheaper = model.affordable_resolution(spendable, references, resolution) if model is not None else None
    cheaper_price = model.tier_price(cheaper, references) if cheaper is not None else None
    raise ImageCreditShortfall(
        affordable_resolution=cheaper.id if cheaper is not None else None,
        affordable_price_credits=cheaper_price,
        balance=spendable,
        cost=price,
        current=int(math.ceil(float(price) - spendable)),
        limit=int(spendable),
        plan=get_plan(user.plan).slug,
        # The web words the wall from balance and cost by this field;
        # the English message stays for MCP and other clients.
        reason="ai_image",
        upgrade_message=(
            f"This image costs up to {int(price)} credits and you have {int(spendable)}. "
            f"{top_up_line(user, 'to generate it')}"
            + (f" Or pick {cheaper.id} ({cheaper_price} credits)." if cheaper is not None else "")
        ),
    )


def require_shown_price(db: Session, user: User, model_id: Optional[str], resolution_id: Optional[str],
                        references: int = 0) -> None:
    """Raise ``ImageCreditShortfall``, naming the image's price, when the balance does not cover one image at these
    settings (an unknown model or tier: the default's, as the draw takes them). Starts and holds nothing."""
    from app.services import model_choice
    from app.services.images.models import default_model_for, get_model
    from app.services.plan_limits import trial_caps

    model = get_model(model_id or "") or default_model_for(
        resolution_id, references, trial_caps.image_cap(user), model_choice.image(user.agent_preferences))
    tier = model.resolution_or_default(resolution_id)
    _require_credits(db, user, Decimal(model.tier_price(tier, references)), model, references, tier.id)


def require_library_room(db: Session, user: User, tier) -> None:
    """A library image needs room before the provider is paid: checked only
    when it is stored, a full library left each start drawn, paid and thrown away, with
    nothing to charge. ``LimitExceeded`` (``media_library_full``). Its size is unknown
    before the draw: a quarter byte per pixel of the tier's square (1K ≈ 256 KB, 4K ≈ 4 MB),
    about what its JPEG weighs; the store checks the real size again under the lock."""
    from app.services.plan_limits import check_library_room

    check_library_room(db, user, tier.side * tier.side // 4)


def hourly_wait(db: Session, user_id, starts: int = 1) -> Optional[int]:
    """Seconds until the next ``starts`` starts fit in :data:`HOURLY_LIMIT` per rolling hour
    (a carousel checks its whole deck), or None when they fit now. A read only: callers that check before a commitment
    (MCP spends its confirmation after it) use it; the start itself re-checks
    under the credits lock (:func:`_require_hourly_room`)."""
    now = _now()
    count, oldest = (
        db.query(func.count(ImageGeneration.id), func.min(ImageGeneration.created_at))
        .filter(ImageGeneration.user_id == user_id, ImageGeneration.created_at > now - _HOUR)
        .one()
    )
    if (count or 0) + starts <= HOURLY_LIMIT:
        return None
    if starts > 1:
        # The start that has to expire first for all ``starts`` to fit: the (over)-th oldest.
        over = (count or 0) + starts - HOURLY_LIMIT
        times = [t for (t,) in db.query(ImageGeneration.created_at).filter(
            ImageGeneration.user_id == user_id, ImageGeneration.created_at > now - _HOUR,
        ).order_by(ImageGeneration.created_at).limit(over).all()]
        oldest = times[-1] if times else oldest
    return max(1, math.ceil(((oldest or now) + _HOUR - now).total_seconds()))


def _require_hourly_room(db: Session, user_id, starts: int = 1) -> None:
    """At most :data:`HOURLY_LIMIT` starts per rolling hour; the 429 says when one frees.
    Read under the credits lock, so two presses at once cannot both take the last."""
    retry_after = hourly_wait(db, user_id, starts)
    if retry_after is None:
        return
    db.rollback()
    # The body the route's own limiter answers (app/main.py): top-level ``code`` and
    # ``retry_after``, so the dialog reads both alike; ``detail`` carries the code too.
    raise CodedHTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, {"code": "rate_limited"},
        code="rate_limited", fields={"retry_after": retry_after},
    )


def _post_for(
    db: Session, user: User, post_id, segment_id, replace_media_id, unplaced: bool = False,
) -> tuple[Post, Optional[uuid.UUID], bool]:
    """The post (404 / 422 as before) and the part the image goes on: a replaced
    media's own part when none was named; a replaced media of another post or part
    is 422 ``replace_not_on_post`` (one already gone is fine: the image is added).
    The third value: the image is for a part only the composer has (``unplaced``,
    or a replaced media that is) — never part 1."""
    from app.services.posts import refuse_if_mid_publish

    post = db.query(Post).filter(Post.id == post_id, Post.user_id == user.id).first()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    if post.status not in _EDITABLE:
        raise _refuse("post_not_editable")
    if replace_media_id is not None:
        old = db.query(PostMedia).filter(PostMedia.id == replace_media_id, PostMedia.user_id == user.id).first()
        if old is not None:
            if old.post_id != post.id or (segment_id is not None and old.segment_id != segment_id):
                raise _refuse("replace_not_on_post")
            segment_id = old.segment_id
            unplaced = old.unplaced
    if segment_id is not None and not any(s.id == segment_id for s in post.segments or []):
        raise _refuse("part_out_of_range")
    refuse_if_mid_publish(db, [post.id], user.id)
    return post, segment_id, bool(unplaced) and segment_id is None


def request_generation(
    db: Session,
    user: User,
    *,
    post_id: Optional[uuid.UUID] = None,
    segment_id: Optional[uuid.UUID] = None,
    unplaced: bool = False,
    prompt: str,
    model_id: str,
    aspect: str,
    idempotency_key: uuid.UUID,
    references: Sequence = (),
    match: Optional[tuple[str, uuid.UUID]] = None,
    replace_media_id: Optional[uuid.UUID] = None,
    target: str = "post",
    session_id: Optional[str] = None,
    resolution: Optional[str] = None,
    folder_id: Optional[uuid.UUID] = None,
    sheet: Optional[str] = None,
    batch: int = 1,
) -> tuple[ImageGeneration, bool]:
    """Write a queued generation, or answer the one this key already made.

    ``batch``: this start is the first of that many variants (:func:`request_variants`): the hourly room and the
    credits are checked for all of them at once.

    ``target="post"`` needs ``post_id``; ``target="chat"`` needs ``session_id``
    (an ADK session the caller has already checked is the user's) and takes no
    post, part or replace; ``target="library"`` takes none of them, only an
    optional ``folder_id`` of the user's. ``sheet``: kept on the row (the model's docstring). ``match``: the reference (its kind and id) whose shape
    the aspect "match" takes, else the first's. ``(row, created)``: enqueue the task only when ``created``.
    One image named twice (a chat photo and a post's copy of it) is sent and priced
    once, as the chat photo (it outlives a replace of the copy).
    """
    from app.services.plan_limits import trial_caps
    from app.services.plan_limits.extra_credits import acquire_credits_lock

    existing = by_key(db, user.id, idempotency_key)
    if existing is not None:
        return existing, False

    text = (prompt or "").strip()
    if not text:
        raise _refuse("prompt_required")
    if len(text) > PROMPT_MAX:
        raise _refuse("prompt_too_long")
    from app.services.llm.local_ai import validate_model
    validate_model(model_id)
    model = get_model(model_id)
    if model is None:
        raise _refuse("unknown_model")
    tier = model.resolution(resolution)
    if tier is None:
        raise _refuse("unknown_resolution")
    refs = _references.parse(references)
    if aspect not in ASPECTS and not (aspect == MATCH and any(not r.example for r in refs)):
        raise _refuse("unknown_aspect")
    if target not in TARGETS:
        raise _refuse("unknown_target")
    if folder_id is not None and target != "library":
        raise _refuse("folder_takes_library")
    if target == "library":
        if post_id is not None or segment_id is not None or replace_media_id is not None or session_id:
            raise _refuse("library_takes_no_post")
        from app.services.media_library_folders import require_folder

        require_folder(db, user.id, folder_id)
        require_library_room(db, user, tier)
        post = None
    elif target == "chat":
        if post_id is not None or segment_id is not None or replace_media_id is not None:
            raise _refuse("chat_takes_no_post")
        if not session_id or len(session_id) > 128:
            raise _refuse("session_required")
        post = None
    else:
        if post_id is None:
            raise _refuse("post_required")
        post, segment_id, unplaced = _post_for(db, user, post_id, segment_id, replace_media_id, unplaced)
    refs = _references.ordered(_references.without_copies(db, user.id, refs))
    sources = _references.validate(db, user.id, refs, model.max_references)
    # Bases come first (``references.ordered``): "match" is the first base's shape, unless named.
    shape = next((s for r, s in zip(refs, sources) if (r.kind, r.id) == match), sources[0] if sources else None)
    if aspect == MATCH and shape.width and shape.height:
        aspect = model.resolve_match(shape.width, shape.height)

    price = Decimal(model.price_credits_for(len(refs), tier.id))
    acquire_credits_lock(db, user.id)
    # The same key pressed twice at once: the second waited on the lock for the first's
    # commit, and answers its row — never counts that row's hold against itself.
    existing = by_key(db, user.id, idempotency_key)
    if existing is not None:
        db.commit()
        return existing, False
    _require_hourly_room(db, user.id, batch)
    if not model.subscription:  # a local subscription's picture costs 0 and holds nothing
        trial_caps.require_image(db, user, price, batch)
        _require_credits(db, user, price * batch, model, len(refs), tier.id)
        _require_budget(db, user, price * batch)
    stmt = (
        pg_insert(ImageGeneration.__table__)
        .values(
            id=uuid.uuid4(),
            user_id=user.id,
            post_id=post.id if post is not None else None,
            segment_id=segment_id if post is not None else None,
            target_segment_id=segment_id if post is not None else None,
            target_unplaced=bool(unplaced) and post is not None,
            prompt=text,
            model=model.id,
            aspect=aspect,
            resolution=tier.id,
            status="queued",
            price_credits=price,
            credits_charged=Decimal("0"),
            idempotency_key=idempotency_key,
            references=[r.as_json() for r in refs],
            replace_media_id=replace_media_id if post is not None else None,
            session_id=session_id if target == "chat" else None,
            to_library=target == "library",
            folder_id=folder_id if target == "library" else None,
            generation_id=generation_scope.current(),
            sheet=sheet or None,
        )
        .on_conflict_do_nothing(constraint="uq_image_generations_user_key")
        .returning(ImageGeneration.__table__.c.id)
    )
    created = db.execute(stmt).first() is not None
    db.commit()
    return by_key(db, user.id, idempotency_key), created


#: Takes of one ask a start makes at most ("Variants"): each its own generation, priced as one.
MAX_VARIANTS = 4


def variant_keys(key: uuid.UUID, variants: int) -> list[uuid.UUID]:
    """The idempotency keys of a start's variants: its own, then one derived per further take (a replay finds them)."""
    return [key, *(uuid.uuid5(key, f"variant-{i}") for i in range(1, variants))]


def request_variants(
    db: Session, user: User, variants: int = 1, *, idempotency_key: uuid.UUID, **request,
) -> list[tuple[ImageGeneration, bool]]:
    """``variants`` takes of one ask (1 to :data:`MAX_VARIANTS`, else 422 ``variants_out_of_range``), each its own
    generation by :func:`request_generation`: ``[(row, created)]`` in order. The first checks the hourly room and
    the credits for all of them; on a post only the first takes ``replace_media_id``, the others are added.

    The first take runs and is charged by then, so a later one refused is no refusal of the ask: answered as one,
    the user would start the whole ask again and pay for the first twice. It is left out, or stands as failed."""
    if not 1 <= int(variants or 1) <= MAX_VARIANTS:
        raise _refuse("variants_out_of_range")
    keys = variant_keys(idempotency_key, int(variants or 1))
    out = [request_generation(db, user, idempotency_key=keys[0], batch=len(keys), **request)]
    for key in keys[1:]:
        try:
            out.append(request_generation(db, user, idempotency_key=key, **{**request, "replace_media_id": None}))
        except HTTPException as exc:
            logger.warning("AI image: a further take of %s not started: %s", keys[0], exc.detail)
            db.rollback()
            failed = by_key(db, user.id, key)
            if failed is not None:
                out.append((failed, True))
    return out


def by_key(db: Session, user_id, key: uuid.UUID) -> Optional[ImageGeneration]:
    return (
        db.query(ImageGeneration)
        .filter(ImageGeneration.user_id == user_id, ImageGeneration.idempotency_key == key)
        .first()
    )


def get_generation(db: Session, user_id, generation_id: uuid.UUID) -> ImageGeneration:
    """The owner's generation (404 otherwise); one left open past
    :data:`STALE_AFTER` is closed here (:func:`close_stale`)."""
    row = (
        db.query(ImageGeneration)
        .filter(ImageGeneration.id == generation_id, ImageGeneration.user_id == user_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generation not found")
    close_stale(db, [row])
    return row


def close_stale(db: Session, rows: Sequence[ImageGeneration]) -> None:
    """Close the open generations among ``rows`` left past :data:`STALE_AFTER` (queued:
    since asked; running: since claimed) as ``timeout``, charging nothing, in one write;
    the rows read their new state. A worker restart (every deploy) loses a draw in
    flight: whoever reads it next — the dialog's poll (:func:`get_generation`), the chat's
    image cards (``sessions/image_offers``) — closes it, so it shows failed with Try again."""
    now = _now()
    stale = [row for row in rows if _is_stale(row, now)]
    if not stale:
        return
    closed = db.execute(
        update(ImageGeneration)
        .where(ImageGeneration.id.in_([row.id for row in stale]), ImageGeneration.status.in_(_OPEN),
               ~_live_clause(now))
        .values(status="failed", error_code="timeout", finished_at=now)
        .returning(ImageGeneration.id)
    ).scalars().all()
    db.commit()
    for row in stale:
        db.refresh(row)
    for generation_id in closed:
        logger.error(
            "AI image generation %s never finished", generation_id,
            extra={"failure_kind": "ai_image_stale"},
        )


def media_of(db: Session, row: ImageGeneration) -> Optional[PostMedia]:
    if row.media_id is None:
        return None
    return db.query(PostMedia).filter(PostMedia.id == row.media_id).first()


def asset_of(db: Session, row: ImageGeneration):
    """A library result's file while it is in the library (deleted there: None)."""
    from app.models.media_asset import MediaAsset

    if row.asset_id is None:
        return None
    return db.query(MediaAsset).filter(
        MediaAsset.id == row.asset_id, MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
    ).first()


def chat_photo_of(db: Session, row: ImageGeneration) -> Optional[ChatAttachment]:
    """A chat result's photo while it is still there (removed or expired: None)."""
    if row.chat_attachment_id is None:
        return None
    photo = db.query(ChatAttachment).filter(ChatAttachment.id == row.chat_attachment_id).first()
    if photo is None or photo.status != "uploaded" or (photo.expires_at and photo.expires_at <= _now()):
        return None
    return photo


def mark_failed(db: Session, generation_id, code: str) -> None:
    db.rollback()
    db.execute(
        update(ImageGeneration)
        .where(ImageGeneration.id == generation_id, ImageGeneration.status.in_(_OPEN))
        .values(status="failed", error_code=code, finished_at=_now())
    )
    db.commit()


def _claim(db: Session, generation_id) -> Optional[ImageGeneration]:
    """Claim a queued row still inside :data:`STALE_AFTER`. One queued past it has lost its
    hold (:func:`held_credits`), so the balance it held may be spent: it is closed as
    ``timeout`` here (as a reader would close it), never drawn and charged."""
    now = _now()
    claimed = db.execute(
        update(ImageGeneration)
        .where(ImageGeneration.id == generation_id, ImageGeneration.status == "queued",
               ImageGeneration.created_at > now - STALE_AFTER)
        .values(status="running", started_at=now)
        .returning(ImageGeneration.id)
    ).first()
    db.commit()
    if claimed is None:
        row = db.get(ImageGeneration, generation_id)
        if row is not None:
            close_stale(db, [row])
        return None
    return db.get(ImageGeneration, generation_id)


def _charge(db: Session, row: ImageGeneration, cost_usd: Optional[Decimal]) -> Decimal:
    """The ledger row for a stored image, inside the caller's transaction — under the
    per-user credits lock, so the hold the request gate counted turns into this debit
    in the one commit that closes the generation."""
    from app.plans import get_plan
    from app.services.plan_limits import enforcement_active
    from app.services.plan_limits.extra_credits import acquire_credits_lock
    from app.services.plan_limits.generation_charges import charge_image

    model = get_model(row.model)
    if model is not None and model.subscription:  # drawn on a local subscription: no debit
        return Decimal("0")
    acquire_credits_lock(db, row.user_id)
    user = db.get(User, row.user_id)
    if not CLOUD and row.price_credits > 0:
        # A copy whose AI went through Postory Cloud: the cloud charged it there; its receipt says so, no ledger here.
        return credits_for(cost_usd, row.price_credits)
    if user is None or not enforcement_active(user) or get_plan(user.plan).monthly_credits is None:
        return Decimal("0")
    credits = credits_for(cost_usd, row.price_credits)
    if credits <= 0:
        return Decimal("0")
    return charge_image(db, row, credits)


def run_generation(db: Session, generation_id, **kw) -> str:
    """:func:`_run_generation` as the post generation's that asked for the image (none: as none's):
    its place on a post is that run's own change, whichever process draws it and however late."""
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    from app.services.llm.local_ai_contracts import source_of
    row = db.get(ImageGeneration, generation_id)
    if row is None:
        return "skipped"
    owner, model_id = row.generation_id, row.model
    user = db.get(User, row.user_id)
    stored_preferences = user.agent_preferences if user else None
    db.rollback()
    try:
        with permissions(stored_preferences), generation_scope.bound(owner), local_ai.source(source_of(model_id)):
            return _run_generation(db, generation_id, **kw)
    except (local_ai.SourceValidationError, local_ai.SubscriptionError) as exc:
        code = local_ai.IMAGE_FAILURES.get(getattr(exc, "code", None), "subscription_unavailable")
        mark_failed(db, generation_id, code)
        return "failed"


def _always_guidance(db: Session, user_id, guidance: str) -> str:
    """The user's general and image skills marked ``always`` (attached to every picture, on every surface), as the
    image model reads skills (``turn_skills.image_guidance``), but one ``guidance`` already carries; "" with none.
    A failed read draws without them (logged)."""
    try:
        from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, IMAGE_KINDS, image_guidance, user_entries
        from app.services.skills import always_skills

        entries = [e for e in user_entries(db, user_id, always_skills(db, user_id, kinds=IMAGE_KINDS))
                   if f"- {e.get('name')}:" not in guidance]
        text = image_guidance({ACTIVE_SKILLS_KEY: entries}) if entries else ""
    except Exception:  # noqa: BLE001 - the picture is drawn without them
        logger.error("AI image: always skills unread", exc_info=True)
        db.rollback()
        return ""
    if not text or not guidance:
        return text
    return "\n" + text.split("\n", 3)[-1]  # under the guidance's own head


def _run_generation(
    db: Session, generation_id, *, source: Optional[str] = None, announce: bool = True, guidance: str = "",
    on_call: Optional[Callable[[], None]] = None, write_prompt: bool = False, post_text: Optional[str] = None,
    tracking: Optional[dict] = None, auto_skills: bool = False,
) -> str:
    """The worker's whole run for one generation. Returns its final status.

    ``guidance``: text the image model gets after the stored prompt (a chat turn's skills,
    ``images.chat_turn.run``); the row keeps the prompt alone, and the whole text sent in
    ``sent_prompt`` (the photo dialog shows it). ``on_call``: called once
    as the provider is called, the photos read — so a turn names a skill only when the
    image model got it, never for a run its photos stopped before.

    ``write_prompt`` (a post's image: the editor's window, an AI app's ``write_prompt``):
    the fast model writes the prompt drawn from the stored one, the post's text
    (``post_text``: the composer's unsaved text of the part, else the stored) and the photos'
    roles (``prompt_writer``); kept in ``sent_prompt``, its cost charged with the image's.
    A writer failure draws the stored prompt.

    ``auto_skills`` (a picture asked with no skill named: the Generate image window, an AI app's or the API's
    ``generate_image``): with no ``guidance``, the fast model picks the user's skills that fit it
    (``images.skills.choose``), their text sent as a named skill's, stamped used as the provider is called.

    ``source`` (where it was asked from, ``schemas.images.ImageSource``) goes on its
    event. ``announce=False``: the caller sends ``ai_image_generated`` itself
    (:func:`capture_generated`) once it knows more (the chat turn: where the image went);
    ``ai_image_failed`` is always sent here."""
    from app.services.analytics import capture

    row = _claim(db, generation_id)
    if row is None:
        return "skipped"
    model = get_model(row.model)
    prompt, aspect, user_id, resolution = row.prompt, row.aspect, row.user_id, row.resolution
    refs, to_chat = _references.stored(row.references), row.post_id is None and bool(row.session_id)
    to_library = bool(row.to_library)
    target = "library" if to_library else "chat" if to_chat else "post"
    if model is None:
        from app.services.llm.local_ai_contracts import provider_of_image

        # A subscription picture whose worker runs with the local mode off says the service is not running.
        code = "subscription_unavailable" if provider_of_image(row.model) else "provider_error"
        db.rollback()
        mark_failed(db, generation_id, code)
        return "failed"
    if not model.subscription and key_reserve.withheld(db, user_id):
        mark_failed(db, generation_id, generate.PROVIDER_UNAVAILABLE)
        capture(distinct_id=user_id, event="ai_image_failed",
                properties={"model": model.id, "resolution": resolution, "error_code": generate.PROVIDER_UNAVAILABLE,
                            "references": len(refs), "target": target, "source": source})
        return "failed"
    row = db.get(ImageGeneration, generation_id)  # the check ends its transaction
    post = None
    if write_prompt and row.post_id is not None:
        from app.services.images import prompt_writer

        try:
            post = prompt_writer.post_text(db, row.post_id, row.target_segment_id, bool(row.target_unplaced),
                                           post_text)
        except Exception:  # noqa: BLE001 - the stored prompt is drawn, as with no writer
            logger.error("AI image: post text unread for %s", generation_id, exc_info=True,
                         extra={"failure_kind": "ai_image_prompt_writer"})
            db.rollback()
    written = None
    chosen = None
    try:
        if auto_skills and not guidance:
            from app.services.images import skills as image_skills

            chosen = image_skills.choose(db, user_id, prompt)
            guidance = chosen.guidance
        guidance += _always_guidance(db, user_id, guidance)
        sources = _references.load(db, user_id, refs)
        db.rollback()  # nothing open across R2 and the provider call
        if post is not None:
            written = prompt_writer.write(prompt, post, ["example" if r.example else "base" for r in refs])
            if written is not None:
                prompt = written.prompt
        images = [_references.read_jpeg(source) for source in sources]
        if aspect == MATCH:  # the first photo had no stored size: read it from its bytes
            aspect = model.resolve_match(*_references.size_of(images[0]))
            _set_aspect(db, generation_id, aspect)
        if guidance or written is not None:
            _set_sent_prompt(db, generation_id, prompt + guidance)
        if on_call is not None:
            on_call()
        if chosen is not None and chosen.ids:
            _stamp_picked(db, chosen.ids)
        image = generate.call_provider(
            prompt + guidance, model, aspect, images=[generate.data_uri(i) for i in images], resolution=resolution,
            examples=sum(1 for r in refs if r.example),
        )
        _track_spend(user_id, image.model or model.id, image.cost_usd, generation_id, provider=image.provider)
        cost_usd = _with_writer(image.cost_usd, written)
        if cost_usd is not None and chosen is not None and chosen.cost_usd is not None:
            cost_usd = Decimal(cost_usd) + chosen.cost_usd  # the pick's call, as the writer's
        jpeg = generate.to_jpeg(image.data)
        row = db.get(ImageGeneration, generation_id)
        if to_library:
            result_id = store.in_library(db, row, jpeg).id
        else:
            result_id = (store.in_chat(db, row, jpeg) if to_chat else store.on_post(db, row, jpeg)).id
    except generate.ImageFailure as failure:
        mark_failed(db, generation_id, failure.code)
        capture(distinct_id=user_id, event="ai_image_failed",
                properties={"model": model.id, "resolution": resolution, "error_code": failure.code, "references": len(refs),
                            "target": target, "source": source})
        return "failed"

    row = db.get(ImageGeneration, generation_id)
    try:
        charged = _charge(db, row, cost_usd)
    except Exception:  # noqa: BLE001 - the image is on the post: a lost charge
        # is a rounding error, an image the user is told failed is not
        # (charge_publish's rule).
        logger.error(
            "AI image: charge failed for %s", generation_id, exc_info=True,
            extra={"failure_kind": "ai_image_charge_failed"},
        )
        db.rollback()
        row = db.get(ImageGeneration, generation_id)
        charged = Decimal("0")
    # Drawn on a post of a chat's board: the same file is that chat's photo too.
    linked = post_chat.link(db, row) if not (to_library or to_chat) else None
    # Only a generation still running succeeds (a closed one keeps its error code and
    # its charge is rolled back): never ``succeeded`` beside ``error_code``.
    done = db.execute(
        update(ImageGeneration)
        .where(ImageGeneration.id == generation_id, ImageGeneration.status == "running")
        .values(status="succeeded", error_code=None, credits_charged=charged,
                provider_cost_usd=cost_usd, finished_at=_now(),
                **({"asset_id": result_id} if to_library
                   else {"chat_attachment_id": result_id} if to_chat else {"media_id": result_id}),
                **({"chat_attachment_id": linked} if linked is not None else {}))
    ).rowcount
    if not done:
        db.rollback()
        logger.error(
            "AI image: generation %s closed before its image was stored", generation_id,
            extra={"failure_kind": "ai_image_stale"},
        )
        return "failed"
    db.commit()
    # Carry provider facts to the chat's later placement event without changing its requested settings.
    output = {"actual_model": image.model, "actual_provider": image.provider,
              "output_width": jpeg.width, "output_height": jpeg.height,
              "output_mime_type": "image/jpeg", "output_format": "jpeg", "output_size_bytes": len(jpeg.data)}
    if tracking is not None:
        tracking.update(output)
    if model.subscription:
        logger.info("[CREDITS] subscription=%s image generation=%s model=%s drawn_by=%s aspect=%s references=%d "
                    "target=%s credits=0", model.subscription, generation_id, model.id, image.model, aspect,
                    len(refs), target)
    if charged > 0:
        from app.services.publish_credits import warn_after_publish_charge

        warn_after_publish_charge(db, db.get(User, user_id))
    if announce:
        capture_generated(db.get(ImageGeneration, generation_id), source=source, **output)
    return "succeeded"


def capture_generated(row: ImageGeneration, *, source: Optional[str], actual_model: Optional[str] = None, **extra) -> None:
    """``ai_image_generated`` for a succeeded generation: its model, shape, credits,
    photo count, path (``target``: post, chat or library) and ``source``, plus ``extra`` (the chat
    turn's ``placed`` / ``reason_code``); never its prompt. Its uuid and timestamp come
    from the row (id, ``finished_at``), so a second send of it collapses into the first.
    ``model`` / ``actual_model`` are the provider's model (unknown on older rescue paths);
    ``requested_model`` always retains the user's selection."""
    from app.services.analytics import capture, generation_output_properties, generation_surface

    if row.status != "succeeded":
        return
    target = "library" if row.to_library else "post" if row.post_id is not None else "chat"
    output = generation_output_properties(row)

    capture(
        distinct_id=row.user_id,
        event="ai_image_generated",
        properties={
            "generation_id": str(row.id),
            "model": actual_model, "actual_model": actual_model, "requested_model": row.model,
            "aspect": row.aspect, "credits": float(row.credits_charged or 0),
            "resolution": row.resolution,
            "references": len(row.references or []),
            "reference_photos": len(row.references or []),
            "reference_examples": sum(r.get("role") == "example" for r in row.references or []),
            "is_regeneration": row.replace_media_id is not None,
            "target": target, "source": source,
            "surface": generation_surface(source, target, chat=bool(row.session_id)),
            **output, **extra,
        },
        uuid=uuid.uuid5(row.id, "ai_image_generated"),
        timestamp=row.finished_at,
    )


def _stamp_picked(db: Session, skill_ids: list[str]) -> None:
    """The picked skills' ``last_used_at`` (``skills.mark_used``); a lost stamp never fails the image."""
    from app.services.skills import mark_used

    try:
        mark_used(db, skill_ids)
    except Exception:  # noqa: BLE001
        logger.error("[SKILLS] last_used_at not stamped for an image's picked skills", exc_info=True)
        db.rollback()


def _with_writer(cost_usd: Optional[Decimal], written) -> Optional[Decimal]:
    """The generation's cost: the image's, plus its prompt writer's call when both are known
    (an unread image cost stays unread: the shown price is charged, ``credits_for``)."""
    if cost_usd is None or written is None or written.cost_usd is None:
        return cost_usd
    return Decimal(cost_usd) + written.cost_usd


def _set_sent_prompt(db: Session, generation_id, text: str) -> None:
    """The text the image model gets beyond the fixed template, kept as it is sent."""
    db.execute(update(ImageGeneration).where(ImageGeneration.id == generation_id).values(sent_prompt=text))
    db.commit()


def _set_aspect(db: Session, generation_id, aspect: str) -> None:
    db.execute(update(ImageGeneration).where(ImageGeneration.id == generation_id).values(aspect=aspect))
    db.commit()


def _track_spend(
    user_id, model_id: str, cost_usd: Optional[Decimal], generation_id, *, provider: str = "openrouter",
) -> None:
    """``$ai_generation`` for the call (the LLM-spend signal, backend.md): the provider and
    model that drew it (``openai`` in the dev fallback, ``generate.ProviderImage``)."""
    from app.services.analytics import capture

    capture(
        distinct_id=user_id,
        event="$ai_generation",
        properties={
            "$ai_model": model_id,
            "$ai_provider": provider,
            **({"$ai_total_cost_usd": float(cost_usd)} if cost_usd is not None else {}),
            "$ai_is_error": False,
            "$ai_trace_id": str(generation_id),
            "agent_name": "ai_image",
        },
    )
