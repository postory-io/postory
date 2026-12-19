"""One write of a formatted board post onto its saved draft, for every format surface.

The chat card's Format (``graph/format_post``), the agent's format actions, the
``/fix-format`` skill's fast path and any later board formatter write a post they
formatted through here, never through ``edit_drafts.write_saved_drafts`` (which checks
the version the turn read at its start, and settles a refusal its own way):
a format takes ~2 s of model time, and a save made meanwhile in the Calendar composer or
by an AI app must win.

Contract — sync, one DB session (call from a worker thread)::

    captured = capture(db, user, post)        # before the model call
    ...                                       # the model formats a copy of the post
    result = write_formatted(db, user, state, post, formatted, captured)
    if result.code == card_change.CARD_CHANGED:
        ...                                   # saved elsewhere since: nothing written

:func:`capture` reads the card's saved draft (``sessions/posts.card_draft``: still a
draft or scheduled, else none) and its ``posts.guards.edit_version``; ``card`` is the
draft as board fields (``draft_pull.draft_card``) for the caller to pull onto the board
first (``draft_pull.apply_pull``), so the text it formats is the draft's. A card never
saved has no draft: — formatting it changes the board alone, it never
becomes a draft.

:func:`write_formatted` is the card's write path (``card_change.write_card_change``):
the draft's post lock, ``refuse_unless_edit_version`` against the captured version, the
draft written by ``update_session_draft`` (text, parts, each account's version), the
shadow's settings mirrored; a card with no draft is ``ok`` at once. A captured draft no
longer there (deleted, archived or published since the capture) is :data:`DRAFT_GONE`:
the card write skips its version check on a missing draft and would answer ``ok`` with no
draft written. Its result is the card change's (``ok`` with the post carrying
``saved_revision``, or a refusal code: ``card_changed``, ``publishing``, ``save_refused``…);
nothing is committed on a refusal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from app.models.user import User
from app.services.sessions.card_change import OK, CardChange, CardChangeResult, write_card_change

#: The captured draft is no longer a draft (deleted, archived or published): nothing written.
DRAFT_GONE = "draft_gone"


@dataclass(frozen=True)
class FormatCapture:
    """The card's saved draft as the format read it: none for a card never saved."""

    draft_id: Optional[str] = None
    edit_version: Optional[str] = None
    #: The draft as board fields (``draft_pull.draft_card``), keyed for ``apply_pull`` by the caller.
    card: Optional[dict] = None


def capture(db, user: User, post: Mapping[str, Any]) -> FormatCapture:
    """The card's saved draft and its edit version, before the model call (module docstring)."""
    from app.services.posts.guards import edit_version
    from app.services.sessions.draft_pull import draft_card
    from app.services.sessions.posts import card_draft

    draft = card_draft(db, user, dict(post))
    if draft is None:
        return FormatCapture()
    return FormatCapture(str(draft.id), edit_version(draft), draft_card(draft))


def write_formatted(db, user: User, state: Mapping[str, Any], before: Mapping[str, Any],
                    after: Mapping[str, Any], captured: FormatCapture, *, commit: bool = True) -> CardChangeResult:
    """``after`` (the board post as formatted) written as the card writes it, onto the captured
    draft only; ``ok`` with the post to stage, else the refusal (module docstring). A card never
    saved writes nothing here: its format is staged on the board as any chat edit is.
    ``commit`` False: an ``ok`` write is flushed and left to the caller's commit (the credit's
    status rides in the same transaction, ``format_post._write``)."""
    import uuid

    from app.services.posts.locking import lock_post
    from app.services.sessions.posts import card_draft

    if captured.draft_id is None:
        return CardChangeResult(OK, post=dict(after))
    # The draft's row lock first (held to the write's commit): a delete or archive lands
    # before it or after the write, never between this check and the write.
    if not lock_post(db, user.id, uuid.UUID(captured.draft_id)):
        db.rollback()
        return CardChangeResult(DRAFT_GONE)
    draft = card_draft(db, user, dict(after))
    if draft is None or str(draft.id) != captured.draft_id:
        db.rollback()
        return CardChangeResult(DRAFT_GONE)
    change = CardChange(
        post_id=str(after.get("id")), post=dict(after), before=dict(before), accounts=[], dropped=[],
        draft_id=captured.draft_id, edit_version=captured.edit_version,
    )
    return write_card_change(db, user, state, change, commit=commit)


__all__ = ["DRAFT_GONE", "FormatCapture", "capture", "write_formatted"]
