"""Which received reply a post may answer — the database half of the rules.

``post_delivery_validation.collect_reply_target_issues`` holds the rules that
need no database (X, Threads or Bluesky; no community; one part). Everything that needs a
query is here, in one place, so every surface that can queue or send a reply
refuses for the same reasons and in the same words:

* the target must be a received reply **of that account** — which is what makes
  "a reply goes out only from the account that received it" true, and is also
  why X accepts it at all: since 2026-02-23 X takes a programmatic reply only
  when the target's author @mentioned or quoted the sender;
* it must carry the platform's real id — an X or Threads media id (digits) or
  a Bluesky AT-URI. The store also holds X rows whose id is OURS
  (``upe:<uuid>`` copies from the legacy backfill), which X would reject as
  ``in_reply_to_tweet_id`` at delivery, long after the user approved;
* it must still be there (not ``unavailable_at``) and not be X's own
  ``LowQuality``/``AbusiveQuality`` tier (``x_data.received_read.low_quality``);
* it must not be answered already — ``received_read.unanswered_clause`` is the
  ONE definition of answered (the walk's ``answered_reply_id`` or an archived
  reply of the user's pointing at it), reused rather than restated;
* no other live post of this user may be holding the same target.

HOW MANY replies an account may send is deliberately NOT here. This gate is
what the web composer goes through too, so it holds identity and state rules
only — no cap of any kind. The reply budget (spacing and a rolling 24h cap)
lives in ``publish/reply_pacing.py`` and is counted on every Postory delivery
but refused only on the AI-app surface, whose callers are all under
``app/mcp/``.

Every refusal is an :class:`~app.services.post_delivery_validation.Issue`: a
field, a stable code and a message the user can act on. As in that module, the
copy is written inside an ``HTTPException`` because
``tests/unit/contract/test_server_strings.py`` AST-scans those literals.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.x_received_reply import XReceivedReply
from app.services.post_delivery_validation import Issue, issue_from_http

#: A post in this status has settled and is no longer holding its target — the
#: publisher archives a post once every delivery of it has landed.
_SETTLED_POST_STATUSES = ("archived",)
#: Delivery rows that will still reach X, or already did.
_SP_LIVE = ("pending", "publishing", "reminded", "published")
_PT_LIVE = ("pending", "publishing", "success")


@dataclass(frozen=True)
class ResolvedTarget:
    """A received reply this account may answer, flattened for the writers."""

    platform_post_id: str
    author_username: Optional[str]
    text: Optional[str]
    permalink: str

    def to_dict(self) -> dict:
        return {
            "id": self.platform_post_id,
            "url": self.permalink,
            "author": self.author_username,
            "text": self.text,
        }


class ReplyTargetHTTPException(HTTPException):
    """The gate's refusal as an ``HTTPException``, with its ``Issue`` attached.

    Status and detail are exactly ``Issue.as_http()``'s, so every web caller and
    every response body is unchanged. What it adds is the typed issue: the MCP
    layer maps a plain ``HTTPException`` by STATUS (``mcp/errors.error_body``),
    so a reply refusal raised through a service gate reached an agent as a bare
    ``conflict``. ``mcp/reply_target_ops.typed_refusals`` catches this class and
    gives the agent the core's own code back.
    """

    def __init__(self, issue: Issue) -> None:
        self.issue = issue
        super().__init__(status_code=issue.http_status, detail=issue.message)


class ReplyTargetRefused(Exception):
    """This account may not answer that reply. ``issue`` says why, typed."""

    def __init__(self, issue: Issue) -> None:
        self.issue = issue
        super().__init__(issue.message)

    @property
    def code(self) -> str:
        return self.issue.code

    def as_http(self) -> ReplyTargetHTTPException:
        return ReplyTargetHTTPException(self.issue)


_NAMES = {"x": "X", "threads": "Threads", "bluesky": "Bluesky", "linkedin": "LinkedIn"}


def permalink_for(
    platform_post_id: str, author_username: Optional[str], platform: str = "x"
) -> str:
    """The reply's own URL when the row holds none.

    X: the two shapes the archive writes. Bluesky: the AT-URI's DID and rkey.
    Threads: a media id is not its URL (that is a shortcode), so the author's
    profile, where the reply is one tap away.
    """
    pid = str(platform_post_id)
    if pid.startswith("at://"):
        parts = pid.split("/")
        if len(parts) >= 5:
            return f"https://bsky.app/profile/{parts[2]}/post/{parts[-1]}"
    if platform == "threads":
        return f"https://www.threads.com/@{author_username}" if author_username else "https://www.threads.com"
    if author_username:
        return f"https://x.com/{author_username}/status/{pid}"
    return f"https://x.com/i/web/status/{pid}"


def _real_id(platform: str, platform_post_id: str) -> bool:
    """Whether ``platform_post_id`` is the platform's own id, never one of ours:
    digits, or digit groups joined by ``_`` (a Facebook comment, ``post_comment``)."""
    pid = str(platform_post_id)
    if platform == "bluesky":
        return pid.startswith("at://")
    return all(part.isdigit() for part in pid.split("_"))


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #
def _not_found() -> Issue:
    return issue_from_http(
        "reply_to",
        "reply_target_not_found",
        HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "That reply is not one this account received. You can only "
                "answer a reply left on your own posts."
            ),
        ),
    )


def _no_x_id(name: str = "X") -> Issue:
    return issue_from_http(
        "reply_to",
        "reply_target_unavailable",
        HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Postory holds that reply without its {name} id, so it cannot be "
                f"answered from here. Open it on {name} instead."
            ),
        ),
    )


def _row_for(db: Session, connection_id, platform_post_id: str):
    return (
        db.query(XReceivedReply)
        .filter(
            XReceivedReply.social_connection_id == connection_id,
            XReceivedReply.platform_post_id == str(platform_post_id),
        )
        .first()
    )


def _answered(db: Session, connection_id, row) -> bool:
    """``received_read.unanswered_clause`` applied to this one row.

    Imported inside the function: ``app.services.x_data`` is a large package
    whose ``__init__`` pulls the whole import machinery in, and this module is
    imported at the top of the publish path.
    """
    from app.services.x_data import received_read

    return (
        db.query(XReceivedReply.id)
        .filter(
            XReceivedReply.id == row.id,
            received_read.unanswered_clause(connection_id),
        )
        .first()
        is None
    )


def _delivery_post_ids(db: Session, post_ids, *, live_only: bool) -> set:
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost

    found: set = set()
    for model, live in ((ScheduledPost, _SP_LIVE), (PublishTask, _PT_LIVE)):
        query = db.query(model.post_id).filter(model.post_id.in_(post_ids))
        if live_only:
            query = query.filter(model.status.in_(live))
        found |= {row[0] for row in query.distinct().all()}
    return found


def _taken_by(db: Session, *, user_id, platform_post_id: str, exclude_post_id) -> bool:
    """Whether another post of this user is already holding the target.

    Drafts, schedules, in-flight publishes and published-but-not-yet-archived
    posts all count. A post whose every delivery ended terminally (failed,
    cancelled, skipped) does not: the user is expected to write a new one, and
    the dead row must not sit on the target forever.
    """
    query = db.query(Post.id).filter(
        Post.user_id == user_id,
        Post.reply_to_platform_post_id == str(platform_post_id),
        Post.status.notin_(_SETTLED_POST_STATUSES),
    )
    if exclude_post_id is not None:
        query = query.filter(Post.id != exclude_post_id)
    candidates = [row[0] for row in query.all()]
    if not candidates:
        return False
    delivered = _delivery_post_ids(db, candidates, live_only=False)
    live = _delivery_post_ids(db, candidates, live_only=True)
    # Never dispatched (a plain draft) counts; dispatched-and-all-dead does not.
    return any(post_id not in delivered or post_id in live for post_id in candidates)


def collect_issues(
    db: Session,
    connection,
    platform_post_id: Optional[str],
    *,
    user_id,
    exclude_post_id=None,
) -> list[Issue]:
    """Every database reason this account may not answer ``platform_post_id``.

    Empty list = it may. ``exclude_post_id`` is the post being checked, left out
    of the "already taken" count so re-checking a post never collides with
    itself.
    """
    if not platform_post_id:
        return []
    from app.services.x_data import received_read

    row = _row_for(db, connection.id, platform_post_id)
    if row is None or str(row.user_id) != str(user_id):
        return [_not_found()]
    # Identity before state. An X status id is a snowflake — digits and nothing
    # else (``mcp/reply_prep_ops.reply_url_for`` reads the same shape); the
    # received-reply store also holds ``upe:<uuid>`` rows from the legacy
    # backfill, whose real X id we never saw. X would refuse
    # ``in_reply_to_tweet_id`` at delivery, after the user approved the draft,
    # so the refusal belongs here. Alone, and before every rule below it: those
    # are about state that can change (gone, answered, taken) and would offer
    # the user a way forward that does not exist for this row.
    platform = getattr(connection, "platform", None) or "x"
    name = _NAMES.get(platform, platform.title())
    if not _real_id(platform, row.platform_post_id):
        return [_no_x_id(name)]
    issues: list[Issue] = []
    if row.unavailable_at is not None:
        issues.append(
            issue_from_http(
                "reply_to",
                "reply_target_unavailable",
                HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"That reply is no longer on {name} — it was deleted or "
                        "its author's account is gone."
                    ),
                ),
            )
        )
    if received_read.low_quality(row):
        issues.append(
            issue_from_http(
                "reply_to",
                "reply_target_low_quality",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "X filed that reply as low-quality or abusive. Answering "
                        "it can hurt the account, so Postory does not send it."
                    ),
                ),
            )
        )
    if _answered(db, connection.id, row):
        issues.append(
            issue_from_http(
                "reply_to",
                "reply_target_answered",
                HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="You have already answered that reply.",
                ),
            )
        )
    if _taken_by(
        db,
        user_id=user_id,
        platform_post_id=str(platform_post_id),
        exclude_post_id=exclude_post_id,
    ):
        issues.append(
            issue_from_http(
                "reply_to",
                "reply_target_taken",
                HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Another post is already waiting to answer that reply. "
                        "Send or delete it first."
                    ),
                ),
            )
        )
    return issues


def collect_post_issues(db: Session, post, connection, *, user_id) -> list[Issue]:
    """:func:`collect_issues` for the target a post already carries.

    Nothing to say about a post with no target, which is nearly all of them —
    the first line is what keeps this off every ordinary publish path.
    """
    target = getattr(post, "reply_to_platform_post_id", None)
    if not target:
        return []
    return collect_issues(
        db,
        connection,
        target,
        user_id=user_id,
        exclude_post_id=getattr(post, "id", None),
    )


def require_post_target(db: Session, post, connection, *, user_id) -> None:
    """Raise the first refusal, exactly as the fail-fast callers expect.

    ``ReplyTargetHTTPException`` is an ``HTTPException`` with the same status and
    the same detail ``issues[0].as_http()`` produced, so nothing about the web
    responses changes; it only lets the MCP seam recover the typed code.
    """
    issues = collect_post_issues(db, post, connection, user_id=user_id)
    if issues:
        raise ReplyTargetHTTPException(issues[0])


# --------------------------------------------------------------------------- #
# Resolving and attaching — what the AI-app surface calls
# --------------------------------------------------------------------------- #
def resolve(
    db: Session,
    connection,
    platform_post_id: str,
    *,
    user_id,
    exclude_post_id=None,
) -> ResolvedTarget:
    """The target, or :class:`ReplyTargetRefused` carrying the typed reason."""
    issues = collect_issues(
        db,
        connection,
        platform_post_id,
        user_id=user_id,
        exclude_post_id=exclude_post_id,
    )
    if issues:
        raise ReplyTargetRefused(issues[0])
    row = _row_for(db, connection.id, platform_post_id)
    if row is None:  # pragma: no cover — collect_issues already refused this
        raise ReplyTargetRefused(_not_found())
    return ResolvedTarget(
        platform_post_id=row.platform_post_id,
        author_username=row.author_username,
        text=row.text,
        permalink=row.permalink or permalink_for(
            row.platform_post_id, row.author_username, getattr(connection, "platform", "x")
        ),
    )


def attach(post, target: ResolvedTarget):
    """Write the target and its snapshot onto ``post``. Does not commit.

    The snapshot is taken here, at attach time, and never refreshed: it is what
    the user was shown when they decided to answer.
    """
    post.reply_to_platform_post_id = target.platform_post_id
    post.reply_to_author_username = target.author_username
    post.reply_to_text = target.text
    return post


def read_target(post) -> Optional[dict]:
    """``{id, url, author, text}`` for a serializer, or ``None``.

    ``getattr``: the serializers are called with lightweight stand-ins in the
    unit tests, and an older post may have no such column.
    """
    target = getattr(post, "reply_to_platform_post_id", None)
    if not target:
        return None
    author = getattr(post, "reply_to_author_username", None)
    return {
        "id": target,
        "url": _stored_url(post, target) or permalink_for(target, author),
        "author": author,
        "text": getattr(post, "reply_to_text", None),
    }


def _stored_url(post, target: str) -> Optional[str]:
    """The received row's own permalink, when the post is in a session.

    The only way to a Threads reply's URL (its id is not one), and the right
    one on every platform. ``None`` for a detached stand-in or a row a
    retention pass removed; the caller then derives one.
    """
    from sqlalchemy.orm import object_session

    db = object_session(post) if isinstance(post, Post) else None
    connection_id = getattr(post, "social_connection_id", None)
    if db is None or connection_id is None:
        return None
    row = (
        db.query(XReceivedReply.permalink)
        .filter(
            XReceivedReply.social_connection_id == connection_id,
            XReceivedReply.platform_post_id == str(target),
        )
        .first()
    )
    return row[0] if row is not None and row[0] else None


__all__ = [
    "ReplyTargetHTTPException",
    "ReplyTargetRefused",
    "ResolvedTarget",
    "attach",
    "collect_issues",
    "collect_post_issues",
    "permalink_for",
    "read_target",
    "require_post_target",
    "resolve",
]
