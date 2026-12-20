"""``list_drafts`` — the page and its row shape, the DB half of that tool.

Split out of ``drafts_ops.py`` at the 500-line cap:
the list is the one draft operation that reads many posts at once, so its row
shape (``_summary``) and the one grouped query it needs (``_earliest_queued``)
travel with it. ``drafts_ops.list_page`` delegates here.
"""

from __future__ import annotations

from uuid import UUID

from app.mcp import draft_accounts, reply_target_ops
from app.mcp.accounts import merged_read_connections
from app.mcp.common import (
    publish_platforms,
    bad_cursor,
    encode_cursor,
    iso,
    page_envelope,
    paused_owned,
    platform_in_scope,
    require_account_named,
)
from app.mcp.drafts_ops import caller_user
from app.mcp.links import draft_url
from app.mcp.user_time import localize
from app.services.posts.serialize import agent_media

#: Part-1 text in a list summary. Enough to recognise a draft, never enough to
#: be a second copy of the archive in the model's context.
SUMMARY_TEXT_CAP = 140


def _earliest_queued(db, post_ids: list) -> dict:
    """``{post_id: earliest scheduled_at}`` over queued or in-flight deliveries.

    A scheduled post's ``event_date`` is where it sits on the calendar, not when
    it goes out — the two differ whenever the user moved the delivery — so the
    list names the delivery time itself. One grouped query for the page.
    """
    if not post_ids:
        return {}
    from sqlalchemy import func

    from app.models.scheduled_post import ScheduledPost
    from app.services.publish import ACTIVE_DELIVERY_STATUSES

    rows = (
        db.query(ScheduledPost.post_id, func.min(ScheduledPost.scheduled_at))
        .filter(
            ScheduledPost.post_id.in_(post_ids),
            ScheduledPost.status.in_(ACTIVE_DELIVERY_STATUSES),
        )
        .group_by(ScheduledPost.post_id)
        .all()
    )
    return {post_id: at for post_id, at in rows}


def _summary(post, connection, media: list, scheduled_at=None, targets=None) -> dict:
    """One row of ``list_drafts``, with its defaults left unsaid.

    A page of 50 is read by a model, so a key whose value is the common case
    costs a read and says nothing: a single-part draft with no media, no
    account yet or no recorded origin is the default, and the tool's docstring
    states what absence means. ``status`` always stays — the list is filtered
    on it and "which of these is scheduled" is the question it answers.
    """
    text = post.content or ""
    part_count = 1 + len(post.segments or [])
    item = {
        "id": str(post.id),
        "url": draft_url(post.id),
        "status": post.status,
        "text": text[:SUMMARY_TEXT_CAP],
        "event_date": iso(post.event_date),
        "created_at": iso(post.created_at),
    }
    if part_count != 1:
        item["part_count"] = part_count
    # Uploaded files only: the page's batch load keeps removed rows for the
    # web app's retention notes, which are no attachment here.
    media = agent_media(media)
    if media:
        item["media_count"] = len(media)
    created_via = getattr(post, "created_via", None)
    if created_via is not None:
        item["created_via"] = created_via
    if targets:
        # A draft for 2+ accounts: every account, primary first,
        # in place of the one `target`.
        item["targets"] = targets
    elif connection is not None:
        item["target"] = {
            "connection_id": str(post.social_connection_id),
            "platform": connection.platform,
            "handle": connection.platform_username,
        }
    answering = reply_target_ops.read(post)
    if answering:
        # Same four keys as `get_draft`, and absent on a top-level post — which
        # is what keeps this free for the page it is usually on. Without it a
        # reply and a post are indistinguishable in a list.
        item["reply_to"] = answering
    if scheduled_at is not None:
        item["scheduled_at"] = iso(scheduled_at)
    # The user's labels by name, primed for the page by
    # ``listing.list_posts``; absent = none.
    from app.services.post_labels import labels_for_row

    labels = [label.name for label in labels_for_row(post)]
    if labels:
        item["labels"] = labels
    if len(text) > SUMMARY_TEXT_CAP:
        item["text_truncated"] = True
    return item


def list_page(caller, params: dict) -> dict:
    from app.database import SessionLocal
    from app.models.post import Post
    from app.schemas.post import PostListFilters
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        # Which account the list is for. With one account (or none: a draft
        # needs no account, so an empty-handed user still lists) naming none
        # lists every draft as before. With two or more and none named it takes
        # the user's default account (named in `acting_as`), or with no default
        # lists every account's: "post my latest draft" was answered from the
        # account the model guessed after `account_choice_required`, an old
        # draft in place of the latest (Claude). One account's
        # list also carries the drafts never aimed at ANY account
        # (`target: null`), which would otherwise be unreachable by listing for
        # that user. Before the cursor check, so a cursor refusal cannot hide an
        # account one.
        connection_filter = None
        if params["connection_id"] is not None or require_account_named(
            db, caller, publish_platforms()
        ):
            scoped = merged_read_connections(
                db, caller, params["connection_id"], platforms=publish_platforms(),
            )
            if len(scoped) == 1:
                connection_filter = str(scoped[0].id)
        # A cursor whose post is gone or was never the caller's: `list_posts`
        # scopes the lookup to the user and then silently ignores a miss, which
        # would hand page 1 back as if it were page 5. The archive lists call
        # that `bad_cursor` and so does this one — one indexed lookup
        # on the primary key.
        if params["cursor"] is not None:
            known = (
                db.query(Post.id)
                .filter(
                    Post.id == UUID(params["cursor"]),
                    Post.user_id == user.id,
                )
                .first()
            )
            if known is None:
                raise bad_cursor()
        # `tag`: a label name, case-insensitive; one the user has none of
        # matches no post, so the page is empty rather than unfiltered.
        label_id = None
        if params.get("tag"):
            from app.services.post_labels import label_id_for_name

            label_id = label_id_for_name(db, user.id, params["tag"])
            if label_id is None:
                return page_envelope([], has_more=False, next_cursor=None)
        page = posts_service.list_posts(
            db,
            user,
            PostListFilters(
                status=None if params["status"] == "all" else params["status"],
                connection_id=connection_filter,
                include_unassigned=connection_filter is not None,
                limit=params["limit"],
                cursor=params["cursor"],
                q=params["q"],
                date_from=params["date_from"],
                date_to=params["date_to"],
                has_media=params["has_media"],
                created_via=params["created_via"],
                # Replies are off Drafts, as on the web;
                # `include_replies` opts back in. `list_scheduled` still shows
                # a queued reply — it is not this list.
                include_replies=params["include_replies"],
                # "My latest draft" is the one made last: a draft planned for
                # next month is not newer than the one saved a minute ago.
                by_created=params["status"] == "draft" and params.get("newest_made", False),
                label_id=label_id,
            ),
            # A draft for several accounts is listed under each.
            match_targets=True,
        )
        queued_at = _earliest_queued(db, [post.id for post, _ in page.rows])
        # The user's accounts, read once and only when a row has several.
        multi = [post for post, _ in page.rows if draft_accounts.is_multi(post)]
        accounts = draft_accounts.by_id(db, user.id) if multi else {}
        items = [
            _summary(
                post,
                connection,
                page.media_by_post.get(post.id) or [],
                queued_at.get(post.id),
                draft_accounts.list_targets(post, accounts) if accounts else None,
            )
            for post, connection in page.rows
            # The platform rule on the POSTS, not just the accounts: `list_posts`
            # has no platform filter, so an unnarrowed page carries drafts for
            # platforms this surface does not publish to. Dropping them here can
            # leave a page shorter than `limit`; `has_more` and `next_cursor` are
            # the service's own, so paging still walks the whole list.
            # A paused network's draft is the user's own: listed.
            if platform_in_scope(connection.platform if connection else None)
            or paused_owned(connection.platform, user.id, db)
        ]
        return localize(page_envelope(
            items,
            has_more=page.has_more,
            next_cursor=(
                encode_cursor({"i": page.next_cursor}) if page.next_cursor else None
            ),
        ), user)
    finally:
        db.close()


def page_by_link(caller, link: str) -> dict:
    """``GET /api/v1/drafts?link=``: the caller's own post a link names, whatever its status, as a page of one; a link
    that names none of their posts is an empty page."""
    from app.database import SessionLocal
    from app.services import posts as posts_service
    from app.services.media import get_post_media
    from app.services.posts import post_link

    with SessionLocal() as db:
        user = caller_user(db, caller)
        found = post_link.resolve(db, user.id, link)
        if found is None:
            return page_envelope([], has_more=False, next_cursor=None)
        post, connection = posts_service.get_post(db, user, found.id)
        platform = connection.platform if connection else None
        if not platform_in_scope(platform) and not paused_owned(platform, user.id, db):
            return page_envelope([], has_more=False, next_cursor=None)
        accounts = draft_accounts.by_id(db, user.id) if draft_accounts.is_multi(post) else {}
        item = _summary(
            post, connection, get_post_media(db, post.id), _earliest_queued(db, [post.id]).get(post.id),
            draft_accounts.list_targets(post, accounts) if accounts else None,
        )
        return localize(page_envelope([item], has_more=False, next_cursor=None), user)
