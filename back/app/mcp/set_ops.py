"""The user's Sets in AI apps and the public API:
``list_sets`` / ``GET /api/v1/sets``, ``save_set`` / ``POST /sets`` and
``PATCH /sets/{set}``, ``delete_set`` / ``DELETE /sets/{set}``; and the Set a
``create_draft`` (``POST /drafts``, ``POST /posts``) starts from (:func:`merge`).

A Set is named by its id or its name (any case). Every write is the web's own,
``services/post_sets.py`` (its cap, name rules and refusal codes).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import Field

from app.mcp.errors import McpFailure
from app.models.post_set import MAX_SET_NAME_CHARS, MAX_SETS_PER_USER

#: ``set``: a Set's id, or its name (any case).
SetRef = Annotated[str, Field(min_length=1, max_length=max(36, MAX_SET_NAME_CHARS))]
SetName = Annotated[str, Field(min_length=1, max_length=MAX_SET_NAME_CHARS)]

#: What a call's answer says of the Set it used: accounts dropped, parts skipped.
ANSWER_KEYS = ("dropped_accounts", "skipped")


def entry(db, user_id, row, *, full: bool = True) -> dict:
    """A Set as an answer: its accounts (``connected`` false: dropped on use)
    and, ``full``, its setup."""
    from app.mcp.accounts import platform_name
    from app.mcp.default_account import label_for
    from app.services import post_sets

    described = post_sets.describe(db, user_id, row)
    accounts = []
    for acc in described["accounts"]:
        one = {"connection_id": str(acc["connection_id"]), "platform": acc["platform"],
               "label": label_for(acc["platform"], acc["handle"], acc["display_name"]) or platform_name(acc["platform"])}
        if not acc["connected"]:
            one["connected"] = False
        if full and acc["settings"]:
            one["network_settings"] = acc["settings"]
        accounts.append(one)
    out: dict[str, Any] = {"id": str(row.id), "name": row.name, "accounts": accounts}
    if full:
        for key in ("parts", "first_comment", "first_comment_delay_seconds", "labels", "plug"):
            if described[key] not in (None, [], ""):
                out[key] = described[key]
        out["updated_at"] = described["updated_at"].isoformat()
    return out


def find(db, user_id, wanted: str):
    """The user's Set ``wanted`` names (its id, else its name in any case), or
    ``not_found`` listing the user's Sets. Another user's is never found."""
    from app.services import post_sets

    value = (wanted or "").strip()
    if not value:
        raise McpFailure("set is blank: give a set's id or name.", code="invalid_argument", field="set")
    row = None
    try:
        row = next((r for r in post_sets.list_sets(db, user_id) if r.id == UUID(value)), None)
    except ValueError:
        pass
    if row is None:
        row = post_sets.find_by_name(db, user_id, value)
    if row is None:
        raise McpFailure(
            "No set of this user has that id or name.",
            code="not_found",
            sets=[{"id": str(r.id), "name": r.name} for r in post_sets.list_sets(db, user_id)],
            hint="list_sets lists them; save_set saves a draft as one.",
            hint_id="list_sets",
        )
    return row


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def run_list(caller) -> dict:
    """``list_sets``: every Set of the user by name. Worker thread."""
    from app.services import post_sets

    db = _session()
    try:
        items = [entry(db, caller.user_id, row) for row in post_sets.list_sets(db, caller.user_id)]
        return {"sets": items, "count": len(items), "limit": MAX_SETS_PER_USER}
    finally:
        db.close()


def run_save(caller, post_id: Optional[UUID], name: Optional[str], replace: bool, set_ref: Optional[str] = None,
             changes: Optional[dict] = None) -> dict:
    """``save_set``: the draft ``post_id`` saved as the Set ``name`` (``replace`` overwrites the Set of that name);
    or, without ``post_id``, the Set ``set_ref`` with only ``changes`` changed (and ``name``, renamed), or with no
    ``set_ref`` a new Set ``name`` of ``changes`` (``services/post_set_edit.SetChanges``' fields). Worker thread."""
    from app.mcp.gates import require_plan, require_writer
    from app.services import post_set_edit, post_sets

    sent = post_set_edit.SetChanges(**(changes or {}))
    db = _session()
    try:
        user = require_writer(db, caller)
        if post_id is not None:
            if sent or set_ref is not None:
                raise McpFailure("post_id saves that draft as it is: change the set in a call of its own, with set.",
                                 code="invalid_argument", field="post_id")
            if name is None:
                raise McpFailure("A set needs a name.", code="invalid_argument", field="name")
            existed = post_sets.find_by_name(db, user.id, name) is not None
            row = post_sets.save_from_post(db, user, post_id, name, replace=replace, surface=surface(caller))
            return {"set": entry(db, user.id, row), "created": not existed}
        if set_ref is None and (name is None or sent.account_ids is None):
            raise McpFailure("Give name and connection_ids for a new set, name and post_id to save a draft as one, "
                             "or set and what changes.", code="invalid_argument")
        found = find(db, user.id, set_ref) if set_ref is not None else None
        if not sent:
            if name is None:
                raise McpFailure("Nothing to change: send name or a field of the set.", code="invalid_argument")
            return {"set": entry(db, user.id, post_sets.rename(db, user.id, found.id, name)), "created": False}
        if sent.labels:
            require_plan(user)
        existed = found is not None or post_sets.find_by_name(db, user.id, name) is not None
        _check_changes(db, caller, user, found, sent)
        row = post_set_edit.save(db, user, name, sent, set_id=found.id if found is not None else None,
                                 replace=replace, surface=surface(caller))
        return {"set": entry(db, user.id, row), "created": not existed}
    finally:
        db.close()


def _check_changes(db, caller, user, found, sent) -> None:
    """Refused as ``create_draft`` refuses them: an account the Set does not hold yet that this caller cannot post
    to, a setting its network has not or that is picked per delivery. The rest is the save's."""
    from app.mcp import draft_network_settings
    from app.mcp.draft_accounts import resolve_targets
    from app.services import post_sets

    held = {acc.connection_id: acc.settings for acc in post_sets.content_of(found).accounts} if found else {}
    ids = sent.account_ids if sent.account_ids is not None else list(held)
    new = [cid for cid in ids if cid not in held]
    if new:
        resolve_targets(db, caller, new)
    if sent.settings:
        live = post_sets.connections(db, user.id, ids)
        draft_network_settings.check(db, user, [live[str(i)] for i in ids if str(i) in live], sent.settings,
                                     {str(cid): values for cid, values in held.items()})


def run_delete(caller, set_ref: str) -> dict:
    """``delete_set``: the Set ``set_ref`` names; posts made from it stay. Worker thread."""
    from app.mcp.gates import require_writer
    from app.services import post_sets

    db = _session()
    try:
        user = require_writer(db, caller)
        found = find(db, user.id, set_ref)
        brief = {"id": str(found.id), "name": found.name}
        post_sets.delete(db, user.id, found.id)
        return {**brief, "deleted": True}
    finally:
        db.close()


def surface(caller) -> str:
    """Where a Set was saved or used, for its events: the chat, the API, an AI app."""
    if getattr(caller, "in_app", False):
        return "chat"
    return "api" if getattr(caller, "key_kind", None) is not None else "mcp"


# --------------------------------------------------------------------------- #
# create_draft set=
# --------------------------------------------------------------------------- #
def resolve(caller, set_ref: str) -> dict:
    """What ``create_draft`` takes from the Set ``set_ref``, as its own raw
    params: ``connection_ids`` (still connected, in order), ``parts``,
    ``first_comment``, ``first_comment_delay_seconds``, ``network_settings``,
    ``labels``; plus ``set_id``, ``set_revision``, ``set_plug`` and
    ``dropped_accounts``. Worker thread."""
    from app.services import post_sets

    db = _session()
    try:
        row = find(db, caller.user_id, set_ref)
        used = post_sets.resolve(db, caller.user_id, row)
        content = used.content
        out: dict[str, Any] = {
            "connection_ids": [conn.id for conn in used.accounts],
            "platforms": [conn.platform for conn in used.accounts],
            "set_id": row.id,
            "set_name": row.name,
            "set_revision": row.updated_at.isoformat(),
            "dropped_accounts": used.dropped,
        }
        if content.parts:
            out["parts"] = [{"text": text} for text in content.parts]
        if content.first_comment:
            out["first_comment"] = content.first_comment
            if content.first_comment_delay_seconds is not None:
                out["first_comment_delay_seconds"] = content.first_comment_delay_seconds
        settings = used.settings
        if settings:
            out["network_settings"] = {UUID(cid): values for cid, values in settings.items()}
        if content.labels:
            out["labels"] = list(content.labels)
        if content.plug:
            out["set_plug"] = used.plug_fields()
        return out
    finally:
        db.close()


def revision(caller, set_ref: str) -> str:
    """The Set's revision (its ``updated_at``), for a call's reuse key. Worker thread."""
    db = _session()
    try:
        return find(db, caller.user_id, set_ref).updated_at.isoformat()
    finally:
        db.close()


def params_of(from_set: dict) -> dict:
    """The keys a Set adds to ``create_draft``'s params past the call's own:
    its per-account settings (``set_settings``, laid under the call's in
    :func:`apply_settings`), its id and revision, its plug, the accounts it
    dropped. ``{}`` with no Set."""
    if not from_set:
        return {}
    out = {key: from_set[key] for key in ("set_id", "set_name", "set_revision", "dropped_accounts")}
    for flag in ("labels_from_set", "parts_from_set", "comment_from_set"):
        if from_set.get(flag):
            out[flag] = True
    out["set_settings"] = from_set.get("network_settings") or {}
    if from_set.get("set_plug"):
        out["set_plug"] = from_set["set_plug"]
    return out


#: The call's own fields that, when sent, beat the same field in a Set's account settings.
_CALL_FIELDS = ("topic_tag", "community_id", "share_with_followers", "post_type")


def drop_unpaid_labels(user, params: dict) -> None:
    """A Set's labels on an account in view mode (no plan): left off, the draft
    still made (``skipped: ["labels"]``); labels the call sent are refused as
    ever (``require_plan``)."""
    from app.services.access import SubscriptionRequired, require_write_access

    if not (params.get("labels_from_set") and params.get("labels")):
        return
    try:
        require_write_access(user)
    except SubscriptionRequired:
        params["labels"] = None
        params["skipped_labels"] = True


def fit(params: dict, targets) -> None:
    """What came from the Set made to fit the draft's accounts (``targets``),
    which may be fewer than the Set's: a first comment or Auto-plug none of
    them takes is left off (``skipped``), a thread none takes is one post. What
    the call sent itself is refused as ever. In place."""
    from app.services import post_sets

    skipped = params.setdefault("set_skipped", []) if params.get("set_id") is not None else []
    if not targets or params.get("set_id") is None:
        return
    if params.get("comment_from_set") and not post_sets.takes_comment(targets):
        params.pop("first_comment", None)
        params.pop("first_comment_delay_seconds", None)
        skipped.append(post_sets.SKIPPED_FIRST_COMMENT)
    if params.get("set_plug") and not post_sets.takes_plug(targets, params["set_plug"]):
        params["set_plug"] = None
        skipped.append(post_sets.SKIPPED_AUTO_PLUG)
    if params.get("parts_from_set"):
        texts = [part.content for part in params["parts"]]
        fitting = post_sets.fitting_parts(targets, texts)
        if len(fitting) != len(texts):
            params["parts"] = [params["parts"][0].model_copy(update={"content": fitting[0]})]
            skipped.append(post_sets.SKIPPED_THREAD)


def apply_settings(params: dict, targets) -> None:
    """``params["network_settings"]``: the Set's settings for the draft's
    accounts (``targets``), minus a field the call sent itself, with the call's
    ``network_settings`` laid over (they win). In place; nothing without a Set."""
    from_set = params.get("set_settings")
    if not from_set:
        return
    ids = {conn.id for conn in targets}
    sent = {key for key in _CALL_FIELDS if params.get(key) is not None}
    base = {
        cid: {key: value for key, value in fields.items() if key not in sent}
        for cid, fields in from_set.items()
        if cid in ids
    }
    params["network_settings"] = merge_settings({cid: f for cid, f in base.items() if f}, params.get("network_settings"))


def merge_settings(from_set: Optional[dict], given: Optional[dict]) -> Optional[dict]:
    """The Set's ``network_settings`` with the call's laid over, field by field
    (a field the call sent wins)."""
    if not from_set:
        return given
    out = {cid: dict(fields) for cid, fields in from_set.items()}
    for cid, fields in (given or {}).items():
        out[cid] = {**out.get(cid, {}), **fields}
    return out


def plug_for(db, caller, user, plug: Optional[dict]) -> tuple[dict, Optional[UUID], list[str]]:
    """A Set's Auto-plug for a draft an AI app or API key makes: applied only
    with the publish scope, a live grant and the plan's Auto-plug, bound to
    that grant (as ``set_auto_plug``); else skipped. ``(fields, grant_id,
    skipped)``. Holds the grant in the write's transaction."""
    from app.mcp.registry import SCOPE_PUBLISH, required_for
    from app.services import post_sets

    if not plug:
        return {}, None, []
    skipped = ([], None, [post_sets.SKIPPED_AUTO_PLUG])
    scopes = getattr(caller, "scopes", None) or ()
    if any(needed not in scopes for needed in required_for(SCOPE_PUBLISH)):
        return {}, None, skipped[2]
    if not post_sets.plug_allowed(user):
        return {}, None, skipped[2]
    grant_id = getattr(caller, "grant_id", None)
    if grant_id is not None:
        from app.services.publish.mcp_authorization import hold_grant

        # Any denial (a stop, a pause, publishing switched off): nothing to fire later.
        if hold_grant(db, user_id=user.id, grant_id=grant_id) is not None:
            return {}, None, skipped[2]
    return dict(plug), grant_id, []


def carry(source: dict, target: dict) -> dict:
    """``target`` with ``source``'s :data:`ANSWER_KEYS` (an answer rebuilt
    after the write keeps them)."""
    for key in ANSWER_KEYS:
        if source.get(key):
            target[key] = source[key]
    return target


__all__ = ["ANSWER_KEYS", "SetName", "SetRef", "apply_settings", "carry", "params_of", "entry", "find", "fit", "merge_settings", "plug_for",
           "resolve", "revision", "run_delete", "run_list", "run_save"]
