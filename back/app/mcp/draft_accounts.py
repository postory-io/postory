"""One draft for several accounts over MCP.

The app already holds "one Post, many accounts": ``Post.content`` and its
segments are the shared copy, ``Post.per_connection_settings[<id>]`` an
account's own copy and platform settings (``services/post_variants``). Over MCP
a post for X, Threads and Bluesky used to be three drafts (and the guard
refused the second); now it is ONE draft whose accounts are its primary
(``social_connection_id``) plus every account marked ``target`` or holding its
own version (``post_variants.draft_target_ids``).

This module is that layer for the draft tools: which accounts a call names
(``resolve_targets``), the per-account copy (``versions``) and platform
settings a write stores, and the ``accounts`` block a draft with 2+ accounts
answers with. A draft with one account takes none of these paths and answers
exactly as before.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.mcp import default_account, identity, networks
from app.mcp.accounts import (
    ACCOUNT_CHOICE_HINT_HAS_DEFAULT,
    publish_platforms,
    _one_of,
    _require_connections,
    connections_for,
    resolve_write_target,
)
from app.mcp.errors import McpFailure


# --------------------------------------------------------------------------- #
# Which accounts
# --------------------------------------------------------------------------- #
def fold_ids(connection_ids, connection_id) -> Optional[list]:
    """``connection_ids`` with the hidden ``connection_id`` alias folded in
    (first, so a stale catalog's one account stays the primary); None when
    neither was sent. Order kept, duplicates dropped."""
    ids = list(connection_ids or [])
    if connection_id is not None and connection_id not in ids:
        ids.insert(0, connection_id)
    return list(dict.fromkeys(ids)) or None


def resolve_targets(db, caller, connection_ids: Optional[list[UUID]]) -> list:
    """The accounts of one draft, primary first, or the refusal.

    None named: the default, else the only account, else
    ``account_choice_required`` (``resolve_write_target``, as every write).
    Named: each must be the caller's own X, Threads, Bluesky or LinkedIn account
    (``not_found`` / ``unsupported_platform``, the single-account refusals).
    ``acting_as`` names the primary and lists the others (``identity.note_also``).
    """
    if not connection_ids:
        return [resolve_write_target(db, caller, None, platforms=publish_platforms())]
    connections = _require_connections(db, caller, publish_platforms())
    targets = [
        _one_of(db, caller, connections, wanted, publish_platforms())
        for wanted in dict.fromkeys(connection_ids)
    ]
    note(targets)
    return targets


def new_draft_targets(db, caller, connection_ids: Optional[list[UUID]], *, scheduled: bool = False) -> list:
    """:func:`resolve_targets` for a new draft; none where no channel is connected yet and none is
    named: the draft saves without one, as the composer's does, on a plan or off it. A scheduled
    one has nowhere to go and keeps the refusal."""
    if not connection_ids and not scheduled and not connections_for(db, caller, publish_platforms()):
        identity.forget()
        return []
    return resolve_targets(db, caller, connection_ids)


def send_target(db, caller, post, connection_id: Optional[UUID] = None):
    """The ONE account a publish or schedule of the saved draft ``post`` acts on.

    Named, or the draft never had an account: every write's rule
    (``resolve_write_target``). Else the first of the draft's own accounts that
    is live, primary first. When none is, never the default or the sole other
    account: ``connection_suspended`` for one paused until paid for
    (once paused channels left ``owned_connections``, a
    paused Threads draft was scheduled on X), ``account_gone`` for one
    disconnected since."""
    from app.services.post_variants import draft_target_ids

    own = draft_target_ids(post)
    if connection_id is None and (own or post.main_account_gone):
        live = {str(c.id): c for c in connections_for(db, caller, publish_platforms())}
        identity.forget()  # the listing noted a sole account
        chosen = next((live[key] for key in own if key in live), None)
        if chosen is not None:
            return identity.noted(chosen)
        _refuse_paused_channel(db, caller, own)
        if live:  # with none at all, the refusal below says how to connect one
            _refuse_unusable_accounts(db, caller, own, list(live.values()))
    return resolve_write_target(db, caller, connection_id, platforms=publish_platforms())


def _refuse_unusable_accounts(db, caller, own: list[str], connections: list) -> None:
    """The refusal for a draft none of whose accounts takes this write: the account's own
    (a paused network, another kind) while it is still connected, else ``account_gone``
    with the accounts to choose from."""
    from app.models.social_connection import SocialConnection

    still = None
    if own:
        still = db.query(SocialConnection.id).filter(
            SocialConnection.user_id == caller.user_id,
            SocialConnection.id.in_([UUID(key) for key in own]),
        ).first()
    if still is not None:
        resolve_write_target(db, caller, still[0], platforms=publish_platforms())
    identity.forget()
    raise McpFailure(
        "The account this draft was for is no longer connected. Nothing was done.",
        code="account_gone",
        accounts=[default_account.account_ref(c) for c in connections],
        hint=ACCOUNT_CHOICE_HINT_HAS_DEFAULT,
        hint_id="account_choice.has_default",
    )


def _refuse_paused_channel(db, caller, own: list[str]) -> None:
    """``connection_suspended`` naming the draft's channel, when one of ``own``
    is paused until paid for."""
    from app.models.social_connection import SocialConnection
    from app.services.plan_limits import paused_connection_ids

    paused = {str(key) for key in paused_connection_ids(db, caller.user_id)}
    key = next((key for key in own if key in paused), None)
    if key is None:
        return
    conn = identity.noted(db.get(SocialConnection, UUID(key)))
    raise McpFailure(
        f"The {networks.name(conn.platform)} channel this draft is for is paused. Nothing was done.",
        code="connection_suspended",
        platform=conn.platform,
        account=default_account.label(conn),
    )


def note(targets) -> None:
    """``acting_as`` for a draft's accounts: the primary, then the others."""
    identity.forget()
    identity.noted(targets[0] if targets else None)
    identity.note_also(targets[1:])


def by_id(db, user_id, *, paused: bool = False) -> dict:
    """``{id: connection}`` over the user's publishing accounts (``publish_platforms()``);
    ``paused``: an account on a paused network too (one the caller may see,
    ``registry.network_available``) — it takes no new post but its saved draft keeps its rules."""
    from app.services.networks import registry
    from app.services.x_import_mcp import owned_connections

    platforms = set(publish_platforms())
    if paused:
        user = registry.acting_user()
        platforms |= {p for p, provider in registry.PROVIDERS.items()
                      if provider.paused and registry.network_available(user, p)}
    return {
        str(c.id): c
        for c in owned_connections(db, user_id)
        if c.platform in platforms
    }


def current_targets(db, post, *, paused: bool = False) -> list:
    """The draft's accounts as connections, primary first (live ones only;
    ``paused``: an account on a paused network kept, :func:`by_id`)."""
    from app.services.post_variants import draft_target_ids

    connections = by_id(db, post.user_id, paused=paused)
    return [connections[key] for key in draft_target_ids(post, connections)]


def is_multi(post) -> bool:
    """Whether the stored draft names 2+ accounts — a read with no query, so a
    single-account draft never pays for the accounts block."""
    from app.services.post_variants import draft_target_ids

    return len(draft_target_ids(post)) > 1


def expand_deliveries(db, user, items: list, cap: int) -> list:
    """A schedule batch with no ``connection_id``: each item whose draft has
    2+ accounts becomes one delivery per account (``connection_id``,
    ``label``), primary first; a one-account item is left as it is. The
    batch cap counts deliveries, so past ``cap`` the whole batch is refused."""
    from app.mcp.default_account import label_for
    from app.models.post import Post

    out: list = []
    for item in items:
        post = db.query(Post).filter(
            Post.id == item["post_id"], Post.user_id == user.id
        ).first()
        targets = current_targets(db, post) if post is not None and is_multi(post) else []
        if len(targets) < 2:
            out.append(item)
            continue
        out.extend(
            {**item, "connection_id": c.id, "label": label_for(c.platform, c.platform_username)}
            for c in targets
        )
    if len(out) > cap:
        raise McpFailure(
            f"These items make {len(out)} deliveries, one per account of each "
            f"draft; a batch holds at most {cap}.",
            code="invalid_argument",
            hint=f"Split them into batches of at most {cap} deliveries, or name one account with connection_id.",
        )
    return out


# --------------------------------------------------------------------------- #
# What a write stores per account
# --------------------------------------------------------------------------- #
def version_overrides(versions, targets) -> Optional[dict]:
    """``connection_parts_overrides`` for ``versions``, or None when none.

    Each version names an account of the draft (``targets``); ``parts`` is that
    account's whole copy, ``use_shared_text`` (update) clears it. A version
    equal to the shared copy is not stored (``merge_parts_overrides``).
    """
    if not versions:
        return None
    from app.schemas.post import ConnectionPartInput

    ids = {c.id for c in targets}
    out: dict = {}
    for index, version in enumerate(versions):
        where = f"versions[{index}]"
        cid = version["connection_id"]
        if cid not in ids:
            raise McpFailure(
                f"{where}.connection_id is not an account of this draft.",
                code="invalid_argument",
                hint="Name it in connection_ids too, or use one of the draft's accounts.",
            )
        if cid in out:
            raise McpFailure(f"{where}: that account already has a version here.",
                             code="invalid_argument")
        if version.get("use_shared_text"):
            if version.get("parts"):
                raise McpFailure(f"{where}: pass parts or use_shared_text, not both.",
                                 code="invalid_argument")
            out[cid] = None
            continue
        texts = version.get("parts") or []
        if not texts:
            raise McpFailure(f"{where}: parts or use_shared_text is required.",
                             code="invalid_argument")
        if any(not text.strip() for text in texts):
            raise McpFailure(f"{where}: every part of a version needs text.",
                             code="validation_failed")
        out[cid] = [ConnectionPartInput(content=text) for text in texts]
    return out


def settings_for_others(targets, params: dict, topic_tag) -> dict:
    """``connection_platform_settings`` for the draft's NON-primary accounts:
    X takes ``community_id``/``share_with_followers``, Threads ``topic_tag``
    (``post_variants.PLATFORM_ALLOWED_SETTINGS``). The primary keeps today's
    top-level fields. Only what the call passed."""
    from app.schemas.post import ConnectionPlatformSettingsInput

    out: dict = {}
    for conn in targets[1:]:
        values: dict = {}
        # Each account takes the settings its network has (registry capabilities).
        if networks.supports(conn.platform, "community"):
            if params.get("community_id") is not None:
                values["community_id"] = params["community_id"] or None
            if params.get("share_with_followers") is not None:
                values["share_with_followers"] = bool(params["share_with_followers"])
        if networks.supports(conn.platform, "topic_tag") and topic_tag is not None:
            values["topic_tag"] = topic_tag or None
        if values:
            out[conn.id] = ConnectionPlatformSettingsInput(**values)
    return out


def platform_settings(targets, params: dict, topic_tag) -> dict:
    """A write's ``connection_platform_settings``: the non-primary accounts'
    X and Threads fields (``settings_for_others``), every account's
    ``post_type``, the primary's too (``draft_post_type``), and last each
    named account's ``network_settings`` (``draft_network_settings``: they win)."""
    from app.mcp import draft_network_settings, draft_post_type

    base = settings_for_others(targets, params, topic_tag) if len(targets) > 1 else {}
    base = draft_post_type.merge(base, targets, params.get("post_type"))
    return draft_network_settings.merge(base, targets, params.get("network_settings"))


def topic_target(targets):
    """The account ``topic_tag`` is checked against: the first whose network
    has topic tags, else the primary (whose refusal names the networks that do)."""
    return next(
        (c for c in targets if networks.supports(getattr(c, "platform", None), "topic_tag")),
        targets[0] if targets else None,
    )


# --------------------------------------------------------------------------- #
# What a draft with 2+ accounts answers
# --------------------------------------------------------------------------- #
def _fit(length: dict) -> dict:
    out = {key: length[key] for key in ("chars", "limit", "fits", "advice", "over_advice") if key in length}
    if "over_by" in length:
        out["over_by"] = length["over_by"]
    return out


def _connections(db, post, ids: list[str]) -> dict:
    """Full rows (``account_limit``, validation read past ``owned_connections``'
    columns), the heavy post/reply JSON columns left out."""
    from sqlalchemy.orm import defer

    from app.models.social_connection import SocialConnection

    rows = (
        db.query(SocialConnection)
        .options(defer(SocialConnection.last_posts), defer(SocialConnection.last_replies))
        .filter(
            SocialConnection.user_id == post.user_id,
            SocialConnection.id.in_([UUID(key) for key in ids]),
            SocialConnection.platform.in_(publish_platforms()),
        )
        .all()
    )
    return {str(row.id): row for row in rows}


def accounts_block(db, post, draft: dict, *, lean: bool) -> Optional[list]:
    """``accounts`` for a draft with 2+ accounts (None otherwise), and the
    top-level ``validation`` made the whole draft's: ``ok`` only when every
    account is, each issue and warning tagged with its ``connection_id``.

    Each entry: ``connection_id``, ``platform``, ``handle``, ``label``,
    ``own_text``, ``parts`` (the copy that account gets, counted as its
    platform counts: ``chars``/``limit``/``fits``), ``text`` (full shape, own
    copy only) and ``issues``.
    """
    if not is_multi(post):
        return None
    from app.mcp import draft_network_settings, draft_post_type
    from app.mcp.drafts_ops import _part_lengths
    from app.services.post_variants import (
        draft_target_ids,
        effective_connection_settings,
        effective_post_parts,
        has_own_version,
    )
    from app.services.posts.validation import validate_draft

    connections = _connections(db, post, draft_target_ids(post))
    ids = draft_target_ids(post, connections)
    if len(ids) < 2:
        return None
    settings = post.per_connection_settings or {}
    entries, issues, warnings, ok = [], [], [], True
    for key in ids:
        conn = connections[key]
        texts = effective_post_parts(post, conn)
        own = has_own_version(settings.get(key))
        if key == draft.get("connection_id"):
            checked = draft["validation"]
        else:
            checked = validate_draft(db, post, conn).to_dict()
        ok = ok and checked["ok"]
        issues.extend({**issue, "connection_id": key} for issue in checked["issues"])
        warnings.extend({**warn, "connection_id": key} for warn in checked["warnings"])
        entry = {
            **default_account.account_ref(conn),
            "own_text": own,
            "parts": [
                {"n": n, **_fit(length)}
                for n, length in enumerate(_part_lengths(conn, texts), start=1)
            ],
        }
        if own and not lean:
            entry["text"] = texts
        tag = effective_connection_settings(post, conn.id)
        if networks.supports(conn.platform, "topic_tag") and tag["topic_tag"]:
            entry["topic_tag"] = tag["topic_tag"]
        elif networks.supports(conn.platform, "community") and tag["community_id"]:
            entry["community_id"] = tag["community_id"]
        kind = draft_post_type.effective(post, conn)
        if kind:  # absent on a network with one kind of post
            entry["post_type"] = kind
        if own_settings := draft_network_settings.stored(post, conn):  # absent: defaults
            entry["network_settings"] = own_settings
        entry["issues"] = checked["issues"]
        entries.append(entry)
    draft["validation"] = {"ok": ok, "issues": issues, "warnings": warnings}
    note([connections[key] for key in ids])
    return entries


def list_targets(post, connections: dict) -> Optional[list]:
    """``targets`` for a ``list_drafts`` row of a draft with 2+ accounts."""
    from app.services.post_variants import draft_target_ids

    ids = draft_target_ids(post, connections)
    if len(ids) < 2:
        return None
    return [
        {
            "connection_id": key,
            "platform": connections[key].platform,
            "handle": connections[key].platform_username,
        }
        for key in ids
    ]
