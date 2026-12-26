"""What the draft tools actually DO — the DB half of ``mcp/tools_drafts.py``.

Split out of ``tools_drafts.py`` when the two halves together passed the
500-line cap. The seam is the worker-thread boundary:
``tools_drafts.py`` is the SURFACE — the schema an agent sees, the docstrings
that are its only documentation, and the parameter parsing — and everything
here is the OPERATION, which runs on a worker thread against its own session.
Nothing in this module is registered as a tool and nothing here reads a
parameter off the wire.

Every function opens its own ``SessionLocal`` because a tool call has no request
scope to borrow one from, and closes it in ``finally``. The write gate, the
status rules and the response shape live here, beside the queries they guard.
What an incoming ``parts`` payload means against the stored draft moved to
``draft_parts.py`` in 2026-09 — pure functions, and this file was at the cap.
``list_drafts`` (the page and its row shape) is ``drafts_list_ops.py``, split
off at the cap; ``drafts_ops.list_page`` still resolves. What
``draft_body`` adds past the service's shape — the deliveries' accounts and
links, the first comment and each part's wait — is ``draft_extras.py`` (
at the cap again).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

from app.mcp.common import require_post_in_scope
from app.mcp.draft_accounts import (
    platform_settings,
    new_draft_targets,
    resolve_targets,
    topic_target,
    version_overrides,
)
from app.mcp import draft_accounts, draft_extras, draft_network_settings, draft_post_type, identity, networks
from app.mcp import reply_target_ops, set_ops
from app.mcp.draft_parts import refuse_empty_parts, resolve_part_media
from app.mcp.errors import Denied, McpFailure
from app.mcp.gates import require_plan, require_writer
from app.mcp.links import accounts_url, draft_url

#: The one status a draft tool will not admit to. ``session_shadow`` is an
#: internal artifact of the chat composer; the web posts list hides it too, so
#: over MCP it simply does not exist.
HIDDEN_STATUS = "session_shadow"


def caller_user(db, caller):
    """The caller's ``User`` row. The read tools need it and do NOT take the
    write gate — a lapsed account reads its own drafts exactly as it reads its
    archive (``gates`` module docstring)."""
    from app.models.user import User

    user = db.query(User).filter(User.id == caller.user_id).first()
    if user is None:
        raise Denied("This Postory account no longer exists.", code="account_gone")
    return user


def require_visible(post, *, write: bool = False) -> None:
    # The X-only rule, carried through to the POST rather than stopping at the
    # accounts (`common.require_post_in_scope`). Here and not at the five call
    # sites: this is the one function every draft tool AND every media tool
    # passes through, so the next tool cannot forget it.
    require_post_in_scope(post, write=write)
    if post.status == HIDDEN_STATUS:
        raise McpFailure("Draft not found.", code="not_found")


def require_editable(post) -> None:
    """Only a real draft is editable over MCP.

    A scheduled post is queued and a delivery worker may be about to read it; an
    archived one is either delivery history or a draft the user put away.
    Neither is edited here, and neither is flipped back. Archive and permanent
    delete are ``removal_ops.py``.
    """
    require_visible(post, write=True)  # a paused network: network_paused
    if post.status == "draft":
        return
    if post.status == "scheduled":
        raise McpFailure(
            "This post is scheduled, so it cannot be edited.",
            code="conflict",
            hint="cancel_scheduled with its delivery id returns it to a draft, then edit it. "
            "The ids: get_draft `schedules` or list_scheduled status=all (cancelled ones too).",
            hint_id="cancel_to_edit",
        )
    if post.status == "archived":
        raise McpFailure(
            "This post is archived, so it cannot be edited.",
            code="conflict",
            hint="restore_draft makes one that never went out a draft again; duplicate_draft copies any post; "
            "edit_published_post changes the text of one that went out, on its network, and "
            "comment_on_published_post adds a comment under it.",
            hint_id="restore_copy_or_edit",
        )
    raise McpFailure(
        f"Only a draft can be edited; this post is {post.status}.",
        code="conflict",
    )


def draft_body(
    db, post, connection, *, replayed: bool = False, lean: bool = False
) -> dict:
    """The one response shape the three single-draft tools return.

    ``lean`` is what a WRITE returns. The envelope is unchanged — ``id``,
    ``status``, ``connection_id``, ``handle``, ``validation``, ``schedules``,
    ``delivered_to`` and the rest are all read by something — but each part
    carries only ``n``, ``id``, ``chars`` and ``media_ids`` instead of the copy
    the agent itself just sent and the rich per-part ``media``. That echo was
    ~1,000 tokens on a ten-part thread, every write. ``get_draft`` is the full
    shape and is where a write's docstring sends a caller that wants the text.

    A REPLAYED create is never lean: ``_find_replay`` returns the existing draft
    without comparing payloads, so the full echo is the only way an agent sees
    that what it got back is not what it just asked for.
    """
    from app.services import posts as posts_service
    from app.services.media import get_post_media

    identity.noted(connection)  # `acting_as`, for every tool on this shape
    draft = posts_service.post_to_mcp_dict(
        db, post, connection, get_post_media(db, post.id)
    )
    draft_extras.enrich_schedules(db, post, draft)
    if connection is not None:
        # Which platform the draft goes out on: its text and media rules follow.
        draft["platform"] = connection.platform
        if networks.supports(connection.platform, "topic_tag"):
            from app.services.post_variants import effective_connection_settings

            tag = effective_connection_settings(post, connection.id)["topic_tag"]
            if tag:
                draft["topic_tag"] = tag
        if kind := draft_post_type.effective(post, connection):  # absent: one kind
            draft["post_type"] = kind
        if own := draft_network_settings.stored(post, connection):  # absent: defaults
            draft["network_settings"] = own
    # Where the user opens this draft. On the lean echo too: a write is exactly
    # where the agent has something to show them. NOT on `_summary` — a list row
    # is read 50 at a time and its id is all `get_draft` needs.
    draft["url"] = draft_url(post.id)
    # Which received reply this draft answers. Built here and not in
    # `services/posts/serialize.py`: the web reads its own columns, and a key
    # that is null on nearly every draft is pure token cost, so it is ABSENT on
    # a top-level post — the tools' docstrings say that is what absence means.
    answering = reply_target_ops.read(post)
    if answering:
        draft["reply_to"] = answering
    from app.services.post_labels import labels_for_row

    names = [label.name for label in labels_for_row(post)]
    if names:  # absent = no labels, like `reply_to`
        draft["labels"] = names
    draft_extras.add_client_review(db, post, draft)  # absent = none asked
    # The live preview link (absent = none), on a write's echo too: an update
    # answered null for a post that had one. Read, never made.
    from app.mcp import review_link_ops

    review_link_ops.add_preview_url(db, post, draft)
    # A draft for 2+ accounts counts its parts per account
    # (`accounts`), and its top-level parts are the shared copy with no single
    # platform to count against. A one-account draft skips this, unchanged.
    accounts = draft_accounts.accounts_block(db, post, draft, lean=lean)
    # Each part's length as the platform counts it (`post_check_ops.length_fact`,
    # the parked check_post's counter), so a saved draft and publish agree.
    lengths = (
        _part_lengths(connection, [p.get("text") or "" for p in draft["parts"]])
        if accounts is None
        else [{} for _ in draft["parts"]]
    )
    if lean:
        draft["parts"] = [
            {"n": p["n"], "id": p["id"], "media_ids": p.get("media_ids") or []}
            for p in draft["parts"]
        ]
    draft_extras.add_thread_timing(post, draft)
    for part, length in zip(draft["parts"], lengths):
        part.update(length)
    if accounts is not None:
        draft["accounts"] = accounts
    note = draft_extras.draft_comment_note(db, post, connection)
    if note:  # absent when the comment goes to every account
        draft["first_comment_note"] = note
    if cut := draft_extras.thread_note(db, post, connection):  # absent when every account takes the thread
        draft["thread_note"] = cut
    if connection is None and accounts is None and lean:  # the write's echo says what is left to do
        draft["channel_note"] = (
            f"Saved on no channel. To publish it, the user connects one at {accounts_url()}, "
            "then name it in connection_ids."
        )
    if not lean:
        # The composer's Repeat and Auto-plug: absent when the post has
        # neither (a series or a copy of one; a plug set or its runs).
        from app.mcp import post_automation_ops
        from app.models.user import User

        owner = db.get(User, post.user_id)
        if (repeat := post_automation_ops.repeat_block(db, owner, post)) is not None:
            draft["repeat"] = repeat
        if (plug := post_automation_ops.auto_plug_block(db, post)) is not None:
            draft["auto_plug"] = plug
        # The Request approval panel: the review's expiry and the client's comments.
        review_link_ops.add_panel_facts(db, post, draft)
        draft_extras.add_videos(db, post, draft)
    body = {"draft": draft}
    if replayed:
        # Only when true, like `provisional` on the archive lists: a key that is
        # false on every normal call is pure token cost.
        body["replayed"] = True
    return body


def _part_lengths(connection, texts: list[str]) -> list[dict]:
    """Each part counted as the account's network counts it, judged against
    what that network accepts from it (``publish_limit``: ``list_accounts``'
    ``text_max``, what publish refuses past), with the limit to write for as
    ``advice`` where it is lower (an X account whose tier is unread)."""
    from app.mcp.post_check_ops import length_fact

    provider = networks.provider(connection.platform) if connection is not None else None
    if provider is None:
        return [{"chars": len(t)} for t in texts]
    limit = provider.text.publish_limit(connection)
    advice = provider.text.advise_limit(connection)
    allow_split = len(texts) == 1 and provider.capability_state(connection, "thread") == "available"
    return [length_fact(connection.platform, t, limit, allow_split=allow_split, advice=advice)
            for t in texts]


def create(caller, params: dict) -> dict:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        checked = check_new(db, caller, user, params)
        return write_new(db, caller, user, checked, params)
    finally:
        db.close()


def check_new(db, caller, user, params: dict) -> tuple:
    """What a create refuses before it writes anything: the accounts (
    every account of ONE draft, primary first; none named: the default,
    else the choice refusal, as every write), the topic tag, the first
    comment's networks, the label names and ``network_settings``.
    ``(targets, topic_tag)``; the batch create (``drafts_batch_ops``) checks
    every post this way first."""
    set_ops.drop_unpaid_labels(user, params)
    if params.get("share_preview") or params.get("labels"):
        require_plan(user)  # the draft is view mode's; a public link and labels are not
    targets = new_draft_targets(
        db, caller, params.get("connection_ids"), scheduled=params.get("scheduled_at") is not None
    )
    set_ops.fit(params, targets)
    set_ops.apply_settings(params, targets)  # a Set's settings under the call's own
    # Threads only; refused only when no account of the draft is Threads.
    topic_tag = topic_tag_for(topic_target(targets), params.get("topic_tag"))
    draft_extras.check_first_comment(targets, params.get("first_comment"))
    draft_post_type.check(targets, params.get("post_type"))
    draft_network_settings.check(db, user, targets, params.get("network_settings"))
    labels = params.get("labels")  # refused before the draft is written
    if labels:
        from app.services import post_labels

        post_labels.check_names(db, user.id, labels)
    return targets, topic_tag


def write_new(db, caller, user, checked: tuple, params: dict) -> dict:
    """Save one draft ``check_new`` passed; its lean answer."""
    from app.services import post_labels

    targets, topic_tag = checked
    labels = params.get("labels")
    plug, plug_grant, skipped = set_ops.plug_for(db, caller, user, params.get("set_plug"))
    skipped = [*(params.get("set_skipped") or []), *skipped]
    if params.get("skipped_labels"):
        skipped = [*skipped, "labels"]
    # One commit for the draft and its labels: a label refused rolls the draft back.
    created = _create_post(db, user, targets, {**params, "plug": plug, "plug_grant_id": plug_grant}, caller, topic_tag)
    if labels and not created.replayed:
        post_labels.set_labels_by_name(db, user.id, created.post, labels, commit=False)
    if not created.replayed:
        db.commit()
        db.refresh(created.post)
    from app.mcp.replay_scope import check_created_scope

    check_created_scope(db, user, created, targets[0].id if targets else None)
    if not created.replayed:
        # After the commit, best-effort: the draft exists
        # whatever product analytics does. A replay already fired it.
        from app.services.posts.created_event import capture_post_created_safe

        capture_post_created_safe(
            db=db,
            user=user,
            post=created.post,
            source="mcp",
            connection=created.connection,
            created_via=caller.created_via,
        )
    body = draft_body(
        db,
        created.post,
        created.connection,
        replayed=created.replayed,
        lean=not created.replayed,
    )
    if params.get("set_id") is not None:
        set_ops.carry({"dropped_accounts": params.get("dropped_accounts"), "skipped": skipped}, body)
        if not created.replayed:
            from app.services.post_sets import capture_used, get_set

            capture_used(user.id, get_set(db, user.id, params["set_id"]), set_ops.surface(caller))
    # The public read-only preview: made on `share_preview`
    # (a live one is already on the echo, ``draft_body``).
    if params.get("share_preview"):
        from app.services.post_share_links import preview_url_for

        body["draft"]["preview_url"] = preview_url_for(created.post, db=db, create=True)
    return body


def _create_post(db, user, targets, params: dict, caller, topic_tag):
    from app.schemas.post import CreatePostRequest
    from app.services import posts as posts_service

    target = targets[0] if targets else None
    parts = params["parts"]
    extra: dict = {}
    overrides = version_overrides(params.get("versions"), targets)
    if overrides:
        extra["connection_parts_overrides"] = overrides
    settings = platform_settings(targets, params, topic_tag)
    if settings:
        extra["connection_platform_settings"] = settings
    # The first comment as the composer saves it (``posts/comment.py``: each
    # account's limit checked, counted as its network counts).
    for key in ("first_comment", "first_comment_delay_seconds"):
        if key in params:
            extra[key] = params[key]
    return posts_service.create_post(
        db,
        user,
        CreatePostRequest(
            content=parts[0].content,
            parts=parts,
            social_connection_id=target.id if target else None,
            community_id=params["community_id"],
            share_with_followers=True if params["share_with_followers"] is None else bool(params["share_with_followers"]),
            event_date=params["event_date"],
            # The primary's own: a topic tag stays off a network without one.
            topic_tag=topic_tag if target and networks.supports(target.platform, "topic_tag") else None,
            **extra,
            **(params.get("plug") or {}),
        ),
        created_via=caller.created_via,
        idempotency_key=params["idempotency_key"],
        # WHICH AI app wrote it, beside `created_via`'s "an AI app did".
        # A draft that is never published gets no publish_task and no
        # scheduled_post, so this column is the only durable record tying it
        # to the grant the user can revoke.
        mcp_grant_id=caller.grant_id,
        target_connection_ids=[c.id for c in targets] if len(targets) > 1 else None,
        plug_grant_id=params.get("plug_grant_id"),
        commit=False,
    )


def _stored_target(post):
    """The draft's OWN reply target, shaped for ``strip_new_parts``, or ``None``.

    Nothing is passed in on an edit: the row already knows which received reply
    it answers (``answer_replies`` wrote it, or the web composer did), and the
    reply target is not editable over MCP anyway. ``reply_target_ops.read`` is
    the one reader of that column pair here — the ``{id, url, author, text}``
    every draft response carries — and ``strip_new_parts`` wants the resolved
    target's ``author_username``, so this is the stand-in where the two meet
    rather than a second read of the model or a second stripper.
    """
    answering = reply_target_ops.read(post)
    # X alone prepends the @author; a Threads or Bluesky answer keeps what the
    # writer typed. The target's link says which platform it is on.
    if not answering or not str(answering.get("url") or "").startswith("https://x.com/"):
        return None
    return SimpleNamespace(author_username=answering.get("author"))


def topic_tag_for(target, topic_tag):
    """The topic tag a draft stores (``""`` clears it), or None.

    Only a network with topic tags takes one (its registry capability,
    Threads'); one aimed elsewhere is refused with the registry's reason, not
    dropped. The rules are the web composer's (``schemas.post``).
    """
    if topic_tag is None:
        return None
    platform = getattr(target, "platform", None)
    if not networks.supports(platform, "topic_tag"):
        provider = networks.provider(platform)
        state = provider.capability_state(target, "topic_tag") if provider is not None else "unsupported"
        raise McpFailure(
            f"topic_tag applies to a {networks.names(networks.networks_with('topic_tag'))} account only "
            f"({networks.name(platform)}: {state.replace('_', ' ')}).",
            code="invalid_argument",
            capability="topic_tag",
            capability_state=state,
        )
    tag = topic_tag.strip()
    if len(tag) > 50 or "." in tag or "&" in tag:
        raise McpFailure(
            "topic_tag is at most 50 characters, without '.' or '&'.",
            code="invalid_argument",
        )
    return tag


def update(caller, params: dict) -> dict:
    from app.database import SessionLocal
    from app.schemas.post import UpdatePostRequest
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        post_id = params["post_id"]
        post, connection = posts_service.get_post(db, user, post_id, for_update=True)
        require_editable(post)

        # Only what the caller actually sent is applied — `model_fields_set` is
        # how the service tells "not provided" from "set to null", so a payload
        # key that is absent here leaves that field alone. A mid-publish refusal
        # comes from `update_post` itself (`refuse_if_mid_publish`).
        payload: dict = {}
        if params["parts"] is not None:
            parts = resolve_part_media(
                post, params["parts"], params["media_kept"]
            )
            # A reply draft keeps its text free of the `@author` X prepends on
            # its own, on an edit as at create (`reply_plan_ops`), keyed on the
            # draft's stored target. Before `refuse_empty_parts`: the strip never
            # empties a part, so the refusal sees what the caller sent.
            reply_target_ops.strip_new_parts(parts, _stored_target(post))
            refuse_empty_parts(parts)  # before `update_post`: nothing written
            payload["parts"] = parts
            payload["content"] = parts[0].content
        # The draft's accounts. `connection_ids` replaces the set
        # (the first becomes the primary); otherwise it is what is stored.
        # A one-account draft reads no extra row: its account is `connection`.
        named = params.get("connection_ids")
        if named:
            targets = resolve_targets(db, caller, named)
        elif draft_accounts.is_multi(post):
            targets = draft_accounts.current_targets(db, post)
        else:
            targets = [connection] if connection is not None else []
        retarget = [c.id for c in targets] if named else None
        if retarget is None and params.get("versions"):
            # The stored set, not the live one: an edit never drops a paused channel.
            from app.services.post_variants import draft_target_ids

            retarget = [UUID(key) for key in draft_target_ids(post)]
        primary = targets[0] if targets else None
        if named and primary.id != post.social_connection_id:
            payload["social_connection_id"] = primary.id
        overrides = version_overrides(params.get("versions"), targets)
        if overrides:
            payload["connection_parts_overrides"] = overrides
        own_settings = params.get("network_settings")
        draft_network_settings.check(db, user, targets, own_settings, post.per_connection_settings)
        topic_tag = None
        if params.get("topic_tag") is not None:
            topic_tag = topic_tag_for(topic_target(targets), params["topic_tag"])
            # The primary's own column; another account's goes in its
            # settings entry (`settings_for_others`).
            if len(targets) < 2 or networks.supports(primary.platform, "topic_tag"):
                payload["topic_tag"] = topic_tag or None
        if params["community_id"] is not None:
            payload["community_id"] = params["community_id"]
        if params["share_with_followers"] is not None:
            payload["share_with_followers"] = params["share_with_followers"]
        others = platform_settings(targets, params, topic_tag)
        if others:
            payload["connection_platform_settings"] = others
        draft_network_settings.drop_top_level(payload, targets, own_settings)
        if params["event_date"] is not None:
            payload["event_date"] = params["event_date"]
        # The first comment: only what was sent; "" removes it.
        for key in ("first_comment", "first_comment_delay_seconds"):
            if key in params:
                payload[key] = params[key]
        # The first comment's rule runs in `update_post` (`check_comment_limits`)
        # on the post as saved: an account added under a stored comment too.
        labels = params.get("labels")
        if not payload and not named and labels is None:
            raise McpFailure(
                "Nothing to change: pass at least one of parts, connection_ids, "
                "versions, community_id, share_with_followers, event_date, "
                "topic_tag, post_type, network_settings, first_comment or labels.",
                code="validation_failed",
            )
        from app.services import post_labels

        if labels:  # refused before anything is written
            require_plan(user)
            post_labels.check_names(db, user.id, labels)

        # A draft's reply target is NOT editable here: `answer_replies` is the
        # only MCP route that makes a reply, and it writes the target itself
        # (`reply_plan_ops`). Reading one back still works — `draft_body` and
        # `_summary` both carry `reply_to` — and `update_post` leaves the stored
        # target alone, so editing a reply draft's text keeps it a reply.
        if payload or named:
            post, connection = posts_service.update_post(
                db, user, post_id, UpdatePostRequest(**payload),
                target_connection_ids=retarget,
            )
        if labels is not None:
            post_labels.set_labels_by_name(db, user.id, post, labels)
        return draft_body(db, post, connection, lean=True)
    finally:
        db.close()


def get_one(caller, ref) -> dict:
    """``ref``: an id, or a link to the post (``id_kinds.post_ref``)."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.id_kinds import post_id_of, raise_post_not_found
    from app.services import posts as posts_service

    db = SessionLocal()
    try:
        user = caller_user(db, caller)
        post_id = post_id_of(db, user.id, ref)
        try:
            post, connection = posts_service.get_post(db, user, post_id)
        except HTTPException as exc:  # a delivery id? say so (id_kinds)
            raise_post_not_found(db, user.id, post_id, exc)
        require_visible(post)
        from app.mcp.user_time import localize

        return localize(draft_body(db, post, connection), user)
    finally:
        db.close()


def list_page(caller, params: dict) -> dict:
    """``list_drafts`` — lives in ``drafts_list_ops`` (module docstring)."""
    # Deferred: drafts_list_ops imports caller_user from here (cycle).
    from app.mcp.drafts_list_ops import list_page as _list_page

    return _list_page(caller, params)
