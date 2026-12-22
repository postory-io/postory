"""``create_draft`` with ``posts`` or ``scheduled_at``: several
posts, and their schedules, in one call and one card.

"Write 3 posts and schedule them on X, Bluesky, LinkedIn" should be one call
and one card ("3 posts · 9 deliveries scheduled"), not three ``create_draft``
and three ``schedule_draft`` calls. One call saves up to ``MAX_POSTS`` drafts
and queues each one that has a ``scheduled_at`` on every account of that draft,
with ``schedule_draft``'s checks; no confirmation.

In order:

1. **Checked before anything is written.** With any post scheduled, the
   publish scope and the publishing gate. For every post: its accounts, topic
   tag, first comment and labels (``drafts_ops.check_new``, what
   ``create_draft`` refuses) and its ``scheduled_at`` (2 minutes to 30 days;
   ``"next_slot"`` on an account whose posting slots are off is ``slots_off``).
   Then the credits of every delivery together, at the price a delivery is
   bound to (``publish_cost``, the preflight's ``credits_per_delivery``;
   ``bulk_delivery_ops.require_batch_credits``). A refusal names its post
   (``posts[i]``) and nothing is saved.
2. **Every draft saved** (``drafts_ops.write_new``), as ``create_draft`` saves
   one: a draft whose text does not fit still saves; it is its delivery that
   is refused.
3. **Every delivery checked and queued as a ``bulk_deliveries`` schedule
   item** (``bulk_delivery_ops.schedule_items``): the preflight, the pace with
   the batch's earlier deliveries, PUBLISH per delivery queued. A refused
   delivery never stops the rest; its post stays a draft.

Rate: one WRITE per post (the call's own plus one per further post) and one
for the schedule batch — what ``create_draft`` per post plus one
``bulk_deliveries`` cost. Idempotency: a single post's draft takes the call's
key; in a batch each post takes ``uuid5(key, "post-<i>")``; a delivery takes
``schedule_ops.account_key`` of its post's, so a retry replays every draft and
delivery and creates none.
"""

from __future__ import annotations

from uuid import UUID, uuid5

from fastapi import HTTPException

from app.mcp import bulk_delivery_ops, credit_outlook, drafts_ops, schedule_ops, set_ops
from app.mcp.errors import McpFailure
from app.mcp.gates import require_plan, require_publisher, require_writer
from app.mcp.ratelimit import RateClass, take
from app.mcp.user_time import localize
from app.services.publish.queue import NEXT_SLOT


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def post_key(key, index: int, batch: bool):
    """Post ``index``'s draft key under the call's ``key`` (module docstring)."""
    if key is None or not batch:
        return key
    return uuid5(key, f"post-{index}")


def _named(exc: McpFailure, index: int, batch: bool) -> McpFailure:
    """A batch refusal names its post: ``posts[i]: …`` and ``post: i``."""
    if batch:
        exc.message = f"posts[{index}]: {exc.message}"
        exc.args = (exc.message,)
        exc.fields["post"] = index
    return exc


def _check(db, caller, user, posts: list, batch: bool) -> list:
    """Step 1 for every post: ``(targets, topic_tag)`` each, or the refusal."""
    from app.services.publish import check_mcp_horizon

    checked = []
    for index, post in enumerate(posts):
        try:
            found = drafts_ops.check_new(db, caller, user, post)
            at = post.get("scheduled_at")
            if at is not None and at != NEXT_SLOT:
                try:
                    check_mcp_horizon(at)
                except ValueError as exc:
                    raise McpFailure(str(exc), code="invalid_argument") from None
        except McpFailure as exc:
            raise _named(exc, index, batch) from None
        except HTTPException as exc:
            # A services refusal (the first comment's 422 `capability_unsupported`)
            # names its post the same way; the guard maps its code and fields.
            if batch and isinstance(exc.detail, str):
                exc.detail = f"posts[{index}]: {exc.detail}"
                if isinstance(getattr(exc, "fields", None), dict):
                    exc.fields["post"] = index
            raise
        checked.append(found)
    # A "next_slot" post on a slots-off account: the whole call is refused,
    # naming every such account, before any draft is saved.
    slot_targets = [
        target for post, (targets, _tag) in zip(posts, checked)
        if post.get("scheduled_at") == NEXT_SLOT for target in targets
    ]
    if slot_targets:
        schedule_ops.require_slots_on(db, list({t.id: t for t in slot_targets}.values()))
    return checked


def _require_credits(db, user, posts: list, checked: list) -> None:
    """Every new delivery's price against the balance, before any write. A
    delivery its key already queued (a retry) costs nothing again."""
    from app.services.publish import schedule_for_idempotency_key
    from app.services.publish_credits import publication_price

    prices = []
    for post, (targets, _tag) in zip(posts, checked):
        if post.get("scheduled_at") is None:
            continue
        key = post.get("idempotency_key")
        for target in targets:
            sub = schedule_ops.account_key(key, target.id)
            if sub is None or schedule_for_idempotency_key(db, user.id, sub) is None:
                parts = post.get("parts") or [post.get("content") or post.get("text") or ""]
                overrides = drafts_ops.version_overrides(post.get("versions"), targets)
                parts = (overrides or {}).get(target.id) or parts
                texts = [part.get("text", part.get("content", "")) if isinstance(part, dict) else getattr(part, "content", part) for part in parts]
                prices.append(publication_price(user, platform=target.platform, parts=texts,
                    reply_to=post.get("reply_to_platform_post_id")))
    bulk_delivery_ops.require_batch_credits(
        db, user, prices, outcome="Nothing was saved or scheduled."
    )


def _items(posts: list, checked: list, bodies: list) -> list:
    """The schedule batch: one item per account of each scheduled post."""
    from app.mcp.default_account import label

    items = []
    for post, (targets, _tag), body in zip(posts, checked, bodies):
        at = post.get("scheduled_at")
        if at is None:
            continue
        for target in targets:
            items.append({
                "post_id": UUID(body["draft"]["id"]), "scheduled_at": at, "connection_id": target.id,
                "label": label(target),
                "idempotency_key": schedule_ops.account_key(post.get("idempotency_key"), target.id),
            })
    return items


def _schedule(db, caller, user, items: list) -> list:
    """Step 3. A refusal of the whole batch (a balance spent meanwhile) is
    every delivery's line: the drafts are saved by now."""
    from app.mcp.errors import error_body

    try:
        return bulk_delivery_ops.schedule_items(db, caller, user, items)
    except McpFailure as exc:
        db.rollback()
        error = error_body(exc)
        return [{"post_id": str(item["post_id"]), "connection_id": str(item["connection_id"]),
                 "label": item["label"], "ok": False, "error": error} for item in items]


def _fresh(db, user, body: dict) -> dict:
    """A scheduled post's lean draft read again: its media, status and deliveries
    as they are now, not as they were when it was saved."""
    from app.services import posts as posts_service

    draft = body["draft"]
    post, connection = posts_service.get_post(db, user, UUID(draft["id"]))
    again = drafts_ops.draft_body(db, post, connection, lean=True)  # its live preview link too
    if body.get("replayed"):
        again["replayed"] = True
    return set_ops.carry(body, again)  # a Set's dropped accounts and skipped parts


#: How long ``asset_ids`` and ``media_urls`` may take in all, so a slow host is refused inside the tool's own timeout.
MEDIA_BUDGET_S = 50.0


def _media_of(posts: list, links: list, batch: bool) -> list[list[tuple]]:
    """Each post's media for part 1, in order: ``(where, library file id | None, link | None)``,
    its library files (``asset_ids``), then the call's links (one post only)."""
    wanted = []
    for index, post in enumerate(posts):
        at = f"posts[{index}]." if batch else ""
        files = [(f"{at}asset_ids[{i}]", asset_id, None) for i, asset_id in enumerate(post.get("asset_ids") or [])]
        wanted.append(files + [(f"media_urls[{i}]", None, url) for i, url in enumerate(links)])
    return wanted


def _attach_media(caller, bodies: list, wanted: list) -> None:
    """Each saved draft's media onto its part 1, by the one attach every media path runs
    (``media_library_ops.attach``, ``media_ops.attach_one``; a retry's same file is not added twice).

    One that cannot be attached refuses the call, named by its place, and every draft this call
    made is deleted: a post whose picture failed must not stay (or go out) bare."""
    import time

    from app.mcp import media_library_ops, media_ops, removal_ops
    from app.mcp.media_fetch import refuse_non_web_url

    started = time.monotonic()
    try:
        for body, media in zip(bodies, wanted):
            if body.get("replayed") and body["draft"]["status"] != "draft":
                continue  # the first call attached them, then scheduled the post
            post_id = UUID(body["draft"]["id"])
            for where, asset_id, url in media:
                if time.monotonic() - started > MEDIA_BUDGET_S:
                    raise McpFailure(
                        f"{where}: the files before it took too long.", code="validation_failed",
                        hint="Send fewer files in this call and add the rest to the draft after.",
                    )
                try:
                    if asset_id is not None:
                        media_library_ops.attach(caller, {"post_id": post_id, "asset_id": asset_id, "part": 1})
                    else:
                        refuse_non_web_url(url)
                        media_ops.attach_one(caller, post_id=post_id, part=1, file_name=None, url=url)
                except McpFailure as exc:
                    exc.message = f"{where}: {exc.message}"
                    exc.args = (exc.message,)
                    raise
    except Exception as exc:
        fresh = [body for body in bodies if not body.get("replayed")]
        for body in fresh:
            removal_ops.delete(caller, UUID(body["draft"]["id"]))
        if len(fresh) == len(bodies) and isinstance(exc, McpFailure):
            exc.message = f"{exc.message} Nothing was saved."
            exc.args = (exc.message,)
            if exc.fields.pop("post_id", None) is not None:
                # The attach named the draft to free a place on; that draft is gone.
                exc.fields.pop("hint_id", None)
                exc.fields["hint"] = "Send the call again with files every account of the post takes together."
        raise


def run(caller, params: dict) -> dict:
    """``params``: ``posts`` (each a whole ``create_draft`` params dict, with
    its ``scheduled_at``, ``asset_ids`` and ``idempotency_key``) and ``batch`` (the call sent
    ``posts``, so it answers ``drafts``; else one post, ``draft``)."""
    from app.mcp.registry import SCOPE_PUBLISH, require_scope

    posts, batch = params["posts"], params["batch"]
    media = _media_of(posts, params.get("media_urls") or [], batch)  # the links: one post only
    files = sum(map(len, media))
    db = _session()
    try:
        scheduling = any(post.get("scheduled_at") is not None for post in posts)
        if scheduling:
            require_scope(caller, SCOPE_PUBLISH)
            user = require_publisher(db, caller)
        else:
            user = require_writer(db, caller)
        if scheduling or files:
            require_plan(user)  # view mode writes a draft's words, no more
        checked = _check(db, caller, user, posts, batch)
        if scheduling:
            _require_credits(db, user, posts, checked)
        extra = len(posts) - 1 + (1 if scheduling else 0)
        if extra:
            take(user.id, RateClass.WRITE, cost=extra)
        links = sum(url is not None for one in media for _, _, url in one)
        if links:  # fetched from outside; a library file is a copy of what Postory stores, held by the call's WRITE
            take(user.id, RateClass.MEDIA, cost=links)
        bodies = [drafts_ops.write_new(db, caller, user, found, post) for post, found in zip(posts, checked)]
        checked = [_saved_targets(db, caller, user, post, body, found)
                   for post, body, found in zip(posts, bodies, checked)]
        if files:
            db.commit()  # no transaction is held across the copies and downloads
            _attach_media(caller, bodies, media)
            db.expire_all()
            bodies = [_fresh(db, user, body) for body in bodies]
        lines = _schedule(db, caller, user, _items(posts, checked, bodies)) if scheduling else None
        if lines is not None:
            bodies = [
                _fresh(db, user, body) if post.get("scheduled_at") is not None else body
                for post, body in zip(posts, bodies)
            ]
        out = _answer(bodies, lines, batch)
        if lines is not None:
            credit_outlook.add(db, user, out, check=credit_outlook.queued_any(lines))
        return localize(out, user)
    finally:
        db.close()


def _saved_targets(db, caller, user, post: dict, body: dict, found: tuple) -> tuple:
    """A replayed draft made from a Set is scheduled on its own saved accounts,
    never on the Set's as they read now (the Set may have changed since)."""
    if post.get("set_id") is None or not body.get("replayed"):
        return found
    from app.mcp.draft_accounts import current_targets
    from app.services import posts as posts_service

    saved, _connection = posts_service.get_post(db, user, UUID(body["draft"]["id"]))
    return current_targets(db, saved), found[1]


def _answer(bodies: list, lines, batch: bool) -> dict:
    if batch:
        out: dict = {"drafts": [set_ops.carry(body, dict(body["draft"])) for body in bodies], "saved": len(bodies)}
        if all(body.get("replayed") for body in bodies):
            out["replayed"] = True
    else:
        out = dict(bodies[0])
    if lines is None:
        return out
    ok = sum(1 for line in lines if line.get("ok"))
    out.update(deliveries=lines, scheduled=ok, refused=len(lines) - ok)
    # `replayed` is the whole call's: every draft AND every delivery answered
    # from before. A delivery refused or queued anew makes it a mixed answer.
    if not all(line.get("ok") and (line.get("replayed") or line.get("already_scheduled")) for line in lines):
        out.pop("replayed", None)
    if ok:
        out["note"] = bulk_delivery_ops.scheduled_note(lines)
    credits = bulk_delivery_ops.created_credits(lines)
    if credits:
        out["credits"] = credits
    return out


__all__ = ["post_key", "run"]
