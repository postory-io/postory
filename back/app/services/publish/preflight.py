"""Every reason this post cannot go out to this account, collected at once.

The web publishes fail-fast: ``POST /publish-tasks/`` raises the first gate that
refuses and the composer shows that one message. An agent cannot work that way —
it would burn a tool call per problem and, worse, it cannot show the user a
preview of something the server has not actually agreed to send. So the gates
are collected here, in the order the routes already check them, and the two
surfaces read the same list differently:

* the routes call ``preflight(...).raise_first()``, which raises the exact
  exception the fail-fast code raised, so their HTTP behaviour and error order
  are unchanged (including the Threads and Bluesky publish paths, which go
  through the same route and whose rules ``collect_part_issues`` carries);
* ``mcp/tools_publish.preflight_publish`` returns the whole list, plus the
  ``preview`` the model must show the user and the ``fingerprint`` that binds
  the confirmation token to this exact content.

**Platform-aware.** The web schedules and publishes every platform through
these gates. The MCP adapter narrows them to X, Threads and Bluesky
(``allowed_platforms=mcp.accounts.publish_platforms()``); it is never a default
here.

**The fingerprint is the anti-tamper boundary.** ``publish_draft`` re-runs this
preflight and compares fingerprints, so a draft edited between the preview and
the publish is refused rather than published as something the user never saw.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.plan_limits import CreditShortfall

#: How many direct publishes may be in flight at once (the Redis slot set the
#: composer's "Too many posts in progress" message comes from).
MAX_IN_FLIGHT_PUBLISHES = 5

#: What ``kind`` a preflight is for. It is part of the fingerprint, so a token
#: minted for a schedule cannot be spent on an immediate publish.
KIND_PUBLISH = "publish"
KIND_SCHEDULE = "schedule"


@dataclass(frozen=True)
class PreflightIssue:
    """One blocking gate, addressed at the field that carries it.

    ``exc`` is the exception the fail-fast path raised — kept whole so
    ``raise_first`` reproduces today's HTTP response byte for byte and so the
    MCP mapper (``mcp/errors.to_tool_error``) can turn a reauth body or a
    ``LimitExceeded`` into its own code instead of a flattened 4xx.
    """

    field: str
    code: str
    message: str
    exc: BaseException

    def to_dict(self) -> dict:
        result = {"field": self.field, "code": self.code, "message": self.message}
        if self.code == "tiktok_consent_required":
            result.update(self.exc.fields)
        if isinstance(self.exc, CreditShortfall):
            result.update(credits_needed=self.exc.cost, credits_available=self.exc.balance)
        return result


@dataclass
class Preflight:
    issues: list[PreflightIssue] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    #: The ordered ``(text, media_ids)`` plan this delivery would send —
    #: ``post_plan.PlannedPart``s, which also carry each part's delay, kind and
    #: reply target. Empty when the post could not be resolved at all.
    resolved_parts: list[tuple[str, list[UUID]]] = field(default_factory=list)
    cost: dict = field(default_factory=dict)
    confirmed_settings: dict = field(default_factory=dict)
    #: sha256 over the resolved plan + the delivery's options. See the module
    #: docstring; ``""`` when there was nothing to fingerprint.
    fingerprint: str = ""

    @property
    def ok(self) -> bool:
        return not self.issues

    def raise_first(self) -> "Preflight":
        """Fail exactly as the route used to, or return self unchanged."""
        if self.issues:
            raise self.issues[0].exc
        return self


def _network_name(platform: Optional[str]) -> str:
    """The network's display name from the registry ("LinkedIn"), else the slug titled."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider.network_name if provider is not None else str(platform or "").title()


def _network_names(user: User, allowed: Iterable[str]) -> str:
    """The networks of ``allowed`` open to ``user`` in a sentence, in the
    registry's order ("X, Threads, Bluesky and LinkedIn"; a preview network only
    for an admin or app reviewer) — from the registry, never a list."""
    from app.services.networks.registry import network_available, platforms

    allowed = set(allowed)
    words = [_network_name(p) for p in platforms() if p in allowed and network_available(user, p)]
    if not words:
        return "no"
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _issue(field_name: str, code: str, exc: BaseException) -> PreflightIssue:
    message = getattr(exc, "detail", None)
    if isinstance(message, dict):
        message = (
            message.get("message") or message.get("reason") or message.get("detail")
        )
    if message is None:
        message = getattr(exc, "upgrade_message", None) or str(exc)
    return PreflightIssue(
        field=field_name, code=code, message=str(message), exc=exc
    )


def _collect(issues: list[PreflightIssue], field_name: str, code: str, fn) -> bool:
    """Run one gate, collecting whatever it raises. True when it passed."""
    try:
        fn()
        return True
    except Exception as exc:  # noqa: BLE001 — the gate's refusal IS the result
        if getattr(exc, "code", None) == "trial_limit":
            code = "trial_limit"  # nothing to buy: a trial's own wall, not the balance
        issues.append(_issue(field_name, code, exc))
        return False


def fingerprint_for(
    resolved_parts: Iterable[tuple[str, Iterable]],
    *,
    community_id: Optional[str],
    share_with_followers: bool,
    kind: str,
    scheduled_at: Optional[datetime],
    reply_to: Optional[str] = None,
    topic_tag: Optional[str] = None,
    alt_texts: Optional[dict] = None,
) -> str:
    """The hash a confirmation token is bound to.

    Media ids are strings in their delivery order, the time is normalised to a
    UTC ISO instant, and the whole thing is one compact JSON document — so two
    preflights of an unchanged draft agree and any edit to the copy, the
    attachments, the community options or the requested time does not.

    ``reply_to`` (the X post this delivery answers) is APPENDED, and only when
    there is one: a top-level post fingerprints byte for byte as it did before
    replies existed, while an approval given for a top-level post can never be
    replayed for a reply — or for a different target. ``topic_tag`` (a Threads
    topic) is appended the same way, only when there is one. ``alt_texts``
    (``{media id: alt}`` of the attachments sent) too, only when one is set:
    an alt changed after the approval is ``draft_changed``, as the copy is.
    """
    from app.services.post_plan import plan_to_snapshot

    payload = [
        # The stored snapshot shape: a part's delay, kind and reply target are
        # in it only when not the default, so a plain post fingerprints exactly
        # as before delays existed and any change to the timing does not.
        plan_to_snapshot(resolved_parts),
        [
            community_id,
            bool(share_with_followers),
            kind,
            _utc_iso(scheduled_at),
        ],
    ]
    if reply_to is not None:
        payload.append(["reply_to", str(reply_to)])
    if topic_tag:
        payload.append(["topic_tag", str(topic_tag)])
    alts = {str(key): value for key, value in (alt_texts or {}).items() if value}
    if alts:
        payload.append(["alt_texts", alts])
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _utc_iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _cost(db: Session, user: User, *, scheduled: bool) -> dict:
    from app.services.publish_credits import preflight_cost

    return preflight_cost(db, user, scheduled=scheduled)


def _in_flight_publishes(user_id) -> int:
    """How many direct publishes the Redis slot set is holding for this user.

    Redis being unreachable must not refuse a publish here: this is a coarse
    infra guard (the plan cap and the credit gate are the real limits), and the
    route has always treated an empty set as "no slots taken".
    """
    from app.services.task_redis import get_user_publish_tasks

    try:
        return len(get_user_publish_tasks(str(user_id)))
    except Exception:  # noqa: BLE001 — see the docstring
        return 0


#: The first account gate; when it refuses, no other gate runs.
NETWORK_PAUSED = "network_paused"


def account_issues(
    db: Session,
    user: User,
    post: Post,
    conn: SocialConnection,
    *,
    scheduled_at: Optional[datetime] = None,
    allowed_platforms: Optional[Iterable[str]] = None,
) -> list[PreflightIssue]:
    """The account gates of :func:`preflight` (every issue on ``connection_id``),
    in its order: network paused (then nothing else) → TikTok's confirmation →
    account suspended → platform allowed → the X reauth check → needs-reconnect.

    Their one home: ``preflight`` runs them before any content gate, and a
    caller that must know whether a delivery to ``conn`` could be queued at all
    before it is asked for (``mcp/post_automation_ops``: ``set_repeat`` on a
    post with no schedule) runs them alone. Read-only: no token, claim, slot or
    credit is touched. ``post`` is the caller's (``preflight`` checks that).
    """
    from app.services import plan_limits
    from app.services.delivery_rearm import connection_needs_reconnect, reconnect_required
    from app.services.networks.registry import require_publishing_enabled
    from app.services.x_connector_auth import require_x_oauth2

    issues: list[PreflightIssue] = []
    if not _collect(issues, "connection_id", NETWORK_PAUSED, lambda: require_publishing_enabled(conn.platform)):
        return issues
    if conn.platform == "tiktok":
        from app.services.publish.tiktok_consent import preview_required

        error = preview_required(user, post.id, conn, scheduled_at)
        issues.append(_issue("connection_id", error.code, error))

    _collect(
        issues,
        "connection_id",
        "connection_suspended",
        lambda: plan_limits.require_connection_active(db, user, conn.id),
    )

    if allowed_platforms is not None and conn.platform not in set(allowed_platforms):
        issues.append(
            _issue(
                "connection_id",
                "unsupported_platform",
                HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"AI apps publish to {_network_names(user, allowed_platforms)} accounts; "
                        f"this account is on {_network_name(conn.platform)}."
                    ),
                ),
            )
        )

    # The X reauth check raises the structured `x_reauth_required` body the FE
    # maps to the migration modal and `mcp/errors` maps to
    # `reconnect_required`. No-op for non-X / already-OAuth2 accounts.
    _collect(
        issues,
        "connection_id",
        "reauth_required",
        lambda: require_x_oauth2(conn),
    )
    if connection_needs_reconnect(conn):
        issues.append(
            _issue(
                "connection_id",
                "reconnect_required",
                reconnect_required(conn),
            )
        )
    return issues


def preflight(
    db: Session,
    user: User,
    post: Optional[Post],
    conn: SocialConnection,
    *,
    scheduled_at: Optional[datetime] = None,
    allowed_platforms: Optional[Iterable[str]] = None,
) -> Preflight:
    """Every gate a real publish (or schedule) of ``post`` to ``conn`` runs.

    Order is the one ``routes/publish_tasks.py::create_publish_task`` and
    ``delivery_rearm.gate_publish_now`` already use: ownership → account active
    → platform allowed → the platform's reauth check → needs-reconnect →
    content → media → plan cap → credits → in-flight slots.

    The last three are in the ROUTE's order, which is not the order
    lists them in: the route checks the credit gate before the Redis slot cap,
    and `raise_first()` has to reproduce the route's message exactly, so the
    route's order wins. Nothing else distinguishes them.

    ``scheduled_at`` switches the plan cap (scheduled posts instead of direct
    publishes) and enters the fingerprint. ``allowed_platforms`` is the MCP
    adapter's platform set; ``None`` allows whatever the platform gates
    themselves allow.
    """
    from app.services import plan_limits, publish_credits
    from app.services.post_delivery_validation import collect_part_issues
    from app.services.post_plan import effective_delivery_plan, part_text, with_alt_texts
    from app.services.post_variants import effective_connection_settings
    from app.services.publish import reply_target
    from app.services.publish_media_preflight import collect_media_issues

    scheduled = scheduled_at is not None
    issues: list[PreflightIssue] = []

    if post is None or str(post.user_id) != str(user.id):
        # Same status and wording the route answers a foreign or missing post
        # with: "not yours" and "not there" must be indistinguishable.
        issues.append(
            _issue(
                "post_id",
                "not_found",
                HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Post not found"
                ),
            )
        )
        return Preflight(issues=issues)

    issues.extend(account_issues(db, user, post, conn, scheduled_at=scheduled_at,
                                 allowed_platforms=allowed_platforms))
    if issues and issues[0].code == NETWORK_PAUSED:
        return Preflight(issues=issues)

    # The whole delivery plan — the finisher and the first comment are parts
    # that go out too, so they pass the same content gates.
    plan = effective_delivery_plan(db, post, conn)
    parts = [part_text(part) for part in plan]
    for issue in collect_part_issues(post, conn, parts):
        issues.append(
            PreflightIssue(
                field=issue.field,
                code=issue.code,
                message=issue.message,
                exc=issue.as_http(),
            )
        )
    for issue in collect_media_issues(db, post, [conn]):
        issues.append(
            PreflightIssue(
                field=issue.field,
                code=issue.code,
                message=issue.message,
                exc=issue.as_http(),
            )
        )
    # The database half of the reply rules (``publish/reply_target.py``); the
    # pure half already ran inside ``collect_part_issues``. A post with no reply
    # target collects nothing here and costs no query.
    for issue in reply_target.collect_post_issues(db, post, conn, user_id=user.id):
        issues.append(
            PreflightIssue(
                field=issue.field,
                code=issue.code,
                message=issue.message,
                exc=issue.as_http(),
            )
        )

    if scheduled:
        _collect(
            issues,
            "scheduled_at",
            "scheduled_posts_limit",
            lambda: plan_limits.check_scheduled_posts_limit(db, user, adding=1),
        )
    else:
        _collect(
            issues,
            "post_id",
            "publishing_limit",
            lambda: plan_limits.check_direct_publishes_limit(db, user),
        )
    price = publish_credits.post_price(db, user, post, conn, parts=plan)
    surcharge_note = _x_link_surcharge_note(price)
    if not _collect(
        issues,
        "post_id",
        "credit_limit",
        lambda: publish_credits.require_publish_credits(db, user, scheduled=scheduled,
            prices=[price]),
    ) and surcharge_note:
        # The refusal names the cheaper way the same post goes out; the route's
        # exception (raise_first) is unchanged.
        last = issues[-1]
        issues[-1] = PreflightIssue(field=last.field, code=last.code,
                                    message=f"{last.message} {surcharge_note}", exc=last.exc)
    if not scheduled and _in_flight_publishes(user.id) >= MAX_IN_FLIGHT_PUBLISHES:
        issues.append(
            _issue(
                "post_id",
                "too_many_in_progress",
                HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many posts in progress. Please wait for some to finish.",
                ),
            )
        )

    # The same plan the dispatch stores (``services/post_plan.py``), so the
    # fingerprint is over exactly what would be sent, delays included.
    resolved_parts = plan
    settings_entry = effective_connection_settings(post, conn.id)
    warnings = _warnings(db, post, conn)
    if surcharge_note:
        warnings.append({"field": "parts[0].text", "code": "x_link_surcharge", "message": surcharge_note})
    cost = _cost(db, user, scheduled=scheduled)
    cost.update(price)
    if price.get("x_parts"):
        cost.update(publish_credits.plan_x_posts(db, user, price))
    # A Threads topic goes out with the approved delivery, so it is frozen with
    # it (``tasks/publisher/options``) and bound into the fingerprint.
    topic_tag = settings_entry["topic_tag"] if conn.platform == "threads" else None
    confirmed = {
        **price,
        "community_id": settings_entry["community_id"],
        "share_with_followers": bool(settings_entry["share_with_followers"]),
    }
    if topic_tag:
        confirmed["topic_tag"] = topic_tag
    alt_texts = _alt_texts(db, resolved_parts)
    return Preflight(
        issues=issues,
        warnings=warnings,
        # Each attachment's alt text rides with its part: a confirmed delivery
        # stores and sends the alt the user approved, not a later edit.
        resolved_parts=[with_alt_texts(part, alt_texts) for part in resolved_parts],
        cost=cost,
        confirmed_settings=confirmed,
        fingerprint=fingerprint_for(
            resolved_parts,
            community_id=settings_entry["community_id"],
            share_with_followers=bool(settings_entry["share_with_followers"]),
            kind=KIND_SCHEDULE if scheduled else KIND_PUBLISH,
            scheduled_at=scheduled_at,
            reply_to=getattr(post, "reply_to_platform_post_id", None),
            topic_tag=topic_tag,
            alt_texts=alt_texts,
        ),
    )


def _alt_texts(db: Session, parts) -> dict:
    """``{media id: alt text or None}`` of the attachments ``parts`` send."""
    from uuid import UUID

    from app.models.post_media import PostMedia

    ids = {UUID(str(media_id)) for part in parts for media_id in (part[1] or [])}
    if not ids:
        return {}
    rows = db.query(PostMedia.id, PostMedia.alt_text).filter(PostMedia.id.in_(ids)).all()
    return {str(media_id): alt or None for media_id, alt in rows}


def _x_link_surcharge_note(price: dict) -> Optional[str]:
    """What the X root-link surcharge costs and how the same post avoids it: a
    link in a reply part (the first comment, a later thread part) is priced at
    the base (``publish_credits.publication_price``). None when no surcharge."""
    surcharge = price.get("x_root_link_surcharge") or 0
    if surcharge <= 0:
        return None
    return (f"X charges more to publish a link in the first part of a post, so it adds {surcharge:g} credits "
            f"({price['credits_per_delivery']:g} instead of {price['base_credits']:g}). "
            f"Move the link to the first comment or a later thread part and this post "
            f"costs {price['base_credits']:g}.")


def _warnings(db: Session, post: Post, conn: SocialConnection) -> list[dict]:
    """The draft validation's non-blocking notes, reused rather than re-written.

    ``validate_draft`` is what ``get_draft`` already shows an agent, so a
    warning it saw there reads the same here. Its ``issues`` are dropped: the
    gates above are the authority on what blocks, and the same problem arriving
    twice under two codes would be worse than not repeating it.
    """
    from app.services.posts.validation import validate_draft

    return [warning.to_dict() for warning in validate_draft(db, post, conn).warnings]
