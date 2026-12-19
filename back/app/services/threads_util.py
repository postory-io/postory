"""Helpers for multipart connected posts.

A thread is an ordered set of text parts published as a reply chain. Part 1
lives on ``Post.content``; parts 2..N live in ``post_segments`` ordered by
``position``. A network whose registry entry says ``thread_mode`` ``thread``
publishes them as a reply chain.
"""

from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models.post import Post

def _thread_platforms() -> frozenset[str]:
    from app.services.networks.registry import PROVIDERS

    return frozenset(name for name, p in PROVIDERS.items() if p.thread_mode != "none")


#: Platforms that take a post of several parts: their registry entry's
#: ``thread_mode``. A part's character limit is its network
#: provider's (``services/networks``: ``text.advise_limit(account)``).
THREAD_PLATFORMS = _thread_platforms()


def can_thread(platform: str | None) -> bool:
    """Whether the given platform supports threads."""
    return platform in THREAD_PLATFORMS


def multipart_refusal(platform: str | None) -> str:
    """Why a post of several parts is refused on ``platform``: the network's
    name from its registry entry, the words the composer shows."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    if provider is not None:
        name = provider.network_name
    else:  # a platform off the registry (an old or removed network)
        name = platform.title() if platform else "This network"
    return f"{name} does not support multipart posts"


#: The code of a post of several parts for an account whose network posts one.
MULTIPART_UNSUPPORTED = "multipart_unsupported"


def multipart_http_error(connection, status_code: int = 400):
    """The coded refusal of several parts for ``connection``'s network: 400
    ``multipart_unsupported`` naming the ``network`` and ``connection_id``;
    ``detail`` is :func:`multipart_refusal`'s sentence."""
    from app.services.coded_http_error import CodedHTTPException

    platform = getattr(connection, "platform", None)
    connection_id = getattr(connection, "id", None)
    return CodedHTTPException(
        status_code,
        multipart_refusal(platform),
        code=MULTIPART_UNSUPPORTED,
        fields={
            "network": platform,
            "connection_id": str(connection_id) if connection_id is not None else None,
        },
    )


def get_thread_parts(post: "Post") -> list[str]:
    """Return all ordered parts of a post.

    For a single post this is ``[post.content]``; for a thread it is
    ``[post.content, *segment_contents]`` ordered by segment position.
    """
    parts = [post.content]
    segments = getattr(post, "segments", None) or []
    parts.extend(s.content for s in sorted(segments, key=lambda s: s.position))
    return parts


def get_thread_parts_media(
    db: "Session", post: "Post"
) -> list[tuple[str, list[UUID]]]:
    """Return ``[(content, [media_id, ...]), ...]`` for every part, in order.

    Each part carries the ids of its uploaded media — part 1's media are the
    rows with ``segment_id IS NULL``; parts 2..N carry the rows whose
    ``segment_id`` points at that segment. Used by the publisher to upload
    exactly the right media with each part of the chain.
    """
    from app.models.post_media import PostMedia

    def media_ids(segment_id: UUID | None) -> list[UUID]:
        q = db.query(PostMedia.id).filter(
            PostMedia.post_id == post.id,
            PostMedia.status == "uploaded",
            PostMedia.unplaced.is_(False),  # on no part yet
        )
        if segment_id is None:
            q = q.filter(PostMedia.segment_id.is_(None))
        else:
            q = q.filter(PostMedia.segment_id == segment_id)
        return [row[0] for row in q.order_by(PostMedia.position).all()]

    parts: list[tuple[str, list[UUID]]] = [(post.content, media_ids(None))]
    for s in sorted(getattr(post, "segments", None) or [], key=lambda s: s.position):
        parts.append((s.content, media_ids(s.id)))
    return parts


def get_effective_parts_media(
    db: "Session",
    post: "Post",
    connection_id: UUID,
    canonical: list[tuple[str, list[UUID]]] | None = None,
) -> list[tuple[str, list[UUID]]]:
    """Resolve one account's copy and reuse canonical media by part position.

    ``canonical`` is connection-independent, so a caller resolving several
    accounts for the same post can fetch it once and pass it in instead of
    re-reading the post's media for every destination.
    """
    from app.services.post_variants import effective_post_parts

    texts = effective_post_parts(post, connection_id)
    if canonical is None:
        canonical = get_thread_parts_media(db, post)
    return [
        (text, canonical[index][1] if index < len(canonical) else [])
        for index, text in enumerate(texts)
    ]
