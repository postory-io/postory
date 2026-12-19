"""Sets: a user's saved starting points for a new post.

The one engine every surface calls — the web routes (``api/routes/post_sets.py``),
MCP (``mcp/set_ops.py``, ``create_draft set``), the API v1 (through MCP's ops)
and the chat.

* **Made from a saved draft** (:func:`save_from_post`): :func:`snapshot` takes
  an explicit allowlist — the draft's accounts in their order
  (``post_variants.draft_target_ids``), each account's reusable post settings
  (never media: a YouTube thumbnail stays out; never a field the creator picks
  per delivery), the shared text as plain parts, the first comment and its
  wait, labels and Auto-plug. Per-account texts and comments, kept entries and
  target marks stay out. A new field joins a Set by a line here.
* **Made or changed from its fields**, with no post: ``post_set_edit.save``.
* **Used to start a draft** (:func:`resolve`): the Set's accounts still
  connected, in order (the first still connected leads), the disconnected ones
  in ``dropped_accounts``; none left is ``set_accounts_gone`` — never the
  default account. Each surface merges the Set into its own raw input by
  presence (what the call sent wins) before its own checks run, and saves
  through its normal create path in one commit.

A refusal is a ``CodedHTTPException``: its ``code`` is what every surface
branches on, never the sentence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_set import MAX_SET_ACCOUNTS, MAX_SET_NAME_CHARS, MAX_SETS_PER_USER, PostSet
from app.models.social_connection import SocialConnection
from app.schemas.post_set import PostSetContent, SetAccount, SetPlug
from app.services.coded_http_error import CodedHTTPException

#: No Set of the user's has this id or name.
SET_NOT_FOUND = "set_not_found"
#: The name is blank or longer than ``MAX_SET_NAME_CHARS``; fields: ``max``.
SET_NAME_INVALID = "set_name_invalid"
#: Another of the user's Sets has this name (case-insensitive); fields: ``set_id``.
SET_NAME_TAKEN = "set_name_taken"
#: The user has ``MAX_SETS_PER_USER`` Sets; fields: ``limit``.
SET_LIMIT_REACHED = "set_limit_reached"
#: The draft has more accounts than a Set holds; fields: ``limit``, ``accounts``.
SET_TOO_MANY_ACCOUNTS = "set_too_many_accounts"
#: The draft has no account to save.
SET_NO_ACCOUNTS = "set_no_accounts"
#: Every account of the Set was disconnected; fields: ``set_id``, ``dropped_accounts``.
SET_ACCOUNTS_GONE = "set_accounts_gone"
#: The stored content is not a version this code reads.
SET_UNREADABLE = "set_unreadable"
#: ``skipped`` entry: the Set's Auto-plug was not applied (scope, grant or plan).
SKIPPED_AUTO_PLUG = "auto_plug"
#: ``skipped``: the Set's first comment, when none of the accounts left takes one.
SKIPPED_FIRST_COMMENT = "first_comment"
#: None of the accounts left takes a thread: its parts are joined into one post.
SKIPPED_THREAD = "thread"
#: ``skipped``: the Set's labels, on an account in view mode (no plan).
SKIPPED_LABELS = "labels"

#: A schema widget whose value is a library file's id: never in a Set.
_MEDIA_WIDGETS = frozenset({"cover"})


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #
def content_of(row: PostSet) -> PostSetContent:
    try:
        return PostSetContent.model_validate(row.content)
    except ValidationError:
        raise CodedHTTPException(
            409, "This set was saved by a newer version of Postory.", code=SET_UNREADABLE,
            fields={"set_id": str(row.id)},
        ) from None


def list_sets(db: Session, user_id) -> list[PostSet]:
    return (
        db.query(PostSet)
        .filter(PostSet.user_id == user_id)
        .order_by(func.lower(PostSet.name), PostSet.id)
        .all()
    )


def _not_found() -> None:
    raise CodedHTTPException(404, "Set not found.", code=SET_NOT_FOUND)


def get_set(db: Session, user_id, set_id) -> PostSet:
    """The user's Set, or 404 — another user's Set is not found, never forbidden."""
    row = db.query(PostSet).filter(PostSet.id == set_id, PostSet.user_id == user_id).one_or_none()
    if row is None:
        _not_found()
    return row


def find_by_name(db: Session, user_id, name: str) -> Optional[PostSet]:
    return (
        db.query(PostSet)
        .filter(PostSet.user_id == user_id, func.lower(PostSet.name) == name.strip().lower())
        .one_or_none()
    )


def find(db: Session, user_id, ref: str) -> PostSet:
    """A Set by its id or its name (case-insensitive), or 404."""
    text = (ref or "").strip()
    try:
        return get_set(db, user_id, UUID(text))
    except ValueError:
        pass
    except HTTPException:
        pass
    row = find_by_name(db, user_id, text) if text else None
    if row is None:
        _not_found()
    return row


def connections(db: Session, user_id, ids) -> dict[str, SocialConnection]:
    """The user's own channels among ``ids``; one paused until paid for is not
    there, so a Set is used without it."""
    from app.services.plan_limits import paused_connection_ids

    paused = {str(key) for key in paused_connection_ids(db, user_id)}
    ids = [key for key in dict.fromkeys(ids) if str(key) not in paused]
    if not ids:
        return {}
    rows = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user_id, SocialConnection.id.in_(ids))
        .all()
    )
    return {str(row.id): row for row in rows}


def describe(db: Session, user_id, row: PostSet) -> dict:
    """The answer shape (``schemas.post_set.PostSetResponse``): each account
    with ``connected`` (False: disconnected, dropped when the Set is used)."""
    content = content_of(row)
    live = connections(db, user_id, [acc.connection_id for acc in content.accounts])
    return {
        "id": row.id,
        "name": row.name,
        "accounts": [
            {
                "connection_id": acc.connection_id,
                "platform": acc.platform,
                "handle": (live[str(acc.connection_id)].platform_username
                           if str(acc.connection_id) in live else acc.handle),
                "display_name": getattr(live.get(str(acc.connection_id)), "platform_display_name", None),
                "avatar_url": getattr(live.get(str(acc.connection_id)), "platform_avatar_url", None),
                "connected": str(acc.connection_id) in live,
                "settings": acc.settings,
            }
            for acc in content.accounts
        ],
        "parts": content.parts,
        "first_comment": content.first_comment,
        "first_comment_delay_seconds": content.first_comment_delay_seconds,
        "labels": content.labels,
        "plug": content.plug.model_dump() if content.plug else None,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
def _account_settings(post: Post, conn: SocialConnection) -> dict[str, Any]:
    """``conn``'s reusable settings on ``post``: those off their network's
    defaults (``post_plan.network_settings_for``, ``post_type`` whenever set),
    the topic tag, community, ghost and share-with-followers; never a media
    reference or a field the creator picks per delivery."""
    from app.services.networks.registry import PROVIDERS
    from app.services.post_plan import network_settings_for
    from app.services.post_variants import effective_connection_settings

    provider = PROVIDERS.get(conn.platform or "")
    if provider is None:
        return {}
    keys = provider.setting_keys()
    out = dict(network_settings_for(post, conn))
    legacy = effective_connection_settings(post, conn.id)
    for key in ("topic_tag", "community_id"):
        if key in keys and legacy[key]:
            out[key] = legacy[key]
    if "is_ghost" in keys and legacy["is_ghost"]:
        out["is_ghost"] = True
    if "share_with_followers" in keys and not legacy["share_with_followers"]:
        out["share_with_followers"] = False
    properties = provider.settings_schema().get("properties") or {}
    left_out = set(provider.creator_preview_keys()) | {
        name for name, spec in properties.items() if (spec or {}).get("x-postory-widget") in _MEDIA_WIDGETS
    }
    return {key: value for key, value in out.items() if key not in left_out}


def snapshot(db: Session, user_id, post: Post) -> PostSetContent:
    """The Set ``post`` makes (the module docstring's allowlist)."""
    from app.services.post_labels import labels_of
    from app.services.post_variants import canonical_post_parts, draft_target_ids

    settings = post.per_connection_settings or {}
    candidates = [post.social_connection_id, *settings.keys()]
    live = connections(db, user_id, [c for c in candidates if c is not None])
    ids = draft_target_ids(post, live)
    if not ids:
        raise CodedHTTPException(
            422, "Pick at least one account for the post before saving it as a set.", code=SET_NO_ACCOUNTS
        )
    if len(ids) > MAX_SET_ACCOUNTS:
        raise CodedHTTPException(
            422,
            f"A set holds at most {MAX_SET_ACCOUNTS} accounts; this post has {len(ids)}.",
            code=SET_TOO_MANY_ACCOUNTS,
            fields={"limit": MAX_SET_ACCOUNTS, "accounts": len(ids)},
        )
    accounts = [
        SetAccount(
            connection_id=live[cid].id,
            platform=live[cid].platform,
            handle=live[cid].platform_username,
            settings=_account_settings(post, live[cid]),
        )
        for cid in ids
    ]
    parts = canonical_post_parts(post)
    if not any(part.strip() for part in parts):
        parts = []
    plug = None
    if post.plug_min_likes is not None:
        plug = SetPlug(
            plug_min_likes=post.plug_min_likes,
            plug_window_minutes=post.plug_window_minutes,
            plug_reply=post.plug_reply,
            plug_repost=bool(post.plug_repost),
        )
    comment = (post.first_comment or "").strip() or None
    return PostSetContent(
        accounts=accounts,
        parts=parts,
        first_comment=post.first_comment if comment else None,
        first_comment_delay_seconds=post.first_comment_delay_seconds if comment else None,
        labels=[label.name for label in labels_of(db, [post.id])[post.id]],
        plug=plug,
    )


# --------------------------------------------------------------------------- #
# Writes
# --------------------------------------------------------------------------- #
def clean_name(raw: Optional[str]) -> str:
    name = " ".join((raw or "").split())
    if not name or len(name) > MAX_SET_NAME_CHARS:
        raise CodedHTTPException(
            422, f"A set name is 1 to {MAX_SET_NAME_CHARS} characters.", code=SET_NAME_INVALID,
            fields={"max": MAX_SET_NAME_CHARS},
        )
    return name


def _refuse_taken(other: Optional[PostSet]) -> None:
    raise CodedHTTPException(
        409,
        "You already have a set with this name. Replace it, or pick another name.",
        code=SET_NAME_TAKEN,
        fields={"set_id": str(other.id)} if other is not None else None,
    )


def _owned_post(db: Session, user_id, post_id) -> Post:
    post = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user_id, Post.status != "session_shadow")
        .one_or_none()
    )
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


def save_from_post(
    db: Session, user, post_id, name: str, *, replace: bool = False, surface: str = "web"
) -> PostSet:
    """Save ``post_id`` as the Set ``name``: a new Set, or — ``replace`` — the
    content of the user's Set of that name. Commits."""
    name = clean_name(name)
    post = _owned_post(db, user.id, post_id)
    return store(db, user.id, name, snapshot(db, user.id, post), replace=replace, surface=surface)


def store(
    db: Session, user_id, name: Optional[str], content: PostSetContent, *, row: Optional[PostSet] = None,
    replace: bool = False, surface: str = "web",
) -> PostSet:
    """``content`` kept as ``row`` (``name``: renamed too), else as a new Set ``name``, else — ``replace`` — as the
    user's Set of that name. Commits."""
    if row is None or name is not None:
        name = clean_name(name)
        other = find_by_name(db, user_id, name)
        if row is None and replace:
            row = other
        if other is not None and (row is None or other.id != row.id):
            _refuse_taken(other)
    values = content.model_dump(mode="json")
    replaced = row is not None
    if row is None and db.query(PostSet.id).filter(PostSet.user_id == user_id).count() >= MAX_SETS_PER_USER:
        raise CodedHTTPException(
            409, f"You have {MAX_SETS_PER_USER} sets, the most allowed. Delete one to save another.",
            code=SET_LIMIT_REACHED, fields={"limit": MAX_SETS_PER_USER},
        )
    try:
        with db.begin_nested():
            if row is None:
                row = PostSet(user_id=user_id, name=name, content=values)
                db.add(row)
            else:
                row.content = values
                row.name = name if name is not None else row.name
                row.updated_at = func.now()
            db.flush()
    except IntegrityError:  # the same name, saved at the same moment
        _refuse_taken(find_by_name(db, user_id, name or ""))
    db.commit()
    db.refresh(row)
    _capture(user_id, "post_set_saved", row, surface, replaced=replaced)
    return row


def rename(db: Session, user_id, set_id, name: str) -> PostSet:
    row = get_set(db, user_id, set_id)
    name = clean_name(name)
    other = find_by_name(db, user_id, name)
    if other is not None and other.id != row.id:
        _refuse_taken(other)
    row.name = name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        _refuse_taken(find_by_name(db, user_id, name))
    db.refresh(row)
    return row


def delete(db: Session, user_id, set_id) -> None:
    db.delete(get_set(db, user_id, set_id))
    db.commit()


# --------------------------------------------------------------------------- #
# Use
# --------------------------------------------------------------------------- #
@dataclass
class Resolved:
    """A Set as one use of it sees it: its still-connected accounts in order
    (the first leads), the disconnected ones, its content."""

    row: PostSet
    content: PostSetContent
    accounts: list[SocialConnection]
    dropped: list[dict] = field(default_factory=list)

    @property
    def settings(self) -> dict[str, dict]:
        """Each still-connected account's settings, by its id (str)."""
        live = {str(conn.id) for conn in self.accounts}
        return {
            str(acc.connection_id): dict(acc.settings)
            for acc in self.content.accounts
            if str(acc.connection_id) in live and acc.settings
        }

    def plug_fields(self) -> dict:
        return self.content.plug.model_dump() if self.content.plug else {}


def resolve(db: Session, user_id, row: PostSet) -> Resolved:
    content = content_of(row)
    live = connections(db, user_id, [acc.connection_id for acc in content.accounts])
    accounts, dropped = [], []
    for acc in content.accounts:
        conn = live.get(str(acc.connection_id))
        if conn is not None:
            accounts.append(conn)
        else:
            dropped.append(
                {"connection_id": str(acc.connection_id), "platform": acc.platform, "handle": acc.handle}
            )
    if not accounts:
        raise CodedHTTPException(
            422,
            f"Every account of the set “{row.name}” was disconnected. Reconnect one, or save the set again.",
            code=SET_ACCOUNTS_GONE,
            fields={"set_id": str(row.id), "dropped_accounts": dropped},
        )
    return Resolved(row=row, content=content, accounts=accounts, dropped=dropped)


def _has_plan(user) -> bool:
    from app.services.access import SubscriptionRequired, require_write_access

    try:
        require_write_access(user)
    except SubscriptionRequired:
        return False
    return True


def plug_allowed(user) -> bool:
    """Whether ``user``'s plan has Auto-plug (a Set's plug is skipped, not refused)."""
    from app.plans import FEATURE_AUTO_PLUGS
    from app.services.plan_limits.limits import has_feature

    return bool(has_feature(user, FEATURE_AUTO_PLUGS))


def takes_comment(accounts) -> bool:
    """Whether any of ``accounts`` takes a first comment."""
    return _any_takes(accounts, "first_comment")


def takes_plug(accounts, plug: dict) -> bool:
    """Whether ``accounts`` take every action of the Auto-plug (``plugs/config.check_plug``)."""
    from app.services.plugs.config import REPLY, REPOST

    wanted = [(REPLY, (plug.get("plug_reply") or "").strip()), (REPOST, plug.get("plug_repost"))]
    return all(_any_takes(accounts, name) for name, on in wanted if on)


def _any_takes(accounts, capability: str) -> bool:
    from app.services.networks.registry import supports

    return any(supports(conn.platform, capability) for conn in accounts)


def fitting_parts(accounts, texts: list[str]) -> list[str]:
    """A Set's parts for ``accounts``: one post when none of them takes a thread."""
    from app.services.threads_util import can_thread

    if len(texts) < 2 or any(can_thread(conn.platform) for conn in accounts):
        return texts
    return ["\n\n".join(text for text in texts if text.strip())]


def create_draft(db: Session, user, set_id, *, created_via: str = "web"):
    """A new draft from the Set (the web's "Start from a set"): its accounts,
    settings, text, first comment, labels and the user's own Auto-plug; the
    post and its labels one commit. ``(CreatedPost, Resolved, skipped)``."""
    from app.schemas.post import ConnectionPlatformSettingsInput, CreatePostRequest, PartInput
    from app.services import post_labels
    from app.services import posts as posts_service

    used = resolve(db, user.id, get_set(db, user.id, set_id))
    content = used.content
    primary = used.accounts[0]
    skipped: list[str] = []
    labels = list(content.labels)
    if labels and not _has_plan(user):
        labels, skipped = [], [SKIPPED_LABELS]  # view mode: no labels, the draft still made
    if labels:
        post_labels.check_names(db, user.id, labels)
    parts = fitting_parts(used.accounts, content.parts) or [""]
    if len(parts) < len(content.parts):
        skipped.append(SKIPPED_THREAD)
    fields: dict[str, Any] = {
        "content": parts[0],
        "parts": [PartInput(content=text) for text in parts],
        "social_connection_id": primary.id,
    }
    settings = used.settings
    if settings:
        fields["connection_platform_settings"] = {
            UUID(cid): ConnectionPlatformSettingsInput(**values) for cid, values in settings.items()
        }
    if content.first_comment and not takes_comment(used.accounts):
        skipped.append(SKIPPED_FIRST_COMMENT)
    elif content.first_comment:
        fields["first_comment"] = content.first_comment
        if content.first_comment_delay_seconds is not None:
            fields["first_comment_delay_seconds"] = content.first_comment_delay_seconds
    if content.plug:
        if plug_allowed(user) and takes_plug(used.accounts, used.plug_fields()):
            fields.update(used.plug_fields())
        else:
            skipped.append(SKIPPED_AUTO_PLUG)
    created = posts_service.create_post(
        db,
        user,
        CreatePostRequest(**fields),
        created_via=created_via,
        target_connection_ids=[c.id for c in used.accounts] if len(used.accounts) > 1 else None,
        commit=False,
    )
    if labels:
        post_labels.set_labels_by_name(db, user.id, created.post, labels, commit=False)
    db.commit()
    db.refresh(created.post)
    capture_used(user.id, used.row, "web")
    return created, used, skipped


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #
def _capture(user_id, event: str, row: PostSet, surface: str, **extra) -> None:
    from app.services.analytics import capture

    content = row.content or {}
    capture(
        distinct_id=user_id,
        event=event,
        properties={
            "set_id": str(row.id),
            "surface": surface,
            "accounts": len(content.get("accounts") or []),
            "has_text": bool(content.get("parts")),
            **extra,
        },
    )


def capture_used(user_id, row: PostSet, surface: str) -> None:
    _capture(user_id, "post_set_used", row, surface)


__all__ = [
    "SET_ACCOUNTS_GONE",
    "SET_LIMIT_REACHED",
    "SET_NAME_INVALID",
    "SET_NAME_TAKEN",
    "SET_NOT_FOUND",
    "SET_NO_ACCOUNTS",
    "SET_TOO_MANY_ACCOUNTS",
    "SET_UNREADABLE",
    "SKIPPED_AUTO_PLUG",
    "SKIPPED_FIRST_COMMENT",
    "SKIPPED_LABELS",
    "Resolved",
    "capture_used",
    "connections",
    "content_of",
    "create_draft",
    "delete",
    "describe",
    "find",
    "get_set",
    "list_sets",
    "plug_allowed",
    "rename",
    "resolve",
    "save_from_post",
    "snapshot",
    "store",
]
