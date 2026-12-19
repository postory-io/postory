"""Answering a received reply from the AI-app surface — the reply-publish seam.

``services/publish/reply_target.py`` is the core: it decides whether an account
may answer one received reply and writes the target onto a post. This module is
the thin MCP half of that. It used to be the DRAFT-attach seam — ``create_draft``
and ``update_draft`` took a ``reply_to`` and this module planned the attach. That
whole route is gone: a reply is drafted only by ``answer_replies``
(``tools_reply.py``), which owns the one-call path, and by the web composer. What
is left is what the reply-PUBLISH path and the read-back need:

* the typed refusal an agent receives. ``errors.error_body`` maps a plain
  ``HTTPException`` by STATUS, so ``reply_target_answered`` would reach a client
  as a bare ``conflict``; :func:`failure` keeps the core's own code instead, and
  :func:`typed_refusals` does the same for the delivery tools, whose gate is
  raised deep inside a shared service (``schedule_post``, ``validate_retime``);
* the no-database rules (X only, no community, one part) run BEFORE the write,
  against the shape the call is about to produce rather than the shape on disk —
  so an unanswerable reply is refused by ``answer_replies`` with no ``Post``
  written, instead of saving and failing at publish
  (:func:`pure_issues`, :func:`require_pure`, :func:`resolve`, :func:`for_create`);
* the write itself and the text it leaves behind — :func:`attach` and
  :func:`strip_new_parts`, called by ``mcp/reply_plan_ops.py``;
* :func:`read`, the ``{id, url, author, text}`` a draft response carries. Reply
  drafts still exist, so every READ path here stays whole.

Nothing here commits. The caller owns its session, as everywhere in ``mcp/``.
"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Optional

from app.mcp.errors import McpFailure

#: Ceiling on a ``reply_to`` argument (prompt-injection rule 3). An X status id
#: is ~19 digits; the received-reply store also holds ``upe:<uuid>`` copies from
#: the legacy backfill, so the bound is generous and the resolve is what judges.
REPLY_TARGET_MAX_LEN = 100


def failure(issue) -> McpFailure:
    """One core ``Issue`` as the MCP error body, with its typed code kept."""
    return McpFailure(issue.message, code=issue.code, field=issue.field)


@contextmanager
def typed_refusals():
    """Keep the core's code on a reply refusal raised through a service GATE.

    ``reply_target.require_post_target`` raises an ``HTTPException`` because
    that is what its web callers expect, and ``errors.error_body`` maps a plain
    one by STATUS — so ``reply_target_answered`` reached an agent as ``conflict``
    and ``reply_target_taken`` as ``conflict`` too, with no way to tell them
    from any other refusal of that status. (The gate's third code used to be
    ``reply_daily_limit``; that refusal left ``collect_issues`` when replies got
    their own pace lane — it is now raised by
    ``services/publish/reply_pacing.py`` and mapped by ``mcp/pace_ops.py``.)
    The gate raises
    :class:`~app.services.publish.reply_target.ReplyTargetHTTPException`, which
    carries the ``Issue``; this wraps the MCP call sites whose gate lives inside
    a shared service (``schedule_post``, ``validate_retime``) and gives the code
    back. Nothing else is caught, and the web path is untouched.
    """
    from app.services.publish import reply_target

    try:
        yield
    except reply_target.ReplyTargetHTTPException as exc:
        raise failure(exc.issue) from exc


def pure_issues(connection, *, target, community_id, part_count: int) -> list:
    """The reply rules that need no database, for a post that does not exist yet.

    ``post_delivery_validation.collect_reply_target_issues`` owns the rules AND
    the copy (its literals are what ``test_server_strings.py`` freezes), so it is
    reached through a stand-in rather than restated here. Every field it reads it
    reads with ``getattr`` — its own docstring says it is called with lightweight
    stand-ins — and ``per_connection_settings=None`` makes
    ``effective_connection_settings`` fall back to the top-level values, which is
    where this call's community lives.
    """
    from app.services.post_delivery_validation import collect_reply_target_issues

    stand_in = SimpleNamespace(
        reply_to_platform_post_id=target,
        social_connection_id=connection.id,
        community_id=community_id or None,
        per_connection_settings=None,
    )
    return collect_reply_target_issues(
        stand_in, connection, [""] * max(int(part_count), 1)
    )


def require_pure(connection, *, target, community_id, part_count: int) -> None:
    """Raise the first no-database refusal, or return."""
    for issue in pure_issues(
        connection, target=target, community_id=community_id, part_count=part_count
    ):
        raise failure(issue)


def resolve(
    db,
    connection,
    ref: str,
    *,
    user_id,
    exclude_post_id=None,
    community_id=None,
    part_count: int = 1,
):
    """The received reply this draft may answer, or the typed MCP refusal.

    The cheap rules first: a multipart draft or one in a community is refused
    without a query, and the message names the thing the agent has to change.
    """
    from app.services.publish import reply_target

    require_pure(
        connection, target=ref, community_id=community_id, part_count=part_count
    )
    try:
        return reply_target.resolve(
            db, connection, ref, user_id=user_id, exclude_post_id=exclude_post_id
        )
    except reply_target.ReplyTargetRefused as exc:
        raise failure(exc.issue) from exc


def attach(post, resolved):
    """The core's write — target plus the snapshot the user was shown."""
    from app.services.publish import reply_target

    return reply_target.attach(post, resolved)


def read(post) -> Optional[dict]:
    """``{id, url, author, text}`` for a response body, or ``None``.

    Built here rather than in ``services/posts/serialize.py`` so the web's post
    shape is untouched: this key exists on the AI-app surface only.
    """
    from app.services.publish import reply_target

    return reply_target.read_target(post)


def _replay_post_id(db, user_id, idempotency_key):
    """The draft a repeated ``answer_replies`` would hand back, or ``None``.

    ``reply_target_taken`` asks whether another post already answers this reply.
    On a retry that other post is the FIRST call's own draft, so without
    excluding it the second call would refuse where the first succeeded —
    ``_find_replay`` short-circuits inside ``create_post``, long after the target
    has been resolved.
    """
    if not idempotency_key:
        return None
    from app.models.post import Post

    row = (
        db.query(Post.id)
        .filter(Post.user_id == user_id, Post.idempotency_key == idempotency_key)
        .first()
    )
    return row[0] if row is not None else None


def for_create(
    db,
    user,
    connection,
    *,
    ref: Optional[str],
    idempotency_key=None,
    community_id=None,
    part_count: int = 1,
):
    """The target a new draft will carry, or ``None``. Raises the refusal.

    Called BEFORE ``create_post``, which commits: a refused reply must leave no
    draft behind, and the rules are cheaper than the insert.
    """
    if not ref:
        return None
    return resolve(
        db,
        connection,
        ref,
        user_id=user.id,
        exclude_post_id=_replay_post_id(db, user.id, idempotency_key),
        community_id=community_id,
        part_count=part_count,
    )


def strip_new_parts(parts: list, answering) -> list:
    """``answer_replies``: part 1 without the ``@author`` X adds to a reply.

    At SAVE, so ``get_draft`` and the preview the user approves show exactly what
    goes out (``services/publish/reply_text.py`` has the rule and the why). Part
    1 only: a reply is one part, and a mention later in the text is the writer's.
    Mutates the ``PartInput`` in place, as ``resolve_part_media`` does. A replay
    of the same (unstripped) call still replays: ``_find_replay`` keys on the
    idempotency key alone, never on the text.
    """
    from app.services.publish.reply_text import strip_reply_mention

    if answering is not None and parts:
        parts[0].content = strip_reply_mention(
            parts[0].content, answering.author_username
        )
    return parts


__all__ = [
    "REPLY_TARGET_MAX_LEN",
    "attach",
    "failure",
    "for_create",
    "pure_issues",
    "read",
    "require_pure",
    "resolve",
    "strip_new_parts",
    "typed_refusals",
]
