"""The draft-only resolver of a client review: what the client approves, and
its fingerprint.

``/p/<token>`` (``services/post_share_links``) shows what each account WILL
send, so it prefers a queued delivery's confirmed snapshot and adds every
account the post was scheduled or delivered to. A review is of the DRAFT: the
post's current draft targets (``post_variants.draft_target_ids``) and each
one's live ``post_plan.effective_delivery_plan`` — so an edit after an MCP/API
schedule is a change the owner sees as ``changed_since``. The public fields are
``/p/``'s own (``post_share_links.account_view``), never a private serializer.

The fingerprint is S of canonical JSON in which each account's content
is bound to its connection id, and each media to its id and file checksum: so
moving the same text to another account with identical display fields (two
LinkedIn accounts of one name) is a change. So is any setting that goes out with
the post, seen by the client or not (a title, a board, who may reply). That input
is private: no connection, media or board id reaches the public answer.

A request is compared by the rule its own copy was made with (``"v"``): version 1
kept no settings, so it is measured without them, else every earlier approval
would read as changed the day settings were added.

An account of a ``limited_use`` network (YouTube, privacy §14k) is not named in
the stored copy, which outlives a Disconnect and a rename: it keeps a private
"ref" to the connection, read when the review is (``accounts``); none once it is gone.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.post import Post

SNAPSHOT_VERSION = 2
#: What names an account in ``account_view``.
_IDENTITY = {"handle": "platform_username", "display_name": "platform_display_name",
             "avatar_url": "platform_avatar_url"}


def _draft_plans(db: Session, post: Post) -> list:
    """``[(connection, plan)]`` for each of the draft's current targets."""
    from app.models.social_connection import SocialConnection
    from app.services.post_plan import effective_delivery_plan
    from app.services.post_variants import draft_target_ids
    from app.services.threads_util import get_thread_parts_media

    connections = {
        str(conn.id): conn
        for conn in db.query(SocialConnection).filter(SocialConnection.user_id == post.user_id)
    }
    canonical = get_thread_parts_media(db, post)
    return [
        (connections[cid], effective_delivery_plan(db, post, connections[cid], canonical=canonical))
        for cid in draft_target_ids(post, connections)
        if cid in connections
    ]


def _checksums(db: Session, post: Post, media_ids: list) -> dict[str, list]:
    """Per media id, what identifies its file: the object key, its size and
    the library file's ETag as uploaded (when it came from the library): the
    original's, since a video's fast-start rewrites ``content_etag`` with the
    same picture."""
    from sqlalchemy import func

    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    if not media_ids:
        return {}
    rows = (
        db.query(
            PostMedia.id,
            PostMedia.r2_key,
            PostMedia.file_size,
            func.coalesce(MediaAsset.original_etag, MediaAsset.content_etag),
        )
        .outerjoin(MediaAsset, MediaAsset.id == PostMedia.asset_id)
        .filter(PostMedia.id.in_(set(media_ids)), PostMedia.user_id == post.user_id)
        .all()
    )
    return {str(mid): [key, size, etag] for mid, key, size, etag in rows}


def _settings(post: Post, conn, plan, kind: str | None) -> dict[str, Any]:
    """The account's settings that go out with the post, only those that differ from the defaults.
    The kind of post is the one it resolves to: "Post" picked by hand and left unpicked are the same post.
    What the creator picks at each send (TikTok's audience) is no part of the draft."""
    from app.services.networks.registry import PROVIDERS
    from app.services.post_public_look import sent_settings
    from app.services.post_variants import effective_connection_settings

    provider = PROVIDERS.get(conn.platform)
    if provider is None:
        return {}
    options = effective_connection_settings(post, conn.id)
    if not options["community_id"] or options["share_with_followers"]:
        options.pop("share_with_followers")
    kept = {name: value for name, value in options.items()
            if name in provider.setting_keys() and (value or name == "share_with_followers")}
    kept.update(sent_settings(plan), post_type=kind)
    return {name: value for name, value in kept.items() if name not in provider.creator_preview_keys()}


def build(db: Session, post: Post, version: int = SNAPSHOT_VERSION) -> tuple[dict[str, Any], str]:
    """``(snapshot, fingerprint)`` of the draft as it is now; the fingerprint by ``version``'s rule.

    ``snapshot``: ``{"v", "accounts": [account_view + "key", each media with
    its private "ref": {"id", "key"}, a cover's object key in "cover_ref"]}`` — the
    stored copy, the post media id and its object key; ``public_snapshot`` strips them.
    """
    from app.services.networks.registry import limited_use
    from app.services.post_public_look import cover_file
    from app.services.post_share_links import account_view, media_rows

    plans = _draft_plans(db, post)
    all_ids = [mid for _, plan in plans for part in plan for mid in part[1] or []]
    media = media_rows(db, post, all_ids)
    sums = _checksums(db, post, all_ids)
    accounts, private = [], []
    for index, (conn, plan) in enumerate(plans):
        view = account_view(db, conn, plan, media)
        if view["cover_url"]:
            view["cover_ref"] = cover_file(db, conn, plan).r2_key
        for part_view, part in zip(view["parts"], plan):
            shown = [str(mid) for mid in part[1] or [] if str(mid) in media]
            for item, ref in zip(part_view["media"], shown):
                item["ref"] = {"id": ref, "key": media[ref].r2_key}
        if limited_use(conn.platform):
            view.update(dict.fromkeys(_IDENTITY), ref=str(conn.id))
        accounts.append({"key": f"a{index + 1}", **view})
        private.append(
            {
                "connection_id": str(conn.id),
                "parts": [
                    {
                        "kind": getattr(part, "kind", "thread"),
                        "text": part[0] or "",
                        "media": [[str(mid), sums.get(str(mid))] for mid in part[1] or []],
                    }
                    for part in plan
                ],
                **({"settings": _settings(post, conn, plan, (view["post_type"] or {}).get("kind"))} if version > 1 else {}),
            }
        )
    return {"v": SNAPSHOT_VERSION, "accounts": accounts}, _digest(private)


def fingerprint(db: Session, post: Post, version: int = SNAPSHOT_VERSION) -> str:
    return build(db, post, version)[1]


def changed_since(db: Session, post: Post, request) -> bool:
    """Whether the draft is no longer what ``request`` froze, by its own copy's rule."""
    return fingerprint(db, post, (request.snapshot or {}).get("v", 1)) != request.fingerprint


def _digest(private: list) -> str:
    canonical = json.dumps(private, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ref(item: dict) -> tuple:
    """``(media id, object key)`` of a stored media item."""
    ref = item.get("ref")
    if isinstance(ref, dict):
        return ref.get("id"), ref.get("key")
    return ref, None  # a snapshot written before the key was kept


def accounts(db: Session, owner_id, snapshot: dict) -> list[dict[str, Any]]:
    """The snapshot's accounts as shown: one kept by reference is named as it is now, and its ref dropped.
    ``handle_prefix`` is the network's, not the post's: a copy from before it was kept gets it too."""
    from app.services.publish_failure_alert import handle_prefix_of
    from app.models.social_connection import SocialConnection

    kept = snapshot.get("accounts") or []
    refs = [account["ref"] for account in kept if account.get("ref")]
    live = {str(conn.id): conn for conn in db.query(SocialConnection).filter(
        SocialConnection.user_id == owner_id, SocialConnection.id.in_(refs))} if refs else {}
    shown = []
    for account in kept:
        public = {"handle_prefix": handle_prefix_of(account.get("platform")),
                  **{name: value for name, value in account.items() if name != "ref"}}
        if account.get("ref") in live:
            public.update({name: getattr(live[account["ref"]], column) for name, column in _IDENTITY.items()})
        shown.append(public)
    return shown


def forget_names(db: Session) -> int:
    """Stored copies from before ``build`` kept a ``limited_use`` account by reference lose its name and picture
    (commits): how many. An account gets the ref of the creator's one live connection of that network and handle,
    else none. Nothing else moves: the fingerprint is stored, and never read of these fields (``_digest``'s
    input is the draft's connection ids, texts and files)."""
    from app.models.post_review import PostReviewRequest
    from app.models.social_connection import SocialConnection
    from app.services.networks.registry import PROVIDERS, limited_use

    def named(account: dict) -> bool:
        return limited_use(account.get("platform")) and any(account.get(name) for name in _IDENTITY)

    held = [PostReviewRequest.snapshot.contains({"accounts": [{"platform": one}]}) for one in PROVIDERS if limited_use(one)]
    cleared = 0
    for request in (db.query(PostReviewRequest).filter(or_(*held)).populate_existing()
                    .with_for_update(skip_locked=True).all() if held else []):
        kept = request.snapshot.get("accounts") or []
        if not any(named(account) for account in kept):
            continue
        after = []
        for account in kept:
            if named(account):
                ref = account.get("ref")
                if not ref and account.get("handle"):
                    live = db.query(SocialConnection.id).filter(
                        SocialConnection.user_id == request.created_by,
                        SocialConnection.platform == account["platform"],
                        SocialConnection.platform_username == account["handle"]).all()
                    ref = str(live[0].id) if len(live) == 1 else None
                account = {**account, **dict.fromkeys(_IDENTITY), **({"ref": ref} if ref else {})}
            after.append(account)
        request.snapshot = {**request.snapshot, "accounts": after}
        cleared += 1
    db.commit()
    return cleared


def public_snapshot(db: Session, owner_id, snapshot: dict) -> list[dict[str, Any]]:
    """The stored snapshot as the client sees it: each media's private ref
    dropped, and a file the owner no longer has marked unavailable (never
    another file in its place). A file taken off the draft is still the
    owner's while its library file stands, so it stays shown; it is gone when
    the post media and the library file under its key are both gone."""
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    shown = accounts(db, owner_id, snapshot)
    refs = [
        _ref(item)
        for account in shown
        for part in account.get("parts") or []
        for item in part.get("media") or []
    ]
    ids = {mid for mid, _ in refs if mid}
    keys = {key for _, key in refs if key} | {account["cover_ref"] for account in shown if account.get("cover_ref")}
    live_ids, live_keys = set(), set()
    if ids:
        live_ids = {
            str(row[0])
            for row in db.query(PostMedia.id).filter(
                PostMedia.id.in_(ids), PostMedia.user_id == owner_id, PostMedia.status == "uploaded"
            )
        }
    if keys:
        # A key is the library file's own or a rendition of it (a chat copy
        # ``<key>.chat-safe[-<sha>]``): the same predicate the media sweep uses.
        from app.services.media_library import storage_key_matches

        live_keys = {
            key
            for key in keys
            if db.query(
                db.query(MediaAsset.id).filter(
                    MediaAsset.user_id == owner_id,
                    MediaAsset.deleted_at.is_(None),
                    MediaAsset.status == "uploaded",
                    storage_key_matches(key),
                ).exists()
            ).scalar()
        }
    out = []
    for account in shown:
        parts = []
        for part in account.get("parts") or []:
            items = []
            for item in part.get("media") or []:
                mid, key = _ref(item)
                public = {name: value for name, value in item.items() if name != "ref"}
                public["available"] = bool(mid) and mid in live_ids or bool(key) and key in live_keys
                if not public["available"]:
                    public["url"] = None
                items.append(public)
            parts.append({**part, "media": items})
        cover = account.pop("cover_ref", None)
        if cover and cover not in live_keys:
            account["cover_url"] = None
        out.append({**account, "parts": parts})
    return out


__all__ = ["SNAPSHOT_VERSION", "accounts", "build", "changed_since", "fingerprint", "forget_names", "public_snapshot"]
