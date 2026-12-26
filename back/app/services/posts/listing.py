"""The posts list: filters, keyset pagination and the batched side loads.

Moved out of ``app/api/routes/posts.py`` unchanged so the web page and
the MCP ``list_drafts`` tool read the same query, with two additive filters the
web did not have: ``has_media`` and ``created_via``. Both default to "no
filter", so every existing request produces the same page it did before.

The page comes back as ``PostPage``: the ``(post, connection)`` rows plus the
three batched maps a serializer needs, so neither caller re-queries per row.
"""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, case, exists, func, or_, select, text, update
from sqlalchemy.orm import Load, Session, aliased, lazyload

from app.models.post import Post
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.models.publish_task import PublishTask
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import PostListFilters

from app.services.delivery_supersede import live_failure_clause, superseded_clause
from app.services.mcp_client_names import prime_client_names
from app.services.post_status import UNSETTLED_STATUSES
from app.services.post_labels import carries_label, prime_labels

from .delivery_tabs import delivery_tab_clause, load_failed_deliveries, load_publishing_deliveries
from .published import load_published_deliveries, published_at_subquery
from .serialize import (
    load_delivered_connection_ids,
    load_platform_deleted_connection_ids,
    load_publishing_connection_ids,
)


@dataclass
class PostPage:
    """One page of posts plus everything needed to render it without N+1."""

    rows: list[tuple[Post, SocialConnection | None]] = field(default_factory=list)
    media_by_post: dict[UUID, list] = field(default_factory=dict)
    delivered_by_post: dict[UUID, list] = field(default_factory=dict)
    publishing_by_post: dict[UUID, list] = field(default_factory=dict)
    #: Those Publish now deliveries themselves (``delivery_tabs``).
    publishing_rows_by_post: dict[UUID, list] = field(default_factory=dict)
    #: Accounts each post went to directly whose every copy was deleted from its platform.
    platform_deleted_by_post: dict[UUID, list] = field(default_factory=dict)
    next_cursor: str | None = None
    has_more: bool = False
    #: ``status=published`` only: each post's latest delivery (``published.py``).
    published_at_by_post: dict[UUID, datetime] = field(default_factory=dict)
    #: ``status=published`` only: each post's copies that went out (``published.py``).
    deliveries_by_post: dict[UUID, list] = field(default_factory=dict)
    #: ``status=all`` only: the moment each post sorts and groups by (``_all_list_at``).
    list_at_by_post: dict[UUID, datetime] = field(default_factory=dict)
    #: The Failed tab only: each post's live failed Publish now (``delivery_tabs``).
    failed_by_post: dict[UUID, list] = field(default_factory=dict)


def _heal_stranded_scheduled(db: Session, user_id) -> None:
    """Lazy self-heal: a post can strand in 'scheduled' if a reconcile path never
    fired (legacy data, edge cases). Posts with ANY remaining schedule row —
    including cancelled/skipped — legitimately stay 'scheduled' (they render in
    the Scheduled tab with status chips). Only a post with zero rows drops to
    'draft' (or 'archived' if something published). A failed row a later
    delivery to its account superseded counts as published.
    Mirrors reconcile_post_scheduled_status. Scoped to the user, idempotent, cheap."""
    keeps, went_out = aliased(ScheduledPost), aliased(ScheduledPost)
    keeps_scheduled = exists().where(
        keeps.post_id == Post.id,
        or_(
            keeps.status.in_(UNSETTLED_STATUSES + ("cancelled", "skipped")),
            live_failure_clause(keeps),
        ),
    )
    delivered = exists().where(
        went_out.post_id == Post.id,
        or_(
            went_out.status == "published",
            and_(went_out.status == "failed", superseded_clause(went_out)),
        ),
    )
    db.execute(
        update(Post)
        .where(Post.user_id == user_id, Post.status == "scheduled", ~keeps_scheduled)
        .values(status=case((delivered, "archived"), else_="draft"))
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _never_targeted(db: Session, user: User):
    """A post no account was ever aimed at: no primary, no schedule, no publish.

    ``include_unassigned``'s meaning (MCP ``list_drafts``). Primary alone is not
    enough: scheduling and publishing never set ``Post.social_connection_id``, so
    an account-less post delivered to another account would otherwise show up
    under this one. ``PublishTask.user_id`` keeps that probe on its user index.
    """
    return and_(
        Post.social_connection_id.is_(None),
        ~db.query(ScheduledPost.id).filter(ScheduledPost.post_id == Post.id).exists(),
        ~db.query(PublishTask.id)
        .filter(PublishTask.user_id == user.id, PublishTask.post_id == Post.id)
        .exists(),
    )


def not_a_reply():
    """The web's "this is a post, not a reply" filter.

    A post that answers a received reply (``answer_replies``, or a legacy
    ``create_draft(reply_to=…)``) is shown next to the reply it answers on the
    Data page, not as content to plan. Every web surface that lists or counts
    posts — the Drafts tabs, their badges, the calendar feed, the bulk clear —
    applies this one clause, so a list and its count cannot disagree.
    """
    return Post.reply_to_platform_post_id.is_(None)


def _draft_target(connection_id: UUID):
    """The post is FOR this account beyond its primary: its
    settings entry is marked ``target`` or holds the account's own version
    (``post_variants.draft_target_ids``)."""
    return text(
        "(jsonb_typeof(posts.per_connection_settings) = 'object' AND ("
        " (posts.per_connection_settings -> :target_cid ->> 'target') = 'true'"
        " OR (jsonb_typeof(posts.per_connection_settings -> :target_cid -> 'parts_override') = 'array'"
        "     AND (posts.per_connection_settings -> :target_cid -> 'parts_override') <> '[]'::jsonb)"
        " OR jsonb_typeof(posts.per_connection_settings -> :target_cid -> 'content_override') = 'string'"
        "))"
    ).bindparams(target_cid=str(connection_id))


def list_posts(
    db: Session, user: User, f: PostListFilters, *, match_targets: bool = False
) -> PostPage:
    """List a user's posts filtered by status, with cursor-based pagination.

    ``match_targets`` (MCP ``list_drafts``; the web sends none): the
    ``connection_id`` filter also matches a post whose extra accounts include
    it, not only its primary. A draft matches that way on the web too (the
    Drafts tab and All's drafts): its card shows every account
    it is for, so each account's filter finds it.
    """
    if f.status in ("scheduled", "all"):
        _heal_stranded_scheduled(db, user.id)

    # Loader options, statement-scoped (no model-level deferral — routes that
    # legitimately read last_posts are untouched):
    #  * load_only — only these three connection scalars are ever read (see
    #    post_to_response). The full entity drags last_posts/last_replies (up to
    #    ~850 KB/row) plus a Fernet decrypt of the OAuth token columns.
    #  * lazyload(Post.media) — Post.media is lazy="joined", but media is
    #    batch-loaded below and always passed in, so the join is pure waste (and
    #    with .limit() it forces the whole query into an anon subquery).
    #    lazyload, not noload: a future caller passing media_list=None still gets
    #    correct data, at the cost of one extra SELECT.
    query = (
        db.query(Post, SocialConnection)
        .outerjoin(SocialConnection, Post.social_connection_id == SocialConnection.id)
        .options(
            Load(SocialConnection).load_only(
                SocialConnection.platform,
                SocialConnection.platform_username,
                SocialConnection.platform_display_name,
                SocialConnection.platform_avatar_url,
            ),
            lazyload(Post.media),
        )
        .filter(Post.user_id == user.id)
        .filter(Post.status != "session_shadow")
    )

    # The Published tab: posts by delivery, not by status (``published.py``).
    published = f.status == "published"
    # The All tab: every draft and scheduled post, and every post that went
    # out (a published post ends ``archived``) — a post archived by hand,
    # never sent, stays in the Archive alone. Ordered, grouped and paged by
    # the day each goes out (``list_at``), the day its card shows; a post that
    # went out carries its deliveries as on Published.
    every = f.status == "all"
    published_conn: UUID | None = None
    if (published or every) and f.connection_id and f.connection_id != "none":
        try:
            published_conn = UUID(f.connection_id)
        except ValueError:
            published_conn = None
    # With an account picked, its deliveries alone choose and date the posts (Published's rule; All's too);
    # each card still names every account its post went to (``load_published_deliveries``).
    pub = published_at_subquery(user.id, published_conn) if published or every else None
    went_out = None
    list_at = None
    if published:
        query = query.join(pub, pub.c.post_id == Post.id).add_columns(pub.c.published_at)
    elif every:
        rows_at = _rows_at_subquery(user.id)
        query = (
            query.outerjoin(pub, pub.c.post_id == Post.id)
            .outerjoin(rows_at, rows_at.c.post_id == Post.id)
        )
        list_at = _all_list_at(pub, rows_at)
        query = query.add_columns(pub.c.published_at, list_at)
        # Whether the post went out at all, whichever account (``pub`` may be one account's).
        if published_conn is None:
            went_out = pub.c.post_id.isnot(None)
        else:
            any_pub = published_at_subquery(user.id)
            went_out = select(any_pub.c.post_id).where(any_pub.c.post_id == Post.id).exists()
        query = query.filter(or_(Post.status.in_(("draft", "scheduled")), went_out))
    elif f.status == "archived":
        # The Archive: every archived post Published cannot show. A post that
        # went out ends ``archived`` too, but it lives in Published and All; one
        # whose only delivery was to an account since disconnected (its
        # publish_task's connection is NULL, so Published's join drops it) stays
        # here, or it would sit in no tab. "Remove All" still spares every post
        # that ever went out (``ever_delivered_clause`` in the bulk delete).
        shown_in_published = published_at_subquery(user.id)
        query = query.filter(
            Post.status == "archived",
            ~select(shown_in_published.c.post_id).where(shown_in_published.c.post_id == Post.id).exists(),
        )
    # The web's Scheduled and Failed tabs: by a delivery of that kind, which
    # also answers the post's status, the account and the date range
    # (``delivery_tabs``): Failed lists a failed Publish now's draft or sent post too.
    by_delivery = f.status == "scheduled" and f.delivery is not None
    if f.status and not every and not published and f.status != "archived" and not by_delivery:
        query = query.filter(Post.status == f.status)
    if by_delivery:
        try:
            tab_conn = UUID(f.connection_id) if f.connection_id and f.connection_id != "none" else None
        except ValueError:
            tab_conn = None
        query = query.filter(delivery_tab_clause(f.delivery, tab_conn, f.date_from, f.date_to))
    if not f.include_replies:
        query = query.filter(not_a_reply())

    # Filter by social connection (Published, Scheduled and Failed: the deliveries above already are)
    if f.connection_id == "none":
        query = query.filter(Post.social_connection_id.is_(None))
    elif f.connection_id and not published and not by_delivery:
        try:
            filter_conn_id = UUID(f.connection_id)
        except ValueError:
            pass
        else:
            if every:
                # Each kind matches the account the way its own tab does: a post
                # that went out by a delivery that succeeded there (Published —
                # ``pub`` is that account's), a scheduled post by its primary or
                # a delivery row (Scheduled), a draft by any account it is for
                # (Drafts). A post that went out elsewhere and failed here is
                # not that account's.
                primary = Post.social_connection_id == filter_conn_id
                has_row = (
                    db.query(ScheduledPost.id)
                    .filter(
                        ScheduledPost.post_id == Post.id,
                        ScheduledPost.social_connection_id == filter_conn_id,
                    )
                    .exists()
                )
                on_account = or_(
                    pub.c.post_id.isnot(None),
                    and_(~went_out, Post.status == "scheduled", or_(primary, has_row)),
                    and_(
                        ~went_out,
                        Post.status == "draft",
                        or_(primary, _draft_target(filter_conn_id)),
                    ),
                )
            elif f.status == "scheduled":
                # Scheduling never touches Post.social_connection_id, so the
                # "primary" account has nothing to do with where a post is
                # actually going. Filtering the Scheduled tab on it alone hid
                # every multi-account post whose primary was another account —
                # badge N, "Nothing scheduled" — so a delivery row for the
                # selected account counts too.
                on_account = or_(
                    Post.social_connection_id == filter_conn_id,
                    db.query(ScheduledPost.id)
                    .filter(
                        ScheduledPost.post_id == Post.id,
                        ScheduledPost.social_connection_id == filter_conn_id,
                    )
                    .exists(),
                )
            elif f.status == "draft":
                # A draft is for its primary and every account marked or
                # holding its own version (``_draft_target``) — the accounts
                # its card shows.
                on_account = or_(
                    Post.social_connection_id == filter_conn_id,
                    _draft_target(filter_conn_id),
                )
            else:
                on_account = Post.social_connection_id == filter_conn_id
            if match_targets and f.status != "draft":
                on_account = or_(on_account, _draft_target(filter_conn_id))
            if f.include_unassigned:
                on_account = or_(on_account, _never_targeted(db, user))
            query = query.filter(on_account)

    # Text search across the shared copy, the topic tag, the per-account versions
    # and thread parts 2..N — everything the user can actually read on the card.
    # Searching Post.content alone missed text that only exists in an account
    # version (what will really be published) or in a later thread part.
    # FE also enforces min-2-chars before sending q; we mirror it here so a
    # hand-crafted URL doesn't get an O(N) ILIKE for a single char.
    if f.q:
        q_clean = f.q.strip()
        if len(q_clean) >= 2:
            like = f"%{q_clean}%"
            # Per-account versions live in the per_connection_settings JSONB. Only
            # the override VALUES are searched, never the whole document — a
            # `::text` match would hit the field names and connection ids in every
            # entry, so "content" or "override" would return every post.
            variant_match = text(
                "EXISTS (SELECT 1 FROM jsonb_each("
                "  CASE WHEN jsonb_typeof(posts.per_connection_settings) = 'object'"
                "       THEN posts.per_connection_settings ELSE '{}'::jsonb END"
                ") AS pcs(k, v)"
                " WHERE (pcs.v->>'content_override') ILIKE :variant_like"
                "    OR (pcs.v->'parts_override')::text ILIKE :variant_like)"
            ).bindparams(variant_like=like)
            query = query.filter(or_(
                Post.content.ilike(like),
                Post.topic_tag.ilike(like),
                variant_match,
                db.query(PostSegment.id)
                .filter(
                    PostSegment.post_id == Post.id,
                    PostSegment.content.ilike(like),
                )
                .exists(),
            ))

    # Filter by event-date range (sent by the FE as UTC instants computed from
    # the user's local day boundaries). event_date is the timeline anchor that
    # drives both this page's sort and the calendar's draft placement.
    # Published filters and sorts on when the post went out instead; All on
    # the day each post goes out (``_all_list_at``).
    date_col = pub.c.published_at if published else list_at if every else Post.event_date
    if f.date_from and not by_delivery:
        query = query.filter(date_col >= f.date_from)
    if f.date_to and not by_delivery:
        query = query.filter(date_col <= f.date_to)

    # Additive. ``has_media`` asks about media that finished uploading:
    # a 'pending' row is a presigned URL nobody PUT to, and it is excluded from
    # the response's media list too, so it must not make a post "with media".
    if f.has_media is not None:
        attached = (
            db.query(PostMedia.id)
            .filter(PostMedia.post_id == Post.id, PostMedia.status == "uploaded", PostMedia.unplaced.is_(False))
            .exists()
        )
        query = query.filter(attached if f.has_media else ~attached)
    if f.created_via:
        query = query.filter(Post.created_via == f.created_via)
    label_ids = set(f.label_ids)
    if f.label_id is not None:
        label_ids.add(f.label_id)
    if label_ids:
        query = query.filter(or_(*(carries_label(Post.id, label_id) for label_id in label_ids)))

    # ``by_created`` orders the page only; the date range above stays event_date's.
    made = f.by_created and not published and not every
    sort_col = Post.created_at if made else date_col
    query = query.order_by(sort_col.desc(), Post.id.desc())

    # Apply cursor-based pagination. Composite (event_date, id) keyset — picker-set
    # event_date values have minute precision and collide often, so a single-column
    # cursor would skip same-timestamp rows across page boundaries.
    if f.cursor:
        try:
            cursor_uuid = UUID(f.cursor)
            # Scoped to the caller. An unfiltered lookup let any user pass another
            # user's post id as a cursor: the foreign row's event_date then filtered
            # this page, silently hiding the caller's own posts and leaking the
            # ordering position of a row they cannot read.
            cursor_post = (
                db.query(Post)
                .filter(Post.id == cursor_uuid, Post.user_id == user.id)
                .first()
            )
            if cursor_post and published:
                # The cursor post's own place: its latest delivery (user-scoped).
                cursor_at = (
                    db.query(pub.c.published_at)
                    .filter(pub.c.post_id == cursor_post.id)
                    .scalar()
                )
                if cursor_at is not None:
                    query = query.filter(
                        or_(
                            pub.c.published_at < cursor_at,
                            and_(pub.c.published_at == cursor_at, Post.id < cursor_post.id),
                        )
                    )
            elif cursor_post and every:
                # The cursor post's own key, read the way the page computes it.
                cursor_at = (
                    db.query(list_at)
                    .select_from(Post)
                    .outerjoin(pub, pub.c.post_id == Post.id)
                    .outerjoin(rows_at, rows_at.c.post_id == Post.id)
                    .filter(Post.id == cursor_post.id)
                    .scalar()
                )
                if cursor_at is not None:
                    query = query.filter(
                        or_(
                            list_at < cursor_at,
                            and_(list_at == cursor_at, Post.id < cursor_post.id),
                        )
                    )
            elif cursor_post:
                cursor_at = cursor_post.created_at if made else cursor_post.event_date
                query = query.filter(
                    or_(
                        sort_col < cursor_at,
                        and_(sort_col == cursor_at, Post.id < cursor_post.id),
                    )
                )
        except ValueError:
            pass

    # Fetch limit + 1 to determine has_more
    rows = query.limit(f.limit + 1).all()
    has_more = len(rows) > f.limit
    rows = rows[:f.limit]
    published_at_by_post: dict = {}
    list_at_by_post: dict = {}
    if every:
        list_at_by_post = {row[0].id: row[3] for row in rows}
    if pub is not None:
        published_at_by_post = {row[0].id: row[2] for row in rows}
        rows = [(row[0], row[1]) for row in rows]

    next_cursor = str(rows[-1][0].id) if has_more and rows else None

    # Batch-load media for all posts (exclude pending uploads)
    post_ids = [post.id for post, conn in rows]
    all_media = (
        db.query(PostMedia)
        .filter(PostMedia.post_id.in_(post_ids), PostMedia.status != "pending", PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position)
        .all()
    ) if post_ids else []
    media_by_post: dict = {}
    for m in all_media:
        media_by_post.setdefault(m.post_id, []).append(m)

    # The AI app behind each MCP post, for the whole page in one query; the
    # serializer reads it back from the session cache (no per-row lookup).
    prime_client_names(db, [getattr(post, "mcp_grant_id", None) for post, _conn in rows])
    # Each post's labels, the same way (``post_labels.labels_for_row``).
    prime_labels(db, post_ids)

    publishing_by_post = load_publishing_connection_ids(db, post_ids)

    return PostPage(
        rows=[(post, conn) for post, conn in rows],
        media_by_post=media_by_post,
        delivered_by_post=load_delivered_connection_ids(db, post_ids),
        publishing_by_post=publishing_by_post,
        publishing_rows_by_post=load_publishing_deliveries(db, user.id, list(publishing_by_post)),
        platform_deleted_by_post=load_platform_deleted_connection_ids(db, post_ids),
        next_cursor=next_cursor,
        has_more=has_more,
        published_at_by_post=published_at_by_post,
        deliveries_by_post=(
            load_published_deliveries(db, user.id, post_ids, published_conn) if pub is not None else {}
        ),
        list_at_by_post=list_at_by_post,
        # A post's live failed Publish now: the Failed page lists it by them, and
        # on Drafts and All a draft that reached no account carries them too, so
        # its card and the calendar read it as failed once, never also as a plain
        # draft.
        failed_by_post=(
            load_failed_deliveries(db, user.id, post_ids)
            if (by_delivery and f.delivery == "failed") or f.status in ("draft", "all")
            else {}
        ),
    )


#: A delivery still to go out.
_GOING_OUT = ("pending", "publishing")


def _rows_at_subquery(user_id):
    """``(post_id, next_at, first_at)``: each post's earliest delivery still to
    go out, and its earliest delivery of any kind (a post whose rows all failed)."""
    return (
        select(
            ScheduledPost.post_id.label("post_id"),
            func.min(
                case((ScheduledPost.status.in_(_GOING_OUT), ScheduledPost.scheduled_at))
            ).label("next_at"),
            func.min(ScheduledPost.scheduled_at).label("first_at"),
        )
        .where(ScheduledPost.user_id == user_id)
        .group_by(ScheduledPost.post_id)
        .subquery("rows_at")
    )


def _all_list_at(pub, rows_at):
    """The All tab's key, the day a post goes out: a post that went out its
    latest delivery (``published_at``, as Published sorts), a scheduled post its
    earliest delivery still pending (else its earliest row), a draft its
    ``event_date``. The page sorts, pages and its client groups by it
    (``PostResponse.list_at``), so a day's header is its cards' day."""
    return case(
        (Post.status == "draft", Post.event_date),
        else_=func.coalesce(pub.c.published_at, rows_at.c.next_at, rows_at.c.first_at, Post.event_date),
    ).label("list_at")
