"""Current email preferences plus append-only change history."""

from __future__ import annotations

from typing import Mapping, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.email_preference_change import EmailPreferenceChange
from app.models.user import User

PREFERENCE_FIELDS = frozenset(
    {
        "onboarding_enabled",
        "digest_enabled",
        "alerts_enabled",
        "product_alerts_enabled",
        "retention_enabled",
        "news_enabled",
        "telegram_enabled",
    }
)
# What "unsubscribe from all marketing" is allowed to reach.
#
# `product_alerts_enabled` is deliberately NOT in here. That stream carries the
# result of something the user explicitly asked for (their audit finished, their
# scan finished) or a fault report about their own account (a connection died, a
# post failed to publish) — none of which is marketing, so a bulk marketing
# opt-out must not mute it. Product alerts are dropped only by their own
# per-category footer link or the settings toggle.
#
# `alerts_enabled` is not here either: it is the pre-split combined column, no
# campaign carries CATEGORY_ALERTS any more, so flipping it recorded a
# preference change for a toggle nobody sees and no sender reads.
MARKETING_FIELDS = (
    "onboarding_enabled",
    "digest_enabled",
    "retention_enabled",
    "news_enabled",
)


def accepts_marketing(prefs: EmailNotificationPreferences) -> bool:
    """Whether this user still tolerates promotional mail at all.

    The exact inverse of what `disable_all_marketing` writes, and deliberately
    defined next to `MARKETING_FIELDS` so the writer and the reader cannot
    drift: one click on "Unsubscribe from all" turns every field below off, so
    "at least one still on" is the only honest reading of "has not opted out of
    marketing".

    Senders need this on top of the per-category check because a letter's
    CATEGORY and its MESSAGE_CLASS answer different questions. `product_alerts`
    is a category the bulk opt-out spares on purpose — it carries results the
    user asked for and faults on their own account — but a campaign filed under
    it can still be promotional, and a promotional letter has to honour the
    marketing opt-out whichever drawer it lives in. See
    `lifecycle_emails.sender._marketing_allowed`.
    """
    return any(bool(getattr(prefs, field, False)) for field in MARKETING_FIELDS)


def ensure_preferences(db: Session, user_id) -> EmailNotificationPreferences:
    prefs = (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == user_id)
        .first()
    )
    if prefs is None:
        prefs = EmailNotificationPreferences(user_id=user_id)
        db.add(prefs)
        db.flush()
    return prefs


def _expanded_updates(updates: Mapping[str, bool]) -> dict[str, bool]:
    expanded = {key: bool(value) for key, value in updates.items()}
    unknown = set(expanded) - PREFERENCE_FIELDS
    if unknown:
        raise ValueError(f"Unknown email preference(s): {', '.join(sorted(unknown))}")

    # Old clients still own a single Alerts toggle, and nothing reads
    # `alerts_enabled` any more (no campaign carries CATEGORY_ALERTS), so an
    # explicit send of it has to be translated or it silently does nothing. It
    # resolves to the stream that inherited the operational half — the same
    # mapping the unsubscribe route applies to `?type=alerts` links sitting in
    # already-delivered footers. The column itself is still written: the client
    # sent that field and reads it back.
    #
    # The reverse derivation is gone. Recomputing `alerts_enabled` from an
    # explicit product/retention opt-out wrote a change row for a preference the
    # user never saw and no sender consults — 241 such rows in production.
    if "alerts_enabled" in expanded:
        expanded.setdefault("product_alerts_enabled", expanded["alerts_enabled"])

    return expanded


def apply_preference_updates(
    db: Session,
    prefs: EmailNotificationPreferences,
    updates: Mapping[str, bool],
    *,
    source: str,
    reason: Optional[str] = None,
    provider_event_id: Optional[str] = None,
    policy_version: Optional[str] = None,
) -> list[EmailPreferenceChange]:
    changes: list[EmailPreferenceChange] = []
    for field, enabled in _expanded_updates(updates).items():
        previous = bool(getattr(prefs, field))
        if previous == enabled:
            continue
        setattr(prefs, field, enabled)
        change = EmailPreferenceChange(
            user_id=prefs.user_id,
            preference=field,
            old_enabled=previous,
            new_enabled=enabled,
            source=source,
            reason=reason,
            provider_event_id=provider_event_id,
            policy_version=policy_version,
        )
        db.add(change)
        changes.append(change)
    return changes


def disable_all_marketing(
    db: Session,
    prefs: EmailNotificationPreferences,
    *,
    source: str,
    reason: Optional[str] = None,
    provider_event_id: Optional[str] = None,
) -> list[EmailPreferenceChange]:
    return apply_preference_updates(
        db,
        prefs,
        {field: False for field in MARKETING_FIELDS},
        source=source,
        reason=reason,
        provider_event_id=provider_event_id,
    )


def disable_marketing_for_email(
    db: Session,
    email: str,
    *,
    source: str,
    reason: str,
    provider_event_id: Optional[str] = None,
) -> list[EmailPreferenceChange]:
    normalized = (email or "").strip().lower()
    if not normalized:
        return []
    user = (
        db.query(User)
        .filter(func.lower(User.email) == normalized)
        .first()
    )
    if user is None:
        return []
    prefs = ensure_preferences(db, user.id)
    return disable_all_marketing(
        db,
        prefs,
        source=source,
        reason=reason,
        provider_event_id=provider_event_id,
    )
