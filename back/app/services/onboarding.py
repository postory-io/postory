"""Onboarding checklist — one list for every account, its done-ness from real rows.

The journey is three steps: connect an account, ship a first post, connect an
AI app. Home's "Get Postory ready" (``front/src/components/start/band/setupSteps.ts``
over ``GET /api/home/setup``) shows those and the writing style; the AI app and
the writing style are optional there and the user may skip them (
``SKIPPABLE_KEYS``, each stored as ``"skipped"`` under its key). /welcome
asks the user nothing about themselves, so there is no
per-goal track.

Two shapes here are load-bearing:

* **Item ids are wire ids.** ``connect_account``, ``first_post`` and
  ``connect_ai`` keep their keys: every user's ``onboarding_checklist`` stores
  skip/done state under them.
* **Old stored keys are inert.** ``intent``/``intents`` and ``lifecycle_goal``
  from the old goal question stay in old rows, never read here (the lifecycle
  scheduler reads ``lifecycle_goal`` read-only and defaults when it is absent).
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User
from app.schemas.onboarding import OnboardingItemResponse, OnboardingStatusResponse

#: Where the ``connect_ai`` step opens: AI apps → Connect. Mirrors
#: ``CONNECT_TAB_HREF`` in ``front/src/components/mcp/guide.ts``.
CONNECT_AI_TARGET = "/ai-apps?tab=connect"

#: The one checklist, in Home's order. ``stage`` "value" marks the steps whose
#: first completion is the user's first real result (``first_value_reached``).
ONBOARDING_ITEMS = [
    {
        "key": "connect_account",
        "label": "Connect an account",
        "description": "Postory posts there for you.",
        "action_type": "modal",
        "action_target": "connect_account",
        "cta": "Connect",
        "stage": "setup",
    },
    {
        "key": "first_post",
        "label": "Your first post",
        "description": "Say the topic. The agent writes it.",
        "action_type": "navigate",
        "action_target": "/app",
        "cta": "Write",
        "stage": "value",
    },
    {
        "key": "connect_ai",
        "label": "Connect ChatGPT or Claude",
        "description": "Schedule from the AI you use.",
        "action_type": "navigate",
        "action_target": CONNECT_AI_TARGET,
        "cta": "Connect",
        "stage": "value",
    },
]

#: Every key the list carries — what a step-scoped route accepts.
ALL_ITEM_KEYS = frozenset(item["key"] for item in ONBOARDING_ITEMS)

#: What skip and unskip accept: Home's optional steps only — the AI app (the
#: journey's ``connect_ai``) and the writing style (``writing_style``, Home's alone,
#: which the journey does not count). An account and a first post are never skipped.
SKIPPABLE_KEYS = frozenset({"connect_ai", "writing_style"})

# Checklist keys this module owns besides the per-item done/skipped values.
FIRST_VALUE_AT_KEY = "first_value_at"
FIRST_VALUE_KEY_KEY = "first_value_key"


def _response_item(
    item_def: dict, *, done: bool, skipped: bool
) -> OnboardingItemResponse:
    return OnboardingItemResponse(
        key=item_def["key"],
        done=done,
        skipped=skipped,
        label=item_def["label"],
        description=item_def["description"],
        action_type=item_def["action_type"],
        action_target=item_def["action_target"],
        cta=item_def.get("cta", ""),
        cost=item_def.get("cost"),
        cost_from=bool(item_def.get("cost_from", False)),
        stage=item_def.get("stage"),
    )


def _exists(db: Session, query) -> bool:
    return bool(db.query(query.exists()).scalar())


def _has_connection(db: Session, user: User) -> bool:
    """The user connected an account on any network."""
    from app.models.social_connection import SocialConnection

    return _exists(db, db.query(SocialConnection.id).filter(SocialConnection.user_id == user.id))

def connect_ai_via(db: Session, user: User) -> tuple[Optional[str], Optional[bool]]:
    """How the user's AI is linked: ``"app"``, ``"key"`` or ``None`` (not yet),
    and for a key whether one used key may publish (``postory:publish``).

    ``"app"``: a live AI-app grant. ``"key"``: a live key grant that made one
    successful call. The welcome's last screen speaks to the one it was.

    Consent creates an AI app's authority row, so the grant alone proves it. A
    ``pst_`` key (``models/api_key.py``) is created in one click
    and proves nothing until an agent used it: its first ``ok`` tool call in
    the audit trail does (``last_used_at`` is touched by failed calls too;
    SETTINGS/AUTH rows — the key's own creation among them — are no call). A
    guide visit, import, or a manually stored checklist flag never counts.
    """
    from app.mcp.registry import ToolClass
    from app.mcp.scopes import SCOPE_PUBLISH
    from app.models.mcp_oauth import McpAuditEvent, McpOAuthGrant

    live = (
        McpOAuthGrant.user_id == user.id,
        McpOAuthGrant.revoked_at.is_(None),
        McpOAuthGrant.token_version == (user.token_version or 0),
    )
    if _exists(db, db.query(McpOAuthGrant.id).filter(*live, McpOAuthGrant.kind == "oauth")):
        return "app", None
    used_scopes = (
        db.query(McpOAuthGrant.scopes)
        .filter(
            *live,
            McpOAuthGrant.kind != "oauth",
            db.query(McpAuditEvent.id)
            .filter(
                McpAuditEvent.grant_id == McpOAuthGrant.id,
                McpAuditEvent.user_id == user.id,
                McpAuditEvent.status == "ok",
                McpAuditEvent.tool_class.in_([c.value for c in ToolClass]),
            )
            .exists(),
        )
        .all()
    )
    if not used_scopes:
        return None, None
    return "key", any(SCOPE_PUBLISH in (scopes or []) for (scopes,) in used_scopes)


def first_post_done(db: Session, user: User) -> bool:
    """A post that shipped: queued in the calendar or published outright.

    One step for two ways of shipping a post — either proves the loop, so a
    user who publishes straight away is not left with a step they already did
    in spirit. The journey's ``first_post`` and the start page's setup card
    (``home_dashboard/setup.py``) both read it.
    """
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost

    return _exists(db, db.query(ScheduledPost.id).filter(ScheduledPost.user_id == user.id)) or _exists(
        db, db.query(Post.id).filter(Post.user_id == user.id, Post.status == "archived")
    )


def _evaluate_items(
    db: Session, user: User
) -> tuple[list[OnboardingItemResponse], tuple[Optional[str], Optional[bool]]]:
    """Evaluate all onboarding items for the given user, and how their AI is
    linked (``connect_ai_via``)."""
    checklist = user.onboarding_checklist or {}
    items: list[OnboardingItemResponse] = []
    ai_link: tuple[Optional[str], Optional[bool]] = (None, None)

    for item_def in ONBOARDING_ITEMS:
        key = item_def["key"]
        skipped = checklist.get(key) == "skipped"

        if key == "connect_account":
            # Any network: every one of them is posted to (the Home card's count too).
            done = _has_connection(db, user)
        elif key == "connect_ai":
            ai_link = connect_ai_via(db, user)
            done = ai_link[0] is not None
        elif key == "first_post":
            done = first_post_done(db, user)
        else:
            done = False

        items.append(
            _response_item(
                item_def,
                done=bool(done),
                skipped=skipped and not done,
            )
        )

    return items, ai_link


def _next_key(items: list[OnboardingItemResponse]) -> Optional[str]:
    """The one step the journey surfaces point at: first neither done nor skipped."""
    return next((i.key for i in items if not i.done and not i.skipped), None)


def _stamp_first_value(db: Session, user: User, items: list[OnboardingItemResponse]) -> None:
    """Fire ``first_value_reached`` once per user, when the first ``value`` step
    (``first_post`` or ``connect_ai``) is done.

    The stamp lives in the checklist, so it fires once. Re-read under a row lock
    before stamping: two tabs polling the status must not both emit.
    """
    if (user.onboarding_checklist or {}).get(FIRST_VALUE_AT_KEY):
        return
    reached = next((i for i in items if i.stage == "value" and i.done), None)
    if reached is None:
        return

    db.refresh(user, with_for_update=True)
    checklist = dict(user.onboarding_checklist or {})
    if checklist.get(FIRST_VALUE_AT_KEY):
        db.commit()  # release the row lock
        return
    checklist[FIRST_VALUE_AT_KEY] = datetime.now(timezone.utc).isoformat()
    checklist[FIRST_VALUE_KEY_KEY] = reached.key
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)

    from app.services.analytics import capture as analytics_capture

    analytics_capture(
        distinct_id=user.id,
        event="first_value_reached",
        properties={"key": reached.key},
    )


def get_onboarding_status(db: Session, user: User) -> OnboardingStatusResponse:
    """Get the full onboarding status for a user.

    A finished checklist short-circuits with no query. A hidden one (*Skip all*)
    does not: it is stamped so nothing nags, but the real item states come back
    for the header's quiet "Setup · 1/5" way back in (``show_onboarding``).
    """
    checklist = user.onboarding_checklist or {}
    skipped_all = bool(checklist.get("skipped_all"))

    # Early return if already completed.
    if user.onboarding_completed_at and not skipped_all:
        items = [
            _response_item(item_def, done=True, skipped=False)
            for item_def in ONBOARDING_ITEMS
        ]
        return OnboardingStatusResponse(
            completed=True,
            items=items,
            completed_count=len(items),
            skipped_count=0,
            total=len(items),
            next_key=None,
        )

    items, (ai_via, ai_key_can_publish) = _evaluate_items(db, user)
    _stamp_first_value(db, user, items)
    completed_count = sum(1 for i in items if i.done)
    skipped_count = sum(1 for i in items if i.skipped)

    # Auto-complete onboarding if all items are done or skipped
    all_resolved = all(i.done or i.skipped for i in items)
    if all_resolved and not user.onboarding_completed_at:
        user.onboarding_completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user)

    return OnboardingStatusResponse(
        completed=all_resolved or bool(user.onboarding_completed_at),
        items=items,
        completed_count=completed_count,
        skipped_count=skipped_count,
        total=len(items),
        next_key=_next_key(items),
        ai_connected_via=ai_via,
        ai_key_can_publish=ai_key_can_publish,
    )


def skip_onboarding_step(db: Session, user: User, step: str) -> None:
    """Mark an onboarding step as skipped (under the row lock, as ``set_onboarding_flag``)."""
    db.refresh(user, with_for_update=True)
    checklist = dict(user.onboarding_checklist or {})
    checklist[step] = "skipped"
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)


def unskip_onboarding_step(db: Session, user: User, step: str) -> None:
    """Undo a skip on an onboarding step; nothing to undo writes nothing."""
    if (user.onboarding_checklist or {}).get(step) != "skipped":
        return
    db.refresh(user, with_for_update=True)
    checklist = dict(user.onboarding_checklist or {})
    checklist.pop(step, None)
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)


def complete_onboarding_step(db: Session, user: User, step: str) -> None:
    """Mark an onboarding step as done."""
    checklist = dict(user.onboarding_checklist or {})
    checklist[step] = "done"
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)


def skip_all_onboarding(db: Session, user: User) -> None:
    """Hide the journey: stamp ``completed_at`` so nothing nags, and record
    ``skipped_all`` — dismissed, not finished — so ``show_onboarding`` undoes it.
    """
    checklist = dict(user.onboarding_checklist or {})
    checklist["skipped_all"] = True
    user.onboarding_checklist = checklist
    user.onboarding_completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)


def show_onboarding(db: Session, user: User) -> None:
    """Undo either dismissal. A Home-only hide never changed completion."""
    db.refresh(user, with_for_update=True)
    checklist = dict(user.onboarding_checklist or {})
    if checklist.pop("skipped_all", None):
        user.onboarding_completed_at = None
    checklist.pop("start_hidden_setup", None)
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)


def set_onboarding_flag(db: Session, user: User, flag: str, value: bool | str) -> None:
    """Set a metadata flag in the onboarding checklist dict (True, or a time as ISO 8601).

    The row is re-read under a lock first: the column is written whole, so two
    flags set at once (the start band hides a block while it dates another)
    would otherwise each write the dict they read and lose the other's key.
    """
    db.refresh(user, with_for_update=True)
    checklist = dict(user.onboarding_checklist or {})
    checklist[flag] = value
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)


def increment_sessions_created(db: Session, user: User) -> int:
    """Increment the sessions_created counter. Returns new count.

    No longer a checklist item — a chat session is not a shipped post — but the
    counter still feeds journey/lifecycle targeting, so it keeps ticking.

    *Skip all* stamps ``onboarding_completed_at`` too, so keying the stop off
    that alone froze the counter for everyone who merely dismissed the
    launcher — exactly the people lifecycle targeting is for.
    """
    checklist = dict(user.onboarding_checklist or {})
    if user.onboarding_completed_at and not checklist.get("skipped_all"):
        return checklist.get("sessions_created", 0)

    count = checklist.get("sessions_created", 0) + 1
    checklist["sessions_created"] = count
    user.onboarding_checklist = checklist
    db.commit()
    db.refresh(user)
    return count
