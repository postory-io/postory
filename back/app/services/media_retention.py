"""Gallery cleanup by three periods the user sets (Media settings).

- **Post files on drafts** (``drafts``): a file that came with a post or chat
  (``keep_in_library`` false) and sits on drafts goes ``drafts`` days after
  those drafts were last edited (a file attached counts as an edit), counted
  from no earlier than the period's start (``User.media_draft_retention_from``).
  A draft archived by hand and never sent counts as a draft: the Archive
  promises it can be restored (``_restorable``).
- **Post files nothing holds** (``published``): such a file on no draft — its
  post published, failed or deleted, or a chat's — goes
  ``published`` days after its last use.
- **Library files** (``library``): a file the user put in the library goes
  ``library`` days after its last use (its upload, or the last day a post
  used it), once no draft holds it.

A scheduled or Studio post, a running repeat, a send in progress, an
element, a skill (its cover) and an image on a background (its original and its background) hold their files under every period (``_held``); 0 is never. A post that loses a
file keeps a placeholder (``PostMedia.removed_reason`` "retention"). One SQL expression,
``_deletes_at``, gives each file's date: the sweep (``eligible``), the date
the gallery and MCP show (``auto_delete_dates``) and the impact preview all
read it, so what the user sees is what the sweep does. ``stamp_held`` keeps a
held file's last use at the last day something held it.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import DateTime, and_, case, cast, false, func, null, or_, select, text, update
from sqlalchemy.orm import Session

from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.user import User
from app.services import media_library as library, plan_limits
from app.services.backdrops.files import held_by_backdrop
from app.services.element_files import elements_using, held_by_element
from app.services.post_status import ever_delivered_clause
from app.services.skill_covers import held_by_skill, skills_using
from app.services.sync.journal import sweeping

#: A held file's last use is re-stamped once it is this old, so the day its
#: draft, schedule, repeat or send lets it go is at most this far behind.
HELD_STAMP_EVERY = timedelta(days=1)

_STAMP = DateTime(timezone=True)
_NEVER = cast(null(), _STAMP)


@dataclass(frozen=True)
class Periods:
    """A user's three auto-delete periods in days (0 is never), and when the
    drafts period began: a draft's clock never starts before it."""

    drafts: int = 0
    published: int = 0
    library: int = 0
    drafts_from: datetime | None = None

    @classmethod
    def of(cls, user: User, **days: int) -> "Periods":
        """The user's periods, or only the ``days`` given (a preview)."""
        chosen = days or {kind: getattr(user, column) for kind, column in _COLUMNS.items()}
        return cls(drafts_from=user.media_draft_retention_from, **chosen)

    def any(self) -> bool:
        return bool(self.drafts or self.published or self.library)

    def days(self) -> dict[str, int]:
        return {kind: getattr(self, kind) for kind in _COLUMNS}


#: Each period's ``User`` column.
_COLUMNS = {"drafts": "media_draft_retention_days", "published": "media_published_retention_days",
            "library": "media_library_retention_days"}


def save(user: User, **days: int) -> Periods:
    """Set the periods given (the caller locks the library and commits)."""
    for kind, value in days.items():
        setattr(user, _COLUMNS[kind], value)
    return Periods.of(user)


def _held(now: datetime):
    """SQL, per ``MediaAsset`` row: a scheduled or Studio post, a running repeat, a
    send still in progress, an element, a skill's cover or an image put on a background holds the file
    under every period."""
    protected_posts = select(Post.id).where(or_(
        Post.status.in_(["scheduled", "session_shadow"]),
        Post.repeat_interval.is_not(None) & (Post.repeat_until.is_(None) | (Post.repeat_until > now)),
    ))
    scheduled = select(ScheduledPost.post_id).where(
        ScheduledPost.status.notin_(["published", "cancelled", "skipped"]),
    )
    direct = select(PublishTask.post_id).where(PublishTask.status.notin_(["success", "failed"]))
    on_post = select(PostMedia.id).where(
        PostMedia.asset_id == MediaAsset.id, PostMedia.status == "uploaded",
        or_(PostMedia.post_id.in_(protected_posts), PostMedia.post_id.in_(scheduled),
            PostMedia.post_id.in_(direct)),
    ).correlate(MediaAsset).exists()
    return or_(on_post, held_by_element(), held_by_skill(), held_by_backdrop())


def _restorable():
    """SQL, per ``Post`` row: archived by hand, no part of it ever out and no
    Publish now tried (a failed one is the published period's)."""
    tried = select(PublishTask.id).where(PublishTask.post_id == Post.id).correlate(Post).exists()
    return and_(Post.status == "archived", ~ever_delivered_clause(), ~tried)


def _draft_edited():
    """SQL, per ``MediaAsset`` row: the last edit of the drafts holding the
    file (attaching it counts; an archived draft is one), NULL when none does."""
    return select(func.max(func.greatest(Post.updated_at, PostMedia.created_at, type_=_STAMP))).select_from(
        PostMedia,
    ).join(Post, Post.id == PostMedia.post_id).where(
        PostMedia.asset_id == MediaAsset.id, PostMedia.status == "uploaded",
        or_(Post.status == "draft", _restorable()),
    ).correlate(MediaAsset).scalar_subquery()


def _last_use():
    """SQL, per ``MediaAsset`` row: its last use — its own stamp, or the last
    time a chat sent it when that is later."""
    sent = select(func.max(func.coalesce(ChatAttachment.sent_at, ChatAttachment.created_at))).where(
        ChatAttachment.source_asset_id == MediaAsset.id, ChatAttachment.status == "uploaded",
    ).correlate(MediaAsset).scalar_subquery()
    # GREATEST skips NULL: a file no chat sent keeps its own stamp.
    return func.greatest(func.coalesce(MediaAsset.last_used_at, MediaAsset.created_at), sent, type_=_STAMP)


def _deletes_at(periods: Periods, now: datetime):
    """SQL, per ``MediaAsset`` row: when the cleanup deletes the file under
    ``periods``, NULL when it will not now."""
    def after(start, days: int):
        return start + timedelta(days=days) if days else _NEVER

    draft = _draft_edited()
    # The drafts clock starts no earlier than the period itself (no draft lost a file the day it began).
    draft_clock = func.greatest(draft, periods.drafts_from, type_=_STAMP) if periods.drafts_from else draft
    return case(
        (_held(now), _NEVER),
        # A draft holds a library file: the drafts period is only for files that came with a post.
        (MediaAsset.keep_in_library.is_(True),
         case((draft.is_not(None), _NEVER), else_=after(_last_use(), periods.library))),
        (draft.is_not(None), after(draft_clock, periods.drafts)),
        else_=after(_last_use(), periods.published),
    )


def eligible(db: Session, user: User, now: datetime, periods: Periods | None = None):
    """The user's files the cleanup deletes at ``now``, under their periods
    or the ``periods`` given (a preview)."""
    periods = periods or Periods.of(user)
    query = library._live(db, user.id)
    return query.filter(_deletes_at(periods, now) <= now) if periods.any() else query.filter(false())


def auto_delete_dates(db: Session, user: User, asset_ids: list[UUID], now: datetime | None = None) -> dict[UUID, datetime]:
    """When the sweep will delete each of these files, for those it will: a
    held file, or one whose period is never, has no date. One query for a page."""
    periods = Periods.of(user)
    if not periods.any() or not asset_ids:
        return {}
    now = now or datetime.now(timezone.utc)
    rows = db.query(MediaAsset.id, _deletes_at(periods, now)).filter(MediaAsset.id.in_(asset_ids)).all()
    return {asset_id: when for asset_id, when in rows if when is not None}


def set_kept(asset: MediaAsset, keep: bool) -> None:
    """Move a file into the library (the library period) or back among the
    post files (the drafts and published periods); a move counts as a use, so
    its full period starts now. The caller commits."""
    if asset.keep_in_library != keep:
        asset.last_used_at = datetime.now(timezone.utc)
    asset.keep_in_library = keep


def stamp_held(db: Session, now: datetime) -> int:
    """Stamp ``now`` as the last use of every live file a draft, schedule,
    repeat, send, element or skill still holds, once a day: a file's last use is then the last
    day something held it, whichever way that let it go (a deleted draft, a
    removed attachment, a finished repeat). Commits."""
    result = db.execute(
        update(MediaAsset).where(
            MediaAsset.deleted_at.is_(None), MediaAsset.status == "uploaded",
            func.coalesce(MediaAsset.last_used_at, MediaAsset.created_at) < now - HELD_STAMP_EVERY,
            or_(_held(now), _draft_edited().is_not(None)),
        ).values(last_used_at=now).execution_options(synchronize_session=False)
    )
    db.commit()
    return result.rowcount or 0


def _chat_titles(db: Session, user_id, session_ids: list[str]) -> dict[str, str]:
    """Each chat's title ("" while it has none: the reader names it in the
    user's language). ADK owns the ``sessions`` table; a database that never
    served a chat has none."""
    if not session_ids or not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        return {}
    from app.services.adk_session import APP_NAME

    rows = db.execute(text(
        "SELECT id, COALESCE(state->>'session_name', '') FROM sessions "
        "WHERE app_name = :app AND user_id = :user AND id = ANY(:ids)"
    ), {"app": APP_NAME, "user": str(user_id), "ids": session_ids}).all()
    return {session_id: title for session_id, title in rows}


def impact(db: Session, user_id, assets) -> dict:
    ids = [a.id for a in assets]
    posts = db.query(Post.id, Post.content).join(PostMedia, PostMedia.post_id == Post.id).filter(
        Post.user_id == user_id, Post.status != "session_shadow",
        PostMedia.asset_id.in_(ids), PostMedia.status == "uploaded",
    ).distinct().order_by(Post.id).all()
    chats = [session for (session,) in db.query(ChatAttachment.session_id).filter(
        ChatAttachment.user_id == user_id, ChatAttachment.source_asset_id.in_(ids),
        ChatAttachment.session_id.is_not(None), ChatAttachment.status == "uploaded",
    ).distinct().order_by(ChatAttachment.session_id).all()]
    titles = _chat_titles(db, user_id, chats)
    items = {item["id"]: item for used in elements_using(db, ids).values() for item in used}
    skills = {skill["id"]: skill for used in skills_using(db, ids).values() for skill in used}
    return {"bytes": sum(a.file_size for a in assets), "files": len(assets),
            "posts": [{"id": str(post_id), "title": (content or "")[:96]} for post_id, content in posts],
            "chats": [{"id": session, "title": titles.get(session, "")} for session in chats],
            "elements": list(items.values()), "skills": list(skills.values())}


def preview(db: Session, user: User, kind: str, days: int) -> dict:
    """What setting one period to ``days`` deletes now (that period alone)."""
    files = eligible(db, user, datetime.now(timezone.utc), Periods.of(user, **{kind: days})).all() if days else []
    return impact(db, user.id, files)


def sweep_gallery(db: Session, now: datetime) -> int:
    stamp_held(db, now)
    users = db.query(User.id).join(MediaAsset, User.id == MediaAsset.user_id).filter(
        or_(User.media_draft_retention_days > 0, User.media_published_retention_days > 0,
            User.media_library_retention_days > 0),
        MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None),
    ).distinct().all()
    removed = 0
    for (owner_id,) in users:
        library._lock_library(db, owner_id)
        user = db.get(User, owner_id, populate_existing=True)
        if user is None or not Periods.of(user).any():
            db.commit()
            continue
        limit = plan_limits.library_bytes_limit(db, user)
        if limit is not None and plan_limits.library_used(db, user.id)[1] > limit:
            db.commit()  # the paid/migration grace period owns over-quota cleanup
            continue
        ids = [asset.id for asset in eligible(db, user, now)
               .order_by(MediaAsset.created_at, MediaAsset.id).limit(library.BULK_DELETE_MAX)]
        if ids:
            sweeping(db)
            result = library.delete_assets(db, owner_id, ids, force=True, reason="retention")
            removed += len(result["deleted"])
        else:
            db.commit()
    return removed
