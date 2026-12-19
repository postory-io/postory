"""One record that came from the other side, put into this database.

The ids in ``content`` are already this side's (the copy translates them). A post goes through the
same steps as a composer save (``posts/update.py``), under the same locks, so a delivery about to
leave never reads half of it. ``check``: the cloud holds a copy to every rule a composer save meets;
a copy takes what its user's cloud account already holds as it is.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Iterable, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_label import PostLabel
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.skill import Skill
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.coded_http_error import CodedHTTPException
from app.services.posts.provenance import COPY_SOURCE

from .documents import FILE_SETTINGS, post_documents
from .journal import FOLDER, LABEL, MEDIA, POST, SKILL

#: ``posts.created_via`` and ``scheduled_posts.created_via`` of what came from the other side.
VIA = COPY_SOURCE

ID_TAKEN = "sync_id_taken"
FILE_MISSING = "sync_file_missing"


class Stale(Exception):
    """The record changed here since the other side last read it."""


def _refuse(code: str, message: str, status: int = 409):
    raise CodedHTTPException(status, message, code=code)


def write_label(db: Session, user: User, row_id: Optional[UUID], content: dict) -> UUID:
    from app.services import post_labels

    if row_id is None:
        same = post_labels.find_by_name(db, user.id, content["name"])
        if same is None:
            return post_labels.create_label(db, user.id, content["name"], content["color"]).id
        row_id = same.id
    return post_labels.update_label(db, user.id, row_id, name=content["name"], color=content["color"]).id


def write_folder(db: Session, user: User, row_id: Optional[UUID], content: dict) -> UUID:
    from pydantic import TypeAdapter, ValidationError
    from sqlalchemy import func

    from app.models.media_folder import MediaFolder
    from app.schemas.media_library import FolderName
    from app.services import media_library_folders as folders

    try:  # the name rules of the library's own folder routes
        content = {**content, "name": TypeAdapter(FolderName).validate_python(content["name"])}
    except ValidationError:
        _refuse("validation_failed", "A folder name is 1 to 100 characters.", 422)
    parent = UUID(content["parent"]) if content.get("parent") else None
    if row_id is None:
        same = db.query(MediaFolder.id).filter(
            MediaFolder.user_id == user.id, MediaFolder.parent_id.is_(None) if parent is None
            else MediaFolder.parent_id == parent, func.lower(MediaFolder.name) == content["name"].lower(),
        ).scalar()
        return same or folders.create_folder(db, user.id, parent, content["name"]).id
    return folders.rename_folder(db, user.id, row_id, content["name"]).id


def write_media(db: Session, user: User, row_id: UUID, content: dict) -> UUID:
    """The name, alt text, folder and keep of a file this side already holds."""
    from app.services import media_library as library
    from app.services.media_library_folders import move_assets

    asset = library.owned_asset(db, user.id, row_id, lock=True)
    if asset.file_name != content["name"]:
        library.rename_asset(db, user.id, row_id, content["name"])
    asset.alt_text = library.clean_alt(content.get("alt"))
    asset.keep_in_library = bool(content.get("keep", True))
    db.commit()
    folder = UUID(content["folder"]) if content.get("folder") else None
    if asset.folder_id != folder:
        move_assets(db, user.id, [row_id], folder)
    return row_id


def write_skill(db: Session, user: User, row_id: Optional[UUID], content: dict) -> UUID:
    from app.schemas.skill import CreateSkillRequest, UpdateSkillRequest
    from app.services import skills

    fields = {
        key: content[key] for key in
        ("name", "slug", "description", "instructions", "kind", "auto_apply", "always", "enabled")
    }
    fields["cover_asset_id"] = content.get("cover") or ""
    skill = db.query(Skill).filter(
        Skill.user_id == user.id, Skill.id == row_id if row_id else Skill.slug == fields["slug"]
    ).one_or_none()
    if skill is None:
        return skills.create_skill(db, user.id, CreateSkillRequest(**fields)).id
    if skill.is_default:
        fields.pop("slug")
    return skills.update_skill(db, user.id, skill.id, UpdateSkillRequest(**fields)).id


def delete(db: Session, user: User, kind: str, row_id: UUID) -> None:
    """Delete one record of the user's; one already gone, or never theirs, is done."""
    from app.services import media_library, media_library_folders, post_labels, posts, skills

    model, gone = {
        LABEL: (PostLabel, lambda: post_labels.delete_label(db, user.id, row_id)),
        FOLDER: (None, lambda: media_library_folders.delete_folder(db, user.id, row_id)),
        MEDIA: (MediaAsset, lambda: media_library.delete_asset(db, user.id, row_id, force=True)),
        SKILL: (Skill, lambda: skills.delete_skill(db, user.id, row_id)),
        POST: (Post, lambda: posts.delete_post(db, user, row_id)),
    }[kind]
    if model is None:
        from app.models.media_folder import MediaFolder as model
    row = db.query(model).filter(model.id == row_id, model.user_id == user.id).one_or_none()
    if row is None or (kind == MEDIA and row.deleted_at is not None) or (kind == SKILL and row.is_default):
        return
    gone()


def _place_files(db: Session, user: User, post: Post, parts: list[dict]) -> None:
    """The post's rows of ``parts``' files, under the ids both sides use; a file no part names goes."""
    from app.services.media import MAX_MEDIA_PER_THREAD_POST, RETENTION_DAYS
    from app.services.media_library import clean_alt
    from app.services.media_types import is_library_key
    from app.services.posts.parts import delete_r2_objects_after_commit

    wanted = {UUID(f["id"]): f for part in parts for f in part["files"]}
    if len(wanted) > MAX_MEDIA_PER_THREAD_POST:
        _refuse("too_many_media", f"Maximum {MAX_MEDIA_PER_THREAD_POST} media per post", 422)
    rows = {m.id: m for m in db.query(PostMedia).filter(
        (PostMedia.post_id == post.id) | PostMedia.id.in_(list(wanted))
    ).all()}
    if any(m.post_id != post.id for m in rows.values()):
        _refuse(ID_TAKEN, "Another record already has this id.")
    assets = {a.id: a for a in db.query(MediaAsset).filter(
        MediaAsset.id.in_([UUID(f["asset"]) for f in wanted.values() if f.get("asset")]),
        MediaAsset.user_id == user.id, MediaAsset.status == "uploaded", MediaAsset.deleted_at.is_(None),
    ).all()}
    dropped = []
    for row in rows.values():
        # A composer's file still on no part, or still uploading, is that composer's business.
        if row.id not in wanted and not row.unplaced and row.status != "pending":
            if row.r2_key and not is_library_key(row.r2_key):
                dropped.append(row.r2_key)
            db.delete(row)
    delete_r2_objects_after_commit(db, dropped)
    now = datetime.now(timezone.utc)
    for file_id, file in wanted.items():
        asset = assets.get(UUID(file["asset"])) if file.get("asset") else None
        row = rows.get(file_id)
        if asset is None:
            if row is None or row.status != "uploaded":
                _refuse(FILE_MISSING, "A file of this post is not in the media library.", 422)
        elif row is None or row.asset_id != asset.id:
            if row is None:
                row = PostMedia(id=file_id, post_id=post.id, user_id=user.id, unplaced=True, position=0)
                db.add(row)
            for name in ("r2_key", "public_url", "media_type", "mime_type", "file_size", "file_name",
                         "duration_seconds", "width", "height", "frame_rate"):
                setattr(row, name, getattr(asset, name))
            row.asset_id, row.status, row.uploaded_at = asset.id, "uploaded", now
            row.expires_at = now + timedelta(days=RETENTION_DAYS)
            asset.last_used_at = now
        row.alt_text = clean_alt(file.get("alt"))


def _place_parts(db: Session, user: User, post: Post, parts: list[dict]) -> None:
    from app.schemas.post import PartInput
    from app.services.posts.parts import apply_thread_parts

    ids = [UUID(part["id"]) for part in parts[1:]]
    known = dict(db.query(PostSegment.id, PostSegment.post_id).filter(PostSegment.id.in_(ids)).all()) if ids else {}
    if any(owner != post.id for owner in known.values()) or len(set(ids)) != len(ids):
        _refuse(ID_TAKEN, "Another record already has this id.")
    for index, segment_id in enumerate(ids):
        if segment_id not in known:
            db.add(PostSegment(id=segment_id, post_id=post.id, user_id=user.id, position=-1000 - index, content=""))
    db.flush()
    db.expire(post, ["segments", "media"])
    apply_thread_parts(db, post, [
        PartInput(
            id=ids[index - 1] if index else None, content=part["text"] or "",
            media_ids=[UUID(f["id"]) for f in part["files"]], delay_seconds=part.get("delay") if index else None,
        )
        for index, part in enumerate(parts)
    ], user.id)


def _settings(db: Session, user: User, post: Post, content: dict, unseen: set[str], check: bool) -> dict:
    """The per-account settings: what came for the accounts this side has, and, untouched, those of the
    accounts the other side does not see (``unseen``) or a Disconnect kept."""
    from app.services import post_variants as variants
    from app.services.post_plan import COMMENT_OVERRIDE_KEY

    named = {str(key): dict(entry) for key, entry in content["settings"].items() if str(key) not in unseen}
    platforms = {
        str(row_id): platform for row_id, platform in db.query(SocialConnection.id, SocialConnection.platform).filter(
            SocialConnection.user_id == user.id, SocialConnection.id.in_([UUID(key) for key in named])
        )
    } if named else {}
    settings = {
        str(key): dict(entry) for key, entry in (post.per_connection_settings or {}).items()
        if isinstance(entry, dict) and (str(key) in unseen or variants.is_kept_entry(entry))
    }
    files = {UUID(e[k]) for e in named.values() for k in FILE_SETTINGS if isinstance(e.get(k), str) and e[k]}
    owned = {str(i) for (i,) in db.query(MediaAsset.id).filter(
        MediaAsset.id.in_(files), MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None))} if files else set()
    texts = [part["text"] or "" for part in content["parts"]]
    for key, entry in named.items():
        if key not in platforms:
            continue
        for name in FILE_SETTINGS:
            if entry.get(name) and entry[name] not in owned:
                entry.pop(name)
        if not check:
            settings[key] = entry
            continue
        settings = variants.merge_platform_settings(
            settings, {key: {k: v for k, v in entry.items() if k in variants.PLATFORM_SETTING_KEYS}}, platforms=platforms,
        )
        settings = variants.merge_content_overrides(
            settings, {key: entry.get(variants.CONTENT_OVERRIDE_KEY)}, canonical_content=texts[0], platforms=platforms,
        )
        if entry.get(variants.PARTS_OVERRIDE_KEY):
            try:
                settings = variants.merge_parts_overrides(
                    settings, {key: entry[variants.PARTS_OVERRIDE_KEY]}, canonical_parts=texts)
            except ValueError as exc:
                _refuse("validation_failed", str(exc), 422)
        settings = variants.merge_comment_overrides(
            settings, {key: entry.get(COMMENT_OVERRIDE_KEY)}, canonical_comment=content.get("comment"),
        )
        if entry.get(variants.TARGET_KEY) is True:
            settings[key] = {**settings.get(key, {}), variants.TARGET_KEY: True}
    return settings


def _main_account(db: Session, user: User, post: Post, content: dict, unseen: set[str], settings: dict) -> None:
    from app.services.post_variants import TARGET_KEY

    wanted = content["account"]
    had = str(post.social_connection_id) if post.social_connection_id else None
    if wanted and db.query(SocialConnection.id).filter(
        SocialConnection.id == UUID(wanted), SocialConnection.user_id == user.id
    ).scalar() is None:
        wanted = None
    if wanted is None and had in unseen:
        return  # the other side does not see this post's main account
    post.social_connection_id = UUID(wanted) if wanted else None
    if wanted:
        post.main_account_gone = False
        settings.get(wanted, {}).pop(TARGET_KEY, None)
        if had in unseen and had != wanted:
            settings[had] = {**settings.get(had, {}), TARGET_KEY: True}
    for name in ("topic_tag", "community_id"):
        setattr(post, name, content.get(name))
    post.share_with_followers = bool(content.get("share_with_followers", True))
    post.is_ghost = bool(content.get("is_ghost"))


def _comment_and_plug(user: User, post: Post, content: dict, check: bool, grant_id) -> None:
    from app.services.plugs.config import apply_plug_fields

    post.first_comment = (content.get("comment") or "").strip() or None
    post.first_comment_delay_seconds = content.get("comment_delay")
    plug = content.get("plug") or {}
    values = {
        "plug_min_likes": plug.get("likes"), "plug_window_minutes": plug.get("window"),
        "plug_reply": plug.get("reply"), "plug_repost": bool(plug.get("repost")),
    }
    if check:
        apply_plug_fields(post, SimpleNamespace(model_fields_set=set(values), **values), user=user, grant_id=grant_id)
        return
    for name, value in values.items():
        setattr(post, name, value)


def _valid(content: dict) -> None:
    """The request rules of a composer save (sizes, storable text, delays)."""
    from pydantic import ValidationError

    from app.schemas.post import UpdatePostRequest

    plug = content.get("plug") or {}
    try:
        UpdatePostRequest(
            content=content["parts"][0]["text"],
            parts=[{"content": p["text"] or "", "delay_seconds": p.get("delay")} for p in content["parts"]],
            topic_tag=content.get("topic_tag"), community_id=content.get("community_id"),
            first_comment=content.get("comment"), first_comment_delay_seconds=content.get("comment_delay"),
            plug_min_likes=plug.get("likes"), plug_window_minutes=plug.get("window"), plug_reply=plug.get("reply"),
            plug_repost=bool(plug.get("repost")),
        )
    except ValidationError as exc:
        _refuse("validation_failed", str(exc.errors()[0]["msg"]), 422)


def write_post(
    db: Session, user: User, post_id: UUID, content: dict, *, unseen: Iterable = (), base_rev: Optional[str] = None,
    check: bool, grant_id: Optional[UUID] = None,
) -> None:
    """Make the post ``post_id`` hold ``content``, creating it when there is none. Commits.

    ``grant_id``: the key of the copy that sent it. Its deliveries stay that copy's, with the copy their
    user approved: the copy says what became of that approval with the delivery itself
    (``cloud_link.deliveries.state``), so an edit of the text here is no owner's rearm.

    ``base_rev``: what the other side last saw here; :class:`Stale` when this side holds something else.
    ``unseen``: accounts of this side the other one does not have; what the post says of them stays.
    """
    from app.services.access import require_write_access
    from app.services.plugs.config import check_plug
    from app.services.post_labels import MAX_LABELS_PER_POST, _forget, _replace_links
    from app.services.posts.archive import archive_post, return_to_draft
    from app.services.posts.capabilities import check_multipart_targets
    from app.services.posts.comment import check_comment_limits
    from app.services.posts.crud import get_post
    from app.services.posts.guards import refuse_if_mid_publish
    from app.services.posts.update import refuse_undeliverable_schedule
    from app.services.publish.copy_edit import capture, reconcile

    unseen = {str(value) for value in unseen}
    if check:
        _valid(content)
    owner = db.query(Post.user_id, Post.status).filter(Post.id == post_id).one_or_none()
    if owner is not None and (owner[0] != user.id or owner[1] == "session_shadow"):
        _refuse(ID_TAKEN, "Another record already has this id.")
    archived, copies = False, {}
    if owner is None:
        post = Post(id=post_id, user_id=user.id, content="", status="draft", created_via=VIA,
                    per_connection_settings={})
        db.add(post)
        db.flush()
    else:
        post, _connection = get_post(db, user, post_id, for_update=True)
        was = post_documents(db, user.id, [post_id]).get(post_id)
        if was is None or (base_rev is not None and was["rev"] != base_rev):
            raise Stale()
        archived = was["content"]["archived"]
        if check and post.status != "draft":
            require_write_access(user)
        refuse_if_mid_publish(db, [post.id], user.id)
        copies = capture(db, post, user.id)

    _place_files(db, user, post, content["parts"])
    _place_parts(db, user, post, content["parts"])
    settings = _settings(db, user, post, content, unseen, check)
    _main_account(db, user, post, content, unseen, settings)
    post.per_connection_settings = settings
    _comment_and_plug(user, post, content, check, grant_id)
    if content.get("day"):
        post.event_date = datetime.fromisoformat(content["day"])
    post.updated_at = datetime.utcnow()

    labels = [i for (i,) in db.query(PostLabel.id).filter(
        PostLabel.user_id == user.id, PostLabel.id.in_([UUID(value) for value in content["labels"]]))]
    _replace_links(db, post.id, labels[:MAX_LABELS_PER_POST])
    _forget(db)
    if check:
        check_multipart_targets(db, post, user.id, len(content["parts"]))
        check_comment_limits(db, post, user.id)
        check_plug(db, post, user.id)
        refuse_undeliverable_schedule(db, post, user.id)
    reconcile(db, post, user.id, copies, owner_edit=grant_id is None)
    db.commit()

    if content["archived"] and not archived and post.status != "archived":
        archive_post(db, user, post)
    elif archived and not content["archived"]:
        post, _connection = get_post(db, user, post_id, for_update=True)
        return_to_draft(db, user, post)


WRITERS = {LABEL: write_label, FOLDER: write_folder, MEDIA: write_media, SKILL: write_skill}
