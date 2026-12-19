"""The agent's setup change on one board post, all or nothing, through the card's write path.

A setup change is what the card's own controls change: the accounts a post goes to,
which text an account uses (its own version, or back to the shared text), and each
account's network settings. It is an ``UpdateSessionPostRequest`` with setup fields
only — ``target_connection_ids``, ``social_connection_id``,
``connection_content_overrides``, ``connection_parts_overrides``,
``connection_platform_settings`` and the main account's ``topic_tag`` /
``community_id`` / ``share_with_followers`` / ``is_ghost``. Text (``post``,
``parts``) and time (``event_date``) are EDIT's and SCHEDULE's: passing one is a
caller bug (``ValueError``).

Contract — sync, one DB session (call from a worker thread), in this order::

    change = build_card_change(db, user, state, post_id, request)     # (a)
    if isinstance(change, CardChangeResult):                           # refused: change.code
        ...
    verdict = validate_card_change(db, user, state, change)            # (b)
    if not verdict.ok:                                                 # refused: verdict.code, .fields
        ...
    for row in change.queued_dropped:                                  # (c) S2b, D8: cancel each
        ...                                                            #     (publish/cancel commits)
    result = write_card_change(db, user, state, change)                # (d)
    if result.ok:                                                      # (e) only now
        state["posts"] = board_with(state, result.post)

or :func:`apply_card_change` runs (a)-(d), with (c) as its ``before_write(change)``.

(a) :func:`build_card_change` reads the board post from ``state["posts"]`` (a staged
edit, ``_pending_update:<id>``, must be on the board first:
``edit_first.apply_staged_edits``; else ``staged_edit``), pulls its saved draft onto
a copy as the card PUT does (``draft_pull``), and applies the request with the card
PUT's own core (``card_edit.apply_card_edit``: ownership, sent versions, the version
and settings merges, the ticked accounts). ``state`` is never written.

(b) :func:`validate_card_change` dry-runs the save in a SAVEPOINT it rolls back: an
account the change takes off that already went out or is going out
(``account_sent``), then the saved draft's own save (``update_session_draft``:
mid-publish 409, ``check_multipart_targets``, settings, comment and plug checks), then
the schedule check (``refuse_undeliverable_schedule``) of the queued deliveries of the
accounts left — a delivery of an account being taken off is the cancel's in (c), not
checked. Nothing is committed and no delivery changes. A card never saved (no draft)
has no save to dry-run: only its shadow's deliveries are checked (``publishing`` while
one is in flight, ``posts.guards.refuse_if_mid_publish``) — the row the publisher reads.

(d) :func:`write_card_change` writes the card as the card PUT does: its shadow's
settings columns (``posts.mirror_shadow_settings``, refused ``publishing`` while a
delivery of the shadow is in flight) and its saved draft through
``update_session_draft`` (removed settings cleared there) — under the
draft's post lock, refused ``card_changed`` when a save (the Calendar's, an AI app's)
changed the draft since (a): ``CardChange.edit_version``, ``posts.guards.edit_version``
taken there — then commits
(``commit=False``: flushes). A refusal rolls the session back and returns its code;
(c)'s cancels are committed by then: the caller re-queues them (D4).

Result codes (``CardChangeResult.code``; ``fields`` carries ids and codes, never prose):

- ``ok``
- ``post_not_found`` — no such post on the board
- ``staged_edit`` — the post has an edit staged this turn not yet on the board
- ``account_not_found`` — an account id that is not the user's (or not an id)
- ``version_sent`` — an own-text change for an account the post went out to (409)
- ``account_sent`` — taking off an account it went out or is going out to; ``fields.connection_ids``
- ``publishing`` — a delivery of the post is publishing now (409)
- ``card_changed`` — the saved draft was saved elsewhere between (a) and (d) (409 ``post_changed``)
- ``multipart_unsupported`` — parts an account left can never take; ``fields.network``, ``.connection_id``
- ``settings_invalid`` — a network setting its model refuses; ``fields.platform``, ``.errors``
- ``parts_invalid`` — an own parts version the merge refuses
- ``undeliverable`` — a queued delivery of an account left could not take the copy; ``fields.code`` when coded
- ``save_refused`` — any other refusal of the save; ``fields.status``, ``.code``
- ``save_failed`` — an unexpected error (logged); nothing written
"""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from fastapi import HTTPException

from app.models.user import User
from app.schemas.session import UpdateSessionPostRequest
from app.services.sessions import errors

logger = logging.getLogger(__name__)

OK = "ok"
POST_NOT_FOUND = "post_not_found"
STAGED_EDIT = "staged_edit"
ACCOUNT_NOT_FOUND = "account_not_found"
VERSION_SENT = "version_sent"
ACCOUNT_SENT = "account_sent"
PUBLISHING = "publishing"
CARD_CHANGED = "card_changed"
MULTIPART_UNSUPPORTED = "multipart_unsupported"
SETTINGS_INVALID = "settings_invalid"
PARTS_INVALID = "parts_invalid"
UNDELIVERABLE = "undeliverable"
SAVE_REFUSED = "save_refused"
SAVE_FAILED = "save_failed"

_SETUP_FIELDS = {
    "target_connection_ids", "social_connection_id", "connection_content_overrides",
    "connection_parts_overrides", "connection_platform_settings",
    "topic_tag", "community_id", "share_with_followers", "is_ghost",
}
_QUEUED = ("pending", "reminded")


@dataclass
class QueuedDelivery:
    """A queued delivery of an account the change takes off the post — (c) cancels it."""

    scheduled_post_id: str
    connection_id: str
    scheduled_at: Optional[datetime]
    #: ``auto`` or ``reminder``: a cancelled delivery is re-armed in its own mode.
    mode: str = "auto"


@dataclass
class CardChange:
    """(a)'s product. ``post``: the changed board post (a copy); ``before``: the board post
    as it was (the undo record's before-state); ``accounts``: the accounts the changed post
    goes to (main first; none for a post on no account); ``dropped``: those it no longer goes
    to; ``queued_dropped``: their queued deliveries (filled by (b)); ``history``: History
    entries the draft pull owes (both moved: the board's unsaved text) — add them to
    ``state["archived_posts"]`` with the post."""

    post_id: str
    post: dict
    before: dict
    accounts: list[str]
    dropped: list[str]
    draft_id: Optional[str] = None
    #: ``posts.guards.edit_version`` of the saved draft at (a): (d) writes only onto that copy.
    edit_version: Optional[str] = None
    queued_dropped: list[QueuedDelivery] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)


@dataclass
class CardChangeResult:
    """A step's outcome: ``ok`` with the board post to assign (d), or a refusal ``code``."""

    code: str
    post: Optional[dict] = None
    fields: dict[str, Any] = field(default_factory=dict)
    #: (d) ``ok`` on a saved draft: its ``posts.guards.edit_version`` after this write — a chat turn's next
    #: write of it checks that (``edit_drafts.note_draft_version``).
    edit_version: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.code == OK


def _plain(state: Any) -> dict:
    return state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict


def _accounts_of(state: Mapping[str, Any], post: Mapping[str, Any]) -> list[str]:
    """The accounts a board post goes to as its saved draft takes them (``studio_drafts.
    _draft_account_fields``): its main account and each ``target`` mark; none when cleared."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, card_connection_id

    if post.get(ACCOUNTS_CLEARED_KEY):
        return []
    main = card_connection_id(state, post)
    marked = [str(cid) for cid, entry in (post.get("per_connection_settings") or {}).items()
              if isinstance(entry, Mapping) and entry.get("target") is True]
    return list(dict.fromkeys(([str(main)] if main else []) + marked))


def _from_error(exc: Exception, default: str = SAVE_REFUSED) -> CardChangeResult:
    """A refusal as its code (``errors`` classes, or an HTTP refusal's status and ``code``)."""
    from app.services.coded_http_error import DELIVERY_PUBLISHING, POST_CHANGED
    from app.services.threads_util import MULTIPART_UNSUPPORTED as MULTIPART

    if isinstance(exc, (errors.AccountNotFound, errors.VariantAccountsInvalid, errors.VariantAccountsUnavailable)):
        return CardChangeResult(ACCOUNT_NOT_FOUND)
    if isinstance(exc, errors.VersionAlreadySent):
        return CardChangeResult(VERSION_SENT)
    if isinstance(exc, errors.PartsOverrideInvalid):
        return CardChangeResult(PARTS_INVALID)
    if isinstance(exc, errors.SessionServiceError):
        return CardChangeResult(SAVE_REFUSED, fields={"code": type(exc).__name__})
    if isinstance(exc, HTTPException):
        code = getattr(exc, "code", None)
        coded = dict(getattr(exc, "fields", None) or {})
        if code == POST_CHANGED:
            return CardChangeResult(CARD_CHANGED)
        if code == MULTIPART:
            return CardChangeResult(MULTIPART_UNSUPPORTED, fields=coded)
        if code == DELIVERY_PUBLISHING or exc.status_code == 409:
            return CardChangeResult(PUBLISHING, fields={"code": code} if code else {})
        if exc.status_code == 422:
            return CardChangeResult(SETTINGS_INVALID, fields=coded)
        return CardChangeResult(default, fields={"status": exc.status_code, **({"code": code} if code else {})})
    raise exc


def build_card_change(db, user: User, state: Mapping[str, Any], post_id: str,
                      request: UpdateSessionPostRequest) -> CardChange | CardChangeResult:
    """(a) The changed board post, built on a copy (module docstring); a refusal's result."""
    from app.services.posts.guards import edit_version
    from app.services.sessions.card_edit import apply_card_edit
    from app.services.sessions.posts import card_draft

    unsupported = request.model_fields_set - _SETUP_FIELDS
    if unsupported:
        raise ValueError(f"not a setup change: {sorted(unsupported)}")
    plain = _plain(state)
    board = next((p for p in plain.get("posts") or [] if isinstance(p, dict) and p.get("id") == post_id), None)
    if board is None:
        return CardChangeResult(POST_NOT_FOUND)
    staged = plain.get(f"_pending_update:{post_id}")
    if isinstance(staged, dict) and "content" in staged:
        return CardChangeResult(STAGED_EDIT)
    now = datetime.now(timezone.utc)
    post = deepcopy(board)
    draft = card_draft(db, user, post)
    version = edit_version(draft) if draft is not None else None
    history: list[dict] = []
    if draft is not None:
        from app.services.sessions.draft_pull import draft_card, pull_drafts

        pulled, history, _ids = pull_drafts({**plain, "posts": [post]}, {post_id: draft_card(draft)}, now.isoformat())
        post = deepcopy(pulled[0])
    before = deepcopy(post)
    try:
        apply_card_edit(db, user, plain, post, request, draft=draft, now=now)
    except (errors.SessionServiceError, HTTPException) as exc:
        return _from_error(exc)
    accounts = _accounts_of(plain, post)
    dropped = [a for a in _accounts_of(plain, before) if a not in accounts]
    return CardChange(post_id, post, before, accounts, dropped,
                      draft_id=str(draft.id) if draft is not None else None, edit_version=version,
                      history=history)


def validate_card_change(db, user: User, state: Mapping[str, Any], change: CardChange) -> CardChangeResult:
    """(b) The whole change checked by the save's own validators, nothing kept (module
    docstring). Fills ``change.queued_dropped``."""
    from app.services.posts.update import refuse_undeliverable_schedule
    from app.services.sessions.card_edit import card_sent_accounts
    from app.services.sessions.posts import card_draft
    from app.services.studio_drafts import update_session_draft

    draft = card_draft(db, user, change.post) if change.draft_id else None
    sent = card_sent_accounts(db, user, change.post, draft)
    gone = [a for a in change.dropped if sent.get(a) in ("published", "publishing")]
    if gone:
        return CardChangeResult(ACCOUNT_SENT, fields={"connection_ids": gone})
    if draft is None:
        shadow = _shadow(db, user, change)
        if shadow is not None:
            from app.services.posts.guards import refuse_if_mid_publish

            try:
                refuse_if_mid_publish(db, [shadow.id], user.id)
            except HTTPException as exc:
                return _from_error(exc)
        return CardChangeResult(OK, post=change.post)
    rows = _deliveries(db, user, draft.id, _QUEUED)
    change.queued_dropped = [
        QueuedDelivery(str(r.id), str(r.social_connection_id), r.scheduled_at, r.mode or "auto")
        for r in rows if r.social_connection_id and str(r.social_connection_id) not in change.accounts
    ]
    plain = _plain(state)
    savepoint = db.begin_nested()
    try:
        # The save alone first: every pending delivery out of its schedule check.
        pending = [r for r in rows if r.status == "pending"]
        for row in pending:
            row.status = "cancelled"
        db.flush()
        try:
            update_session_draft(db, user, plain, change.post, draft, commit=False)
        except (errors.SessionServiceError, HTTPException) as exc:
            return _from_error(exc)
        # Then the deliveries of the accounts left, as the save leaves the draft.
        left = [r for r in pending if str(r.social_connection_id) in change.accounts]
        for row in left:
            row.status = "pending"
        db.flush()
        try:
            refuse_undeliverable_schedule(db, draft, user.id)
        except HTTPException as exc:
            return _from_error(exc, default=UNDELIVERABLE)
        return CardChangeResult(OK, post=change.post)
    except Exception:
        logger.exception("[CARD_CHANGE] dry run of post %s failed", change.post_id)
        return CardChangeResult(SAVE_FAILED)
    finally:
        savepoint.rollback()


def write_card_change(db, user: User, state: Mapping[str, Any], change: CardChange, *,
                      commit: bool = True) -> CardChangeResult:
    """(d) The card written as the card PUT writes it; ``ok`` with the board post (e) assigns."""
    from app.services.posts.crud import get_post
    from app.services.posts.guards import edit_version, refuse_if_mid_publish, refuse_unless_edit_version
    from app.services.sessions.posts import card_draft, mirror_shadow_settings
    from app.services.studio_drafts import update_session_draft

    post = deepcopy(change.post)
    version = None
    try:
        draft = card_draft(db, user, post) if change.draft_id else None
        if draft is not None:
            # The composer save's own lock and fingerprint: a save since (a) is never overwritten.
            draft, _connection = get_post(db, user, draft.id, for_update=True)
            refuse_unless_edit_version(draft, change.edit_version)
        shadow = _shadow(db, user, change)
        if shadow is not None:
            refuse_if_mid_publish(db, [shadow.id], user.id)
            mirror_shadow_settings(shadow, post)
            shadow.updated_at = datetime.now(timezone.utc)
        if draft is not None:
            update_session_draft(db, user, _plain(state), post, draft, commit=False)
            # The draft now holds this revision: a later Save has nothing to copy.
            post["saved_revision"] = post.get("updated_at")
        if commit:
            db.commit()
        else:
            db.flush()
    except (errors.SessionServiceError, HTTPException) as exc:
        db.rollback()
        return _from_error(exc)
    except Exception:
        logger.exception("[CARD_CHANGE] write of post %s failed", change.post_id)
        db.rollback()
        return CardChangeResult(SAVE_FAILED)
    if draft is not None:
        try:
            db.refresh(draft)
            version = edit_version(draft)
        except Exception:  # noqa: BLE001 — written all the same; the turn's next write of it checks nothing
            logger.exception("[CARD_CHANGE] edit version of post %s not read", change.post_id)
    return CardChangeResult(OK, post=post, edit_version=version)


def apply_card_change(db, user: User, state: Mapping[str, Any], post_id: str,
                      request: UpdateSessionPostRequest, *,
                      before_write: Optional[Callable[[CardChange], None]] = None) -> CardChangeResult:
    """(a)-(d) in one call; ``before_write`` is (c), run only after (b) passed."""
    change = build_card_change(db, user, state, post_id, request)
    if isinstance(change, CardChangeResult):
        return change
    verdict = validate_card_change(db, user, state, change)
    if not verdict.ok:
        return verdict
    if before_write is not None:
        before_write(change)
    return write_card_change(db, user, state, change)


def board_with(state: Mapping[str, Any], post: dict) -> list:
    """``state["posts"]`` with ``post`` in its place (e)."""
    return [post if isinstance(p, dict) and p.get("id") == post.get("id") else p for p in state.get("posts") or []]


def _shadow(db, user: User, change: CardChange):
    """The card's session shadow Post (``db_post_id``), unless it is the saved draft itself; else None."""
    from uuid import UUID

    from app.models.post import Post

    shadow_id = change.post.get("db_post_id")
    if not shadow_id or str(shadow_id) == change.draft_id:
        return None
    try:
        shadow_uuid = UUID(str(shadow_id))
    except (TypeError, ValueError):
        return None
    return db.query(Post).filter(Post.id == shadow_uuid, Post.user_id == user.id).first()


def _deliveries(db, user: User, post_id, statuses) -> list:
    from app.models.scheduled_post import ScheduledPost

    return db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id == post_id,
                                          ScheduledPost.status.in_(statuses)).all()


__all__ = [
    "CardChange", "CardChangeResult", "QueuedDelivery", "apply_card_change", "board_with",
    "build_card_change", "validate_card_change", "write_card_change",
]
