"""``format_post`` — fix and format a draft or a text, for MCP and ``/api/v1``.

The chat card's Format, on the two outside surfaces: one operation, so the rules, the
price and the refusals are the chat's own. The model call is ``services/post_format``
(Haiku, the user's ``fix-format`` skill rules else the built-in ones); the price is the
post assistant's, one ``assistant_credit`` reservation per call:

Changed text is charged only when saved or returned. Unchanged text is free;
errors, timeouts and refused writes charge nothing.

``post_id``: every text of the draft — its text or each thread part, and each account's
own version (``per_connection_settings[id]``: ``parts_override`` part by part, else
``content_override``) — formatted, each against the cap of every account that sends it
(``post_length``; a shared text: the tightest of its accounts): a text that would pass one
formatted keeps its original (``kept_over_limit``). A thread keeps its part boundaries and
every part's media and wait. A draft or a scheduled post is formatted, as the web editor
saves either (a scheduled one keeps its time and deliveries); an archived one is
``conflict``, one being delivered right now ``already_publishing`` (``refuse_if_mid_publish``,
the web save's guard), both refused before any charge. The write is the web save's service,
``posts.update_post``, with ``expect_edit_version`` read before the model call: a save made
meanwhile (the Calendar composer, another app) wins, answered ``draft_changed`` (409) with
nothing written and nothing charged; a post deleted meanwhile is ``not_found``, archived
``conflict``, delivered ``already_publishing``, the same. Nothing to change is answered only
after the post is read again: saved or deleted meanwhile is the same refusal, free. An
MCP-frozen delivery (an AI-approved copy) is never released here (``delivery_rearm``: only the
owner's web edit releases one), so it sends the copy that was approved.

``text`` returns the formatted text without saving. The edit log (``assistant_edit_logs.record_edit``) names the caller ``mcp`` (an AI app's
call at ``/mcp``) or ``api`` (``/api/v1``): metadata only, no content is held for them.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import anyio
import anyio.to_thread

from app.mcp.errors import McpFailure, Unavailable

logger = logging.getLogger(__name__)

ACTIONS = ("fix-format", "format", "grammar")
#: The edit log's callers (``assistant_edit_logs``): an AI app at ``/mcp``, a client of ``/api/v1``.
MCP_CALLER = "mcp"
API_CALLER = "api"


@dataclass(frozen=True)
class Slot:
    """One text: ``("main", i)`` (the text, or thread part i), ``("parts", account, i)`` (that
    account's version, part i) or ``("content", account)`` (its one-text version)."""

    where: tuple
    text: str
    platform: Optional[str] = None
    limit: Optional[int] = None
    #: Every (counting platform, cap) the text must fit: each account that sends it.
    checks: tuple = ()

    def fits(self, text: str) -> bool:
        from app.services.post_length import post_length

        return all(not cap or post_length(platform, text) <= cap for platform, cap in self.checks)


def _slot(where: tuple, text: str, checks: list) -> Slot:
    """A slot formatted against its tightest cap, checked against every one of ``checks``."""
    capped = [c for c in checks if c[1]]
    platform, limit = min(capped, key=lambda c: c[1]) if capped else ((checks[0][0] if checks else None), None)
    return Slot(where, text, platform, limit, tuple(checks))


@dataclass
class Prepared:
    """What the call read before the model call (one thread hop)."""

    user_id: uuid.UUID
    rules: str
    reservation: uuid.UUID
    slots: list[Slot]
    post_id: Optional[uuid.UUID] = None
    edit_version: Optional[str] = None
    segment_ids: list = field(default_factory=list)
    price: float = 0.0


def edit_log_caller(caller) -> str:
    return API_CALLER if getattr(caller, "transport", "mcp") == "rest" else MCP_CALLER


def _price() -> float:
    from app.plans import CREDIT_COST_POST_ASSISTANT

    return float(CREDIT_COST_POST_ASSISTANT)


# ── Reading ──────────────────────────────────────────────────────────────────


def _cap(connection) -> tuple[Optional[str], Optional[int]]:
    """(counting platform, cap) of one account's text, from its network's rules."""
    from app.services.networks.registry import PROVIDERS

    if connection is None:
        return None, None
    provider = PROVIDERS.get(connection.platform or "")
    if provider is None:
        return connection.platform, None
    return connection.platform, provider.text.advise_limit(connection)


def _post_slots(db, user, post, connection) -> tuple[list[Slot], list]:
    """Every text of the draft (module docstring) and its parts' segment ids (part 1: None)."""
    from app.models.social_connection import SocialConnection
    from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY, is_kept_entry

    from app.mcp import draft_accounts

    segments = sorted(post.segments or [], key=lambda s: s.position)
    texts = [post.content or ""] + [s.content or "" for s in segments]
    settings = post.per_connection_settings or {}
    versions = {
        key: entry for key, entry in settings.items()
        if isinstance(entry, dict) and not is_kept_entry(entry)
        and (entry.get(PARTS_OVERRIDE_KEY) or isinstance(entry.get(CONTENT_OVERRIDE_KEY), str))
    }
    # The shared text goes to every account of the post without its own version.
    accounts = draft_accounts.current_targets(db, post) if draft_accounts.is_multi(post) else []
    if connection is not None and all(a.id != connection.id for a in accounts):
        accounts.insert(0, connection)
    shared = [_cap(a) for a in accounts if str(a.id) not in versions]
    slots = [_slot(("main", i), text, shared) for i, text in enumerate(texts)]
    if versions:
        ids = []
        for key in versions:
            try:
                ids.append(uuid.UUID(str(key)))
            except ValueError:
                continue
        owned = {
            str(c.id): c for c in db.query(SocialConnection)
            .filter(SocialConnection.user_id == user.id, SocialConnection.id.in_(ids)).all()
        }
        for key, entry in versions.items():
            account = owned.get(str(key))
            if account is None:
                continue
            own = [_cap(account)]
            own_parts = entry.get(PARTS_OVERRIDE_KEY)
            if isinstance(own_parts, list) and own_parts:
                slots += [_slot(("parts", str(key), i), str(t or ""), own) for i, t in enumerate(own_parts)]
            else:
                slots.append(_slot(("content", str(key)), entry[CONTENT_OVERRIDE_KEY], own))
    return slots, [None] + [s.id for s in segments]


def _reserve(db, user) -> uuid.UUID:
    """The post assistant's credit (``assistant_credit.reserve``); out of credits: ``credit_limit``."""
    from app.services import assistant_credit
    from app.services.plan_limits import LimitExceeded

    try:
        return assistant_credit.reserve(db, user)
    except LimitExceeded as exc:
        if exc.code != "credit_limit":
            raise
        from app.mcp.links import buy_url, credits_way, purchase_links_allowed
        from app.services.plan_limits.credit_gates import credits_remaining

        available = credits_remaining(db, user)
        raise McpFailure(
            f"A format costs {_price():g} credits and this Postory account has fewer left, so nothing was "
            "changed. " + (f"It works once the user {credits_way(user)} at buy_url." if purchase_links_allowed() else ""),
            code="credit_limit",
            credits_needed=_price(),
            credits_available=round(float(available or 0), 2),
            buy_url=buy_url(),
        ) from exc


def require_formattable(db, user, post) -> None:
    """What the web editor's save takes (``PUT /api/posts/{id}``): a draft or a scheduled post,
    none being delivered right now (``refuse_if_mid_publish``: ``already_publishing``). An
    archived post (or any other state) is ``conflict``, as ``update_draft`` answers it."""
    from fastapi import HTTPException

    from app.mcp.drafts_ops import require_editable, require_visible
    from app.services.coded_http_error import DELIVERY_PUBLISHING
    from app.services.posts.guards import refuse_if_mid_publish

    require_visible(post, write=True)
    if post.status != "scheduled":
        require_editable(post)
    try:
        refuse_if_mid_publish(db, [post.id], user.id)
    except HTTPException as exc:
        if getattr(exc, "code", None) != DELIVERY_PUBLISHING:
            raise
        raise McpFailure("This post is being published right now, so it was not formatted.",
                         code="already_publishing") from exc


def prepare(caller, post_id: Optional[uuid.UUID], text: Optional[str]) -> Prepared:
    """The caller's write gate, the draft (or the text), its edit version, the rules and the
    reservation — in that order, so a refusal before the reservation costs nothing."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.gates import require_writer
    from app.mcp.id_kinds import raise_post_not_found
    from app.services import posts as posts_service
    from app.services.post_format import format_rules
    from app.services.posts.guards import edit_version

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        version = None
        segment_ids: list = []
        if post_id is not None:
            try:
                post, connection = posts_service.get_post(db, user, post_id)
            except HTTPException as exc:
                raise_post_not_found(db, user.id, post_id, exc)
                raise
            require_formattable(db, user, post)
            slots, segment_ids = _post_slots(db, user, post, connection)
            version = edit_version(post)
        else:
            slots = [Slot(("main", 0), text or "")]
        if not any(s.text.strip() for s in slots):
            raise McpFailure("There is no text to format.", code="validation_failed")
        rules = format_rules(db, user)
        reservation = _reserve(db, user)
        from app.services.llm import local_ai
        price = 0.0 if local_ai.price_provider("post_assistant") else _price()
        return Prepared(user.id, rules, reservation, slots, post_id, version, segment_ids, price)
    finally:
        db.close()


# ── The model ────────────────────────────────────────────────────────────────


async def format_slots(slots: list[Slot], rules: str, action: str, user_id) -> list:
    """Each text's ``FormattedText``: one ``post_format.format_texts`` call per (platform, cap),
    its texts in parallel there; a failure cancels the rest and is raised."""
    from app.services.post_format import format_texts

    groups: dict[tuple, list[int]] = {}
    for i, slot in enumerate(slots):
        groups.setdefault((slot.platform, slot.limit), []).append(i)
    results: list = [None] * len(slots)

    async def one(key: tuple, indexes: list[int]) -> None:
        platform, limit = key
        answer = await format_texts([slots[i].text for i in indexes], rules, action=action, char_limit=limit,
                                    platform=platform, user_id=user_id)
        for i, formatted in zip(indexes, answer.texts):
            results[i] = formatted

    # gather, not a task group: the model's own error (LLMError) is raised as itself, never an
    # ExceptionGroup, so the caller's refusal reads it.
    tasks = [asyncio.ensure_future(one(key, indexes)) for key, indexes in groups.items()]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    return results


def new_texts(slots: list[Slot], results: list) -> tuple[list[Optional[str]], int]:
    """``(each slot's formatted text, None where it did not change; how many were kept for a cap)``:
    a formatted text past any cap of its accounts (``Slot.fits``) keeps its original."""
    out: list[Optional[str]] = []
    kept = 0
    for slot, result in zip(slots, results):
        text = (result.new_text or "").strip() if result is not None and result.new_text else ""
        if result is not None and result.over_limit or text and not slot.fits(text):
            kept += 1
            text = ""
        out.append(text if text and text != slot.text.strip() else None)
    return out, kept


# ── Writing ──────────────────────────────────────────────────────────────────


def _payload(prepared: Prepared, post, texts: list[Optional[str]]) -> dict:
    """The ``UpdatePostRequest`` fields of the formatted texts, the edit version first."""
    from app.mcp.draft_parts import resolve_part_media
    from app.schemas.post import ConnectionPartInput, PartInput

    main = [s.text for s in prepared.slots if s.where[0] == "main"]
    by_account: dict[str, list] = {}
    contents: dict[str, str] = {}
    for slot, text in zip(prepared.slots, texts):
        value = text if text is not None else slot.text
        kind = slot.where[0]
        if kind == "main":
            main[slot.where[1]] = value
        elif kind == "parts":
            by_account.setdefault(slot.where[1], []).append((slot.where[2], value, text is not None))
        else:
            contents[slot.where[1]] = (value, text is not None)
    payload: dict[str, Any] = {"expect_edit_version": prepared.edit_version, "content": main[0]}
    if len(main) > 1:
        # Every part kept by its id with its media and its wait (delay_seconds left unset).
        parts = [PartInput(id=prepared.segment_ids[i], content=t) for i, t in enumerate(main)]
        payload["parts"] = resolve_part_media(post, parts, list(range(len(parts))))
    changed_parts = {
        uuid.UUID(key): [ConnectionPartInput(content=v) for _i, v, _c in sorted(rows)]
        for key, rows in by_account.items() if any(c for _i, _v, c in rows)
    }
    if changed_parts:
        payload["connection_parts_overrides"] = changed_parts
    changed_contents = {uuid.UUID(key): v for key, (v, c) in contents.items() if c}
    if changed_contents:
        payload["connection_content_overrides"] = changed_contents
    return payload


def _changed_elsewhere() -> McpFailure:
    return McpFailure(
        "This draft was saved elsewhere while it was being formatted, so the newer text stays and "
        "nothing was changed or charged. Format it again to format that text.",
        code="draft_changed",
    )


def _deleted() -> McpFailure:
    return McpFailure("This draft was deleted while it was being formatted; nothing was changed.",
                      code="not_found")


def confirm_unchanged(caller, prepared: Prepared) -> None:
    """Nothing to change is answered for the post as it is now: saved since (another edit
    version) is ``draft_changed``, deleted ``not_found`` — both free, nothing written."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.drafts_ops import caller_user, require_visible
    from app.services import posts as posts_service
    from app.services.posts.guards import edit_version

    if prepared.post_id is None:
        return
    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        try:
            post, _connection = posts_service.get_post(db, user, prepared.post_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise _deleted() from exc
            raise
        require_visible(post)
        if edit_version(post) != prepared.edit_version:
            raise _changed_elsewhere()
    finally:
        db.close()


def write(caller, prepared: Prepared, texts: list[Optional[str]]):
    """The formatted texts saved on the post by the web save's service under the captured edit
    version: ``(post, connection, publication_prices)``. A save since: ``draft_changed``; the post gone, archived or
    being delivered since: its refusal. Nothing is written on a refusal."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.gates import require_writer
    from app.schemas.post import UpdatePostRequest
    from app.services import posts as posts_service
    from app.services.coded_http_error import POST_CHANGED

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        try:
            post, _connection = posts_service.get_post(db, user, prepared.post_id, for_update=True)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise _deleted() from exc
            raise
        # Under the post's lock: still a draft or scheduled, and no delivery in flight.
        require_formattable(db, user, post)
        payload = _payload(prepared, post, texts)
        try:
            post, connection = posts_service.update_post(db, user, prepared.post_id, UpdatePostRequest(**payload), commit=False)
            from app.services.publish_credits import queued_prices

            prices = queued_prices(db, user, post)
            db.commit()
            return post, connection, prices
        except HTTPException as exc:
            if getattr(exc, "code", None) == POST_CHANGED:
                raise _changed_elsewhere() from exc
            raise
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def _write_and_settle(caller, prepared: Prepared, texts: list[Optional[str]], done: dict) -> None:
    """The draft written (``post_id``) and the credit kept in one thread hop, so a cancel landing
    between them never releases the credit of a text already saved."""
    if prepared.post_id is not None:
        _post, _connection, done["publication_prices"] = write(caller, prepared, texts)
    _settle(prepared, "success")
    done["settled"] = True


def _settle(prepared: Prepared, status: str, error: Optional[str] = None) -> None:
    from app.services import assistant_credit

    assistant_credit.settle_sync(prepared.reservation, prepared.user_id, status, error)


def _log(caller, prepared: Prepared, action: str, outcome: str, texts: list[Optional[str]]) -> None:
    from app.services.assistant_edit_logs import record_edit
    from app.services.assistant_parts import LOG_PART_JOIN
    from app.services.post_format import QUICK_INSTRUCTIONS

    changed = any(t is not None for t in texts)
    record_edit(
        request_id=prepared.reservation, user_id=prepared.user_id, caller=edit_log_caller(caller),
        ref_id=str(prepared.post_id) if prepared.post_id else None, outcome=outcome,
        instruction=QUICK_INSTRUCTIONS[action], selected_text=None,
        post_before=LOG_PART_JOIN.join(s.text for s in prepared.slots), reply=None,
        post_after=LOG_PART_JOIN.join(t if t is not None else s.text for s, t in zip(prepared.slots, texts))
        if changed else None,
    )


async def _run(caller, *, post_id: Optional[uuid.UUID], text: Optional[str], action: str) -> dict:
    """The operation (module docstring)."""
    from app.mcp.format_answer import answer as _answer
    from app.services.assistant_credit import FREE_STATUS
    from app.services.llm.base import LLMError

    prepared = await anyio.to_thread.run_sync(prepare, caller, post_id, text)
    settled = False
    outcome, texts = "error", [None] * len(prepared.slots)
    try:
        try:
            results = await format_slots(prepared.slots, prepared.rules, action, prepared.user_id)
        except LLMError as exc:
            from app.services.llm.local_ai import SubscriptionError
            if isinstance(exc, SubscriptionError):
                raise McpFailure(exc.user_message, code="local_subscription_refused", provider=exc.provider,
                                 state=exc.code) from exc
            outcome = "model_error"
            raise Unavailable("The formatter is unavailable right now; nothing was changed or charged. "
                              "Try again shortly.", code="temporarily_unavailable") from exc
        texts, kept = new_texts(prepared.slots, results)
        if not any(t is not None for t in texts):
            outcome = "conflict"
            await anyio.to_thread.run_sync(confirm_unchanged, caller, prepared)
            outcome = "unchanged"
            await anyio.to_thread.run_sync(_settle, prepared, FREE_STATUS)
            settled = True
            return _answer(prepared, action, texts, kept, charged=False)
        done = {"settled": False}
        try:
            await anyio.to_thread.run_sync(_write_and_settle, caller, prepared, texts, done)
        except BaseException:
            settled = done["settled"]
            if not settled:
                outcome = "conflict"
                texts = [None] * len(prepared.slots)
            raise
        settled = True
        outcome = "changed"
        return _answer(prepared, action, texts, kept, charged=True, publication_prices=done.get("publication_prices") or ())
    finally:
        if not settled:
            # A failure, a refused write or a cancel (the guard's timeout): the credit is
            # released. Sync on purpose: under a cancel an awaited thread hop may never run.
            _settle(prepared, "failed", f"format {outcome}")
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(_log, caller, prepared, action, outcome, texts)


async def run(caller, *, post_id: Optional[uuid.UUID], text: Optional[str], action: str, ai_source="api") -> dict:
    """Resolve one request's provider before its threaded credit reservation; keep every slot on it."""
    from app.services.llm import local_ai

    if action not in ACTIONS:
        raise McpFailure(f"action must be one of {', '.join(ACTIONS)}.", code="invalid_argument")
    if post_id is not None and text is not None or post_id is None and not (text or "").strip():
        raise McpFailure("Pass exactly one of post_id (a post) or text.", code="invalid_argument")
    try:
        local_ai.validate_source(ai_source)
    except local_ai.SourceValidationError as exc:
        raise McpFailure(str(exc), code=exc.code) from exc
    try:
        with local_ai.source(ai_source):
            await local_ai.resolve_engine()
            return await _run(caller, post_id=post_id, text=text, action=action)
    except local_ai.SubscriptionError as exc:
        raise McpFailure(exc.user_message, code="local_subscription_refused", provider=exc.provider,
                         state=exc.code) from exc


__all__ = ["ACTIONS", "API_CALLER", "MCP_CALLER", "run"]
