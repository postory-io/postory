"""Platform-aware validation for one destination's effective post parts.

Two entry points over one core:

* ``collect_part_issues`` returns **every** problem as an addressable ``Issue``
  so an agent can be told all of them at once (``posts/validation.py``);
* ``validate_effective_parts`` keeps the raise-on-first-problem contract every
  web/publish caller already depends on — it raises ``issues[0]``.

Because the collector is checked in the same order the old function raised in,
``issues[0]`` is byte-identical to what that function used to raise.

**Why each message is written inside an ``HTTPException`` that is often never
raised:** ``tests/unit/contract/test_server_strings.py`` AST-scans
``HTTPException(detail=…)`` literals and freezes them in ``server_strings.json``
(a *removed* string reds it too). Building the copy anywhere else — an ``Issue``
``message=`` kwarg, a constant table — takes the whole surface out of that scan
and rewrites the fixture. Keep the literal in the ``HTTPException`` call.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, status

from app.services.networks.threads import PROVIDER as THREADS
from app.services.post_plan import KIND_COMMENT, KIND_FINISHER
from app.services.post_variants import effective_connection_settings
from app.services.threads_util import MULTIPART_UNSUPPORTED, multipart_http_error

MAX_PARTS = 25
_LINK_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_HASHTAG_RE = re.compile(r"(?<!\w)#\w+")


def _threads_parts(platform: str | None) -> bool:
    """Whether the network takes a post of several parts: its registry entry's
    ``thread_mode``; a network off the registry takes one."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider is not None and provider.thread_mode != "none"


#: Threads' link cap (its provider's); the name stays for its importers.
THREADS_MAX_LINKS = THREADS.text.max_links


@dataclass(frozen=True)
class Issue:
    """One blocking problem, addressed at the field that carries it.

    ``field`` is the draft-shape path (``parts[0].text``, ``parts``,
    ``settings.community_id``, ``media.parts[1]``) so an agent can fix exactly
    the thing that is wrong. ``http_status`` is the status the raising wrapper
    uses; it is deliberately absent from ``to_dict`` (the MCP shape).
    """

    field: str
    code: str
    message: str
    http_status: int = status.HTTP_400_BAD_REQUEST
    #: Named facts a coded refusal carries (``capability_unsupported``'s
    #: network and capability); None: a plain refusal.
    fields: Optional[dict] = None

    def to_dict(self) -> dict:
        out = {"field": self.field, "code": self.code, "message": self.message}
        if self.fields:
            out.update({key: value for key, value in self.fields.items() if key not in out})
        return out

    def as_http(self) -> HTTPException:
        if self.fields is not None:
            from app.services.coded_http_error import CodedHTTPException

            return CodedHTTPException(
                self.http_status, self.message, code=self.code, fields=self.fields,
            )
        return HTTPException(status_code=self.http_status, detail=self.message)


def issue_from_http(field: str, code: str, exc: HTTPException) -> Issue:
    """Wrap the exception a check used to raise into a collectable ``Issue``
    (a coded one keeps its fields)."""
    fields = getattr(exc, "fields", None)
    return Issue(
        field=field,
        code=code,
        message=exc.detail,
        http_status=exc.status_code,
        fields=dict(fields) if fields is not None else None,
    )


def _where(index: int, part) -> str:
    """Where a part sits, for a refusal: "part 2", or "the first comment" /
    "the finisher" for a delivery's extras (``post_plan.PartText.kind``)."""
    kind = getattr(part, "kind", None)
    if kind == KIND_COMMENT:
        return "the first comment"
    if kind == KIND_FINISHER:
        return "the finisher"
    return f"part {index + 1}"


def collect_structural_part_issues(parts: Sequence[str], *, blank_root_ok: bool = False) -> list[Issue]:
    """Checks that need no platform: part count and non-empty text.

    This is the subset ``validate_draft`` can run for a draft with no target
    account ("structural checks only"). ``blank_root_ok``: part 1 may
    be empty — media without words (``publish_media_meta.blank_root_allowed``).
    """
    issues: list[Issue] = []
    if not parts:
        issues.append(
            issue_from_http(
                "parts",
                "no_parts",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Post must contain at least one part",
                ),
            )
        )
        # Every later check indexes ``parts``; with none there is nothing else
        # to say and the old code raised here too.
        return issues
    if len(parts) > MAX_PARTS:
        issues.append(
            issue_from_http(
                "parts",
                "too_many_parts",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Multipart posts support at most {MAX_PARTS} parts",
                ),
            )
        )
    for index, part in enumerate(parts):
        if not part.strip() and not (index == 0 and blank_root_ok):
            issues.append(
                issue_from_http(
                    f"parts[{index}].text",
                    "empty_part",
                    HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Every multipart part must contain text",
                    ),
                )
            )
    return issues


def _delivery_capability_issues(provider, connection, parts):
    """Check only the operations this destination will send, including its extras."""
    from app.services.networks.capability_gate import capability_refusal

    issues = []
    requested = dict.fromkeys(
        {KIND_COMMENT: "first_comment", KIND_FINISHER: "finisher"}.get(getattr(part, "kind", None), "thread")
        for part in parts[1:]
    )
    for capability in requested:
        state = provider.capability_state(connection, capability)
        if state == "available" or (capability == "thread" and provider.thread_mode == "none"):
            continue  # the structural multipart check already reported this
        if provider.platform == "threads" and state == "needs_reconnect":
            # Preserve the established 409 that the web composer handles.
            issues.append(issue_from_http("connection", "reply_permission_required", HTTPException(
                status_code=409, detail=f"Reconnect @{connection.platform_username} to publish multipart Threads posts",
            )))
            break
        refusal = capability_refusal(connection, capability, state)
        issues.append(issue_from_http("connection", refusal.code, refusal))
    return issues


def _reply_platforms() -> tuple[str, ...]:
    from app.services.networks.registry import platforms_with

    return platforms_with("replies")


#: The platforms a post may answer a received reply on: the registry's
#: ``replies`` capability.
REPLY_PLATFORMS = _reply_platforms()


def collect_reply_target_issues(post, connection, parts: Sequence[str], *, require_publish_permissions: bool = True) -> list[Issue]:
    """What a post that ANSWERS a received reply may not also be.

    Public because it is the whole no-database half of the reply rules and the
    MCP draft seam (``mcp/reply_target_ops.pure_issues``) runs it BEFORE the
    write, against the shape a call is about to produce. One definition, one set
    of messages — the private alias below is kept for the callers that already
    spell it that way.

    Runs only for a post carrying ``reply_to_platform_post_id`` — a post without
    one collects nothing here, so its issue list is unchanged.

    ``getattr``, not attribute access: this collector is called with lightweight
    stand-ins in the unit tests and with ``post=None`` from the session-only
    publish branch (a post that was never saved can carry no target).

    Whether the TARGET is a real, answerable received reply is a database
    question and lives in ``services/publish/reply_target.py``; nothing here
    touches the DB.
    """
    target = getattr(post, "reply_to_platform_post_id", None)
    if not target:
        return []
    issues: list[Issue] = []
    platform = connection.platform
    # X, Threads and Bluesky answer the replies their own walk stored;
    # the target being THIS account's is `reply_target`'s query.
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform)
    if provider is None or not provider.offers("replies"):
        issues.append(
            issue_from_http(
                "connection_id",
                "reply_platform_unsupported",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"{provider.network_name if provider is not None else platform.title()} cannot answer a received reply. Send "
                        "this one from the account that received it."
                    ),
                ),
            )
        )
    # Meta takes `reply_to_id` only with threads_manage_replies.
    if require_publish_permissions and platform == "threads" and connection.reply_permission is False:
        issues.append(
            issue_from_http(
                "connection",
                "reply_permission_required",
                HTTPException(
                    status_code=409,
                    detail=(
                        f"Reconnect @{connection.platform_username} to answer "
                        "replies on Threads"
                    ),
                ),
            )
        )
    elif require_publish_permissions and provider is not None and provider.offers("replies"):
        from app.services.networks.capability_gate import capability_refusal

        state = provider.capability_state(connection, "replies")
        if state != "available":
            refusal = capability_refusal(connection, "replies", state)
            issues.append(issue_from_http("connection", refusal.code, refusal))
    # X refuses a request that carries both a community and a reply target, so
    # this cannot be left to the platform: it would fail at delivery, after the
    # post was queued and the credit reserved.
    if effective_connection_settings(post, connection.id)["community_id"]:
        issues.append(
            issue_from_http(
                "settings.community_id",
                "reply_with_community",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "X cannot post a reply into a community. Clear the "
                        "community to send this as a reply."
                    ),
                ),
            )
        )
    if len(parts) > 1:
        issues.append(
            issue_from_http(
                "parts",
                "reply_multipart",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "A reply goes out as a single post. Remove the extra "
                        "parts, or drop the reply target to publish a thread."
                    ),
                ),
            )
        )
    return issues


#: The name this collector had while it was private. Kept so a caller (or a
#: test) that patches or imports the old spelling still reaches the one
#: function — there is no second implementation.
_collect_reply_target_issues = collect_reply_target_issues


def collect_part_issues(
    post,
    connection,
    parts: Sequence[str],
    *,
    require_publish_permissions: bool = True,
) -> list[Issue]:
    """Every reason the selected platform cannot publish this copy version.

    Order matters: it is the order the old raise-on-first code checked in, so
    ``issues[0]`` is exactly the exception that code used to raise.
    """
    from app.services.publish_media_meta import blank_root_allowed  # it imports this module

    issues = collect_structural_part_issues(parts, blank_root_ok=blank_root_allowed(post, connection))
    if not parts:
        return issues

    platform = connection.platform
    if not _threads_parts(platform) and len(parts) > 1:
        issues.append(
            issue_from_http(
                "parts",
                MULTIPART_UNSUPPORTED,
                multipart_http_error(connection),
            )
        )

    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform)
    if provider is not None:
        issues.extend(provider.text_issues(post, connection, parts))
        if require_publish_permissions:
            issues.extend(_delivery_capability_issues(provider, connection, parts))
    # LAST, so that every existing issue keeps its position and ``issues[0]``
    # stays the exception the old raise-on-first code raised.
    issues.extend(collect_reply_target_issues(post, connection, parts,
                                            require_publish_permissions=require_publish_permissions))
    # A first comment the account's network takes none of: the delivery plan
    # drops it (``post_plan``), so it is read from the post here.
    from app.services.posts.comment import comment_capability_refusal

    refusal = comment_capability_refusal(post, connection)
    if refusal is not None:
        issues.append(issue_from_http("first_comment", refusal.code, refusal))
    return issues


def validate_effective_parts(
    post,
    connection,
    parts: Sequence[str],
    *,
    require_publish_permissions: bool = True,
) -> None:
    """Reject a copy version that the selected platform cannot publish."""
    issues = collect_part_issues(
        post,
        connection,
        parts,
        require_publish_permissions=require_publish_permissions,
    )
    if issues:
        raise issues[0].as_http()
