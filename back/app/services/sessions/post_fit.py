"""Fit a Studio post to the account it will publish to.

A thread written with no account picked carries the 500-character default (or no
cap at all); picking a free X account (280 per post) afterwards left a 644-character
part standing that X refuses at publish, and only a part a later edit rewrote was
checked against the new cap. The Studio card now names such parts and offers this
fix: every part over the account's per-post limit (``post_length.account_limit``)
is split where it breaks (``part_split``: a blank line, a line, a sentence, a word),
every word kept, and saved through the inline-edit path, so History keeps the old
version and the shadow post that publishes gets the same parts.

The shared parts are split only when the post goes to that account alone
(:func:`split_request`, the chat's fix too): each part's first piece
keeps the part's segment and media; the pieces split off it are new parts. In a post
for several accounts the account — the main one too — gets its own version, the
shared words split, and the shared text and every other account stay as they are (its
shared split chopped the Threads text, and was refused where the main network takes no
threads).
"""

from typing import Any, Mapping
from uuid import UUID

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import PartInput
from app.schemas.session import SplitToFitRequest
from app.services.sessions.errors import (
    AccountNotFound,
    GhostThreadRefused,
    PartsTooManyToFit,
    SessionPostNotFound,
    ThreadPlatformRefused,
)
from app.services.sessions.part_split import MAX_THREAD_PARTS, split_part, split_to_fit


def _owned_connection(db, current_user: User, social_connection_id) -> SocialConnection:
    try:
        target = UUID(str(social_connection_id))
    except (TypeError, ValueError):
        raise AccountNotFound()
    conn = (
        db.query(SocialConnection)
        .filter(SocialConnection.id == target, SocialConnection.user_id == current_user.id)
        .first()
    )
    if conn is None:
        raise AccountNotFound()
    return conn


def _part_layout(db, current_user: User, db_post_id) -> tuple[list, dict]:
    """The shadow post's part ids in order (part 1 = None) and each part's media ids."""
    if not db_post_id:
        return [None], {}
    from app.models.post_media import PostMedia
    from app.models.post_segment import PostSegment

    try:
        post_uuid = UUID(str(db_post_id))
    except (TypeError, ValueError):
        return [None], {}
    segments = (
        db.query(PostSegment.id)
        .filter(PostSegment.post_id == post_uuid, PostSegment.user_id == current_user.id)
        .order_by(PostSegment.position)
        .all()
    )
    media: dict = {}
    rows = (
        db.query(PostMedia.id, PostMedia.segment_id)
        .filter(PostMedia.post_id == post_uuid, PostMedia.user_id == current_user.id,
                PostMedia.unplaced.is_(False))
        .order_by(PostMedia.position)
        .all()
    )
    for media_id, segment_id in rows:
        media.setdefault(segment_id, []).append(media_id)
    return [None, *(row[0] for row in segments)], media


def fitted_part_inputs(texts: list[str], cap: int, platform: str, ids: list, media: dict) -> list[PartInput]:
    """``texts`` with every part over ``cap`` split; a part's first piece keeps its id and media."""
    parts: list[PartInput] = []
    for index, text in enumerate(texts):
        part_id = ids[index] if index < len(ids) else None
        pieces = split_part(text or "", cap, platform) or [text or ""]
        parts.append(PartInput(id=part_id, content=pieces[0], media_ids=media.get(part_id, [])))
        parts.extend(PartInput(content=piece) for piece in pieces[1:])
    if len(parts) > MAX_THREAD_PARTS:
        raise PartsTooManyToFit()
    return parts


def account_texts(post: Mapping[str, Any], account_id: str) -> tuple[list[str], bool]:
    """The account's text as its parts — its own version's, else the shared ones (one post is its text, whatever
    one-part list it still carries) — and whether it is its own version. A blank own caption
    (Instagram, Facebook) is one too: never the shared text, which a split would write over it."""
    from app.services.post_variants import has_own_version
    from app.services.sessions.post_updates import own_text, thread_parts

    entry = (post.get("per_connection_settings") or {}).get(str(account_id))
    if has_own_version(entry):
        parts, text = own_text(entry)
        return list(parts or [text]), True
    return thread_parts(post.get("parts")) or [post.get("post") or ""], False


def split_request(db, current_user: User, state: Any, post: Mapping[str, Any], account_id: str, platform: str,
                  cap: int) -> SplitToFitRequest:
    """``account_id``'s text of ``post`` split so each part fits ``cap`` (module docstring): the card's Fit and the
    chat's. Raises :class:`PartsTooManyToFit`."""
    from app.agents.tools.post_limits import card_account_ids
    from app.services.sessions.account_set import legacy_chat_accounts
    from app.services.sessions.posts import card_post_id

    texts, own = account_texts(post, account_id)
    goes_to = {*card_account_ids(state, post), *legacy_chat_accounts(state, post)}
    if not own and goes_to <= {str(account_id)}:
        # The card's own post: its saved draft once saved (the ids the parts save applies there).
        ids, media = _part_layout(db, current_user, card_post_id(db, current_user, dict(post)))
        return SplitToFitRequest(parts=fitted_part_inputs(texts, cap, platform, ids, media))
    parts = split_to_fit(texts, cap, platform)
    if parts is None:
        raise PartsTooManyToFit()
    return SplitToFitRequest(connection_parts_overrides={str(account_id): [{"content": p} for p in parts]})


async def fit_session_post(
    db, current_user: User, session_id: str, session, post_id: str, social_connection_id,
    *, edit_lease_token: str | None = None,
):
    """Split every part of the account's text of ``post_id`` over its per-post limit
    (:func:`split_request`); the session as saved (unchanged when every part already fits)."""
    from app.services.post_length import connection_limit, post_length
    from app.services.sessions.posts import _find, update_session_post
    from app.services.threads_util import can_thread

    post = _find(session.state.get("posts", []), post_id)
    if not post:
        raise SessionPostNotFound()
    conn = _owned_connection(db, current_user, social_connection_id)
    if not can_thread(conn.platform):
        raise ThreadPlatformRefused(conn.platform)
    cap = connection_limit(conn)
    texts, _own = account_texts(post, str(conn.id))
    if all(post_length(conn.platform, text or "", conn) <= cap for text in texts):
        return session
    request = split_request(db, current_user, session.state, post, str(conn.id), conn.platform, cap)
    entry = (post.get("per_connection_settings") or {}).get(str(conn.id)) or {}
    if request.connection_parts_overrides and entry.get("is_ghost"):
        raise GhostThreadRefused()
    return await update_session_post(
        db, current_user, session_id, session, post_id, request, edit_lease_token=edit_lease_token,
    )
