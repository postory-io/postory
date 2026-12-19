"""A Set made or changed from its fields, with no post: "add my Bluesky to the launch set",
"a new set of my X and LinkedIn". ``mcp/set_ops.run_save`` calls it for an AI app, the API v1 and the chat.

Only what the call sent changes (:class:`SetChanges`: None keeps). What comes out is judged and read back as the
composer's "Save as set" is: a draft of it is written inside a savepoint (``posts_service.create_post``, every check
of a saved draft), taken by ``post_sets.snapshot``, and rolled back, so no post is ever made and there is no second
validator. What the Set already held and its accounts no longer take (a thread, a first comment) stays in the Set and
is left off when it is used, as ever (``post_sets.fitting_parts``, ``takes_comment``); a disconnected account stays
until the call leaves it out. The Auto-plug is kept as it is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.post_set import MAX_SET_ACCOUNTS, PostSet
from app.schemas.post_set import PostSetContent, SetAccount
from app.services import post_sets
from app.services.coded_http_error import CodedHTTPException


@dataclass(frozen=True)
class SetChanges:
    """What a call sent; None: not sent. ``[]`` parts or labels and a blank comment clear."""

    account_ids: Optional[list[UUID]] = None
    #: ``{account: {field: value}}``: only the fields sent change, null clears one.
    settings: Optional[dict[UUID, dict]] = None
    parts: Optional[list[str]] = None
    first_comment: Optional[str] = None
    first_comment_delay_seconds: Optional[int] = None
    labels: Optional[list[str]] = None

    def __bool__(self) -> bool:
        return any(getattr(self, name) is not None for name in self.__dataclass_fields__)


def save(
    db: Session, user, name: Optional[str], changes: SetChanges, *, set_id=None, replace: bool = False,
    surface: str = "web",
) -> PostSet:
    """The Set ``set_id`` with ``changes`` (and ``name``, renamed), or with no ``set_id`` a new Set ``name`` —
    ``replace``: in place of the user's Set of that name. Commits."""
    row = None
    if set_id is not None:
        row = post_sets.get_set(db, user.id, set_id)
        db.refresh(row, with_for_update=True)  # two edits at once: the second reads the first's
    content = _applied(db, user, post_sets.content_of(row) if row is not None else None, changes)
    return post_sets.store(db, user.id, name, content, row=row, replace=replace, surface=surface)


def _applied(db: Session, user, base: Optional[PostSetContent], changes: SetChanges) -> PostSetContent:
    from app.services import post_labels
    from app.services.post_variants import merge_platform_settings

    held = {str(acc.connection_id): acc for acc in base.accounts} if base else {}
    ids = list(dict.fromkeys(str(i) for i in changes.account_ids)) if changes.account_ids is not None else list(held)
    if not ids:
        raise CodedHTTPException(422, "A set needs at least one account.", code=post_sets.SET_NO_ACCOUNTS)
    if len(ids) > MAX_SET_ACCOUNTS:
        raise CodedHTTPException(
            422, f"A set holds at most {MAX_SET_ACCOUNTS} accounts; this has {len(ids)}.",
            code=post_sets.SET_TOO_MANY_ACCOUNTS, fields={"limit": MAX_SET_ACCOUNTS, "accounts": len(ids)},
        )
    live = post_sets.connections(db, user.id, [UUID(i) for i in ids])
    sent = {str(cid): values for cid, values in (changes.settings or {}).items()}
    unknown = [i for i in ids if i not in live and i not in held] + [i for i in sent if i not in ids or i not in live]
    if unknown:
        raise CodedHTTPException(404, "That account isn't one of your connected accounts in this set.",
                                 code="not_found", fields={"connection_id": unknown[0]})

    settings = {i: dict(held[i].settings) if i in held else {} for i in ids if i in live}
    if sent:
        settings = merge_platform_settings(
            settings, {i: _input(values).model_dump(exclude_unset=True) for i, values in sent.items()},
            platforms={i: live[i].platform for i in live},
        )
    parts = list(changes.parts) if changes.parts is not None else list(base.parts) if base else []
    if not any(text.strip() for text in parts):
        parts = []
    comment = changes.first_comment if changes.first_comment is not None else base.first_comment if base else None
    comment = comment if (comment or "").strip() else None
    delay = changes.first_comment_delay_seconds
    if delay is None and base:
        delay = base.first_comment_delay_seconds
    labels = list(base.labels) if base else []
    if changes.labels is not None:
        labels = post_labels.check_names(db, user.id, changes.labels)

    kept = {}
    if live:
        accounts = [live[i] for i in ids if i in live]
        kept = _as_a_draft(
            db, user, accounts, {i: values for i, values in settings.items() if values and i in live},
            parts if changes.parts is not None else post_sets.fitting_parts(accounts, parts),
            comment if changes.first_comment is not None or post_sets.takes_comment(accounts) else None, delay,
        )
    return PostSetContent(
        accounts=[kept.get(i) or held[i] for i in ids],
        parts=parts,
        first_comment=comment,
        first_comment_delay_seconds=delay if comment else None,
        labels=labels,
        plug=base.plug if base else None,
    )


def _input(values: dict):
    from app.schemas.post import ConnectionPlatformSettingsInput

    return ConnectionPlatformSettingsInput(**values)


def _as_a_draft(db: Session, user, accounts: list, settings: dict, parts: list[str], comment: Optional[str],
                delay: Optional[int]) -> dict[str, SetAccount]:
    """Each account as the snapshot of such a draft holds it; the draft itself is rolled back (module docstring)."""
    from app.schemas.post import CreatePostRequest, PartInput
    from app.services import posts as posts_service

    texts = parts or [""]
    fields: dict[str, Any] = {}
    if comment:
        fields["first_comment"] = comment
        if delay is not None:
            fields["first_comment_delay_seconds"] = delay
    request = CreatePostRequest(
        content=texts[0], parts=[PartInput(content=text) for text in texts], social_connection_id=accounts[0].id,
        connection_platform_settings={UUID(i): _input(values) for i, values in settings.items()}, **fields,
    )
    trial = db.begin_nested()
    try:
        created = posts_service.create_post(
            db, user, request, created_via="web", commit=False,
            target_connection_ids=[c.id for c in accounts] if len(accounts) > 1 else None,
        )
        snap = post_sets.snapshot(db, user.id, created.post)
    finally:
        trial.rollback()
    return {str(acc.connection_id): acc for acc in snap.accounts}


__all__ = ["SetChanges", "save"]
