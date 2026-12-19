"""Draft validation — what an agent must be told before it tries to publish.

Policy: **issues never block saving.** The web composer saves invalid
drafts today and an agent building a thread part by part must be able to save a
half-finished one; issues block ``preflight_publish`` instead. Every draft shape
carries its validation so the model cannot miss them.

``issues`` are the two publish-path collectors run in report mode — the exact
checks ``/publish-tasks`` and ``/scheduled-posts`` enforce, so "no issues" here
means those routes would not 400. ``warnings`` are things worth saying that never
block and that no publish path rejects.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.services.post_delivery_validation import (
    Issue,
    collect_part_issues,
    collect_structural_part_issues,
)
from app.services.post_variants import (
    canonical_post_parts,
    effective_connection_settings,
    effective_post_parts,
)

# A draft whose media disappears inside this window is worth flagging: the agent
# can still re-upload, and a publish scheduled past the expiry would go out
# without the attachment.
MEDIA_EXPIRY_WARNING_WINDOW = timedelta(days=3)


@dataclass(frozen=True)
class DraftWarning:
    """A non-blocking note, addressed like an ``Issue``.

    Named ``DraftWarning`` rather than the plan's bare ``Warning``: that name is
    a builtin exception class and shadowing it inside a module is a trap.
    """

    field: str
    code: str
    message: str

    def to_dict(self) -> dict:
        return {"field": self.field, "code": self.code, "message": self.message}


@dataclass
class DraftValidation:
    """``ok`` is "nothing blocks a publish". ``warnings`` never affect ``ok``."""

    ok: bool = True
    issues: list[Issue] = field(default_factory=list)
    warnings: list[DraftWarning] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "issues": [issue.to_dict() for issue in self.issues],
            "warnings": [warning.to_dict() for warning in self.warnings],
        }


def _over_x_limit_warnings(
    parts: list[str], issues: list[Issue], conn: SocialConnection
) -> list[DraftWarning]:
    """Parts past X's free-tier 280 on an account not known to be Premium,
    counted the way X counts (``services/post_length``: a link 23, an emoji 2).

    An account X told us is free gets a ``text_too_long`` issue for these
    instead (``collect_part_issues``), so the warning is for an account whose
    subscription we have not read yet: it may be Premium Basic, so it warns.
    """
    from app.services.post_length import X_FREE_LIMIT, is_x_premium, x_weighted_length

    if is_x_premium(getattr(conn, "verified_type", None), getattr(conn, "subscription_type", None)):
        return []
    blocked = {issue.field for issue in issues if issue.code == "text_too_long"}
    out: list[DraftWarning] = []
    for index, part in enumerate(parts):
        addressed = f"parts[{index}].text"
        length = x_weighted_length(part)
        if length <= X_FREE_LIMIT or addressed in blocked:
            continue
        out.append(
            DraftWarning(
                field=addressed,
                code="over_280",
                message=(
                    f"Part {index + 1} is {length} characters as X counts them; X publishes "
                    f"over {X_FREE_LIMIT} only for Premium accounts"
                ),
            )
        )
    return out


def _media_expiry_warnings(
    post: Post, media: list, *, now: datetime | None = None
) -> list[DraftWarning]:
    """Expiry is a property of the file, not of the target platform.

    So this runs with or without a connection — a draft whose image disappears
    on Thursday is worth saying even when no account is chosen yet.
    """
    from app.services.publish_media_preflight import media_by_part

    if not media:
        return []
    deadline = (now or datetime.now(timezone.utc)) + MEDIA_EXPIRY_WARNING_WINDOW
    out: list[DraftWarning] = []
    for index, items in enumerate(media_by_part(post, media)):
        for item in items:
            if item.expires_at is None or item.expires_at > deadline:
                continue
            out.append(
                DraftWarning(
                    field=f"media.parts[{index}]",
                    code="media_expiring",
                    message=(
                        f"Media {item.id} expires at "
                        f"{item.expires_at.isoformat()} — publish or re-upload "
                        "before then"
                    ),
                )
            )
    return out


def _x_settings_warnings(post: Post, conn: SocialConnection) -> list[DraftWarning]:
    """``community_id`` sanity — an X-only setting (``PLATFORM_ALLOWED_SETTINGS``).

    There is deliberately NO ``share_with_followers`` warning. ``crud.create_draft``
    writes the flag into ``per_connection_settings`` on every create with a
    connection and both the schema and the composer default it to ``True``, so a
    "set without a community" warning would ride along on nearly every web draft.
    X simply ignores the flag when no ``community_id`` is sent
    (``x_connector_publish`` only forwards it inside the community branch), so
    nothing goes wrong and there is nothing to say.
    """
    out: list[DraftWarning] = []
    settings = effective_connection_settings(post, conn.id)
    community_id = settings.get("community_id")
    if community_id is not None and not str(community_id).strip().isdigit():
        out.append(
            DraftWarning(
                field="settings.community_id",
                code="community_id_not_numeric",
                message=(
                    "community_id is not numeric; X community ids are numeric "
                    "strings and the publish will be refused by X"
                ),
            )
        )
    return out


def validate_draft(
    db: Session, post: Post, conn: SocialConnection | None = None
) -> DraftValidation:
    """Structural + platform checks for one draft. See the module docstring."""
    from app.services.publish_media_preflight import (
        collect_media_issues,
        uploaded_post_media,
    )

    issues: list[Issue] = []
    warnings: list[DraftWarning] = []
    # Loaded once and handed to both consumers: the media issues and the expiry
    # warnings need the same rows, and this runs on every draft read.
    media = uploaded_post_media(db, post)

    if conn is None:
        # No target account: the platform rules are unknowable, so only the
        # part-count/blank-text checks run. Media expiry is not a
        # platform rule, so it still does.
        issues.extend(collect_structural_part_issues(canonical_post_parts(post)))
        warnings.append(
            DraftWarning(
                field="connection_id",
                code="no_target_account",
                message="No target account: X rules not checked",
            )
        )
        warnings.extend(_media_expiry_warnings(post, media))
        return DraftValidation(ok=not issues, issues=issues, warnings=warnings)

    parts = effective_post_parts(post, conn)
    # ``require_publish_permissions=True``: this reports what a real publish
    # would refuse, and a publish through this connection needs them.
    issues.extend(collect_part_issues(post, conn, parts))
    issues.extend(collect_media_issues(db, post, [conn], media=media))

    if conn.platform == "x":
        warnings.extend(_over_x_limit_warnings(parts, issues, conn))
        warnings.extend(_x_settings_warnings(post, conn))
    warnings.extend(_media_expiry_warnings(post, media))

    return DraftValidation(ok=not issues, issues=issues, warnings=warnings)
