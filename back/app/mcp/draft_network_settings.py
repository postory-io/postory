"""``network_settings`` on the draft tools: an account's
own post settings — the ones the web composer's settings panel sets.

``{connection_id: {field: value}}``: each key an account of THIS draft, each
value fields of that account's network settings model
(``services/networks/settings_models.py``; ``get_platform_rules``
``settings_schema`` serves it). Only what is passed changes; ``null`` clears a
field back to its default (``""`` too on a text field, which the model reads
as none); the other fields keep.

One validator for every surface: the values go into the write's
``connection_platform_settings``, which ``services/posts`` merges through
``post_variants.merge_platform_settings`` (the network's model; the composer's
path). :func:`check` runs that same merge before anything is written, so a
batch refuses before its first draft is saved, and answers it in MCP's shape:
``network_settings_invalid`` with ``platform``, ``connection_id`` and
``errors [{field, code}]``. A field whose schema widget is ``cover`` (a
library file's id: YouTube's ``thumbnail_media_id``) is checked by the cover
check (``publish_media_youtube.cover_problem``) at save too. A field the
creator picks on Postory's review screen per delivery
(``x-postory-creator-preview``, TikTok's) is refused with ``creator_preview``:
stored on a draft it would never be sent.

``network_settings`` wins over the call's ``post_type``, ``topic_tag``,
``community_id`` and ``share_with_followers`` for the account it names: it is
merged last (``merge``), and on an edit the primary's top-level field is not
sent (``drafts_ops.update``).

The read-back (:func:`stored`): each account's settings that differ from its
network's defaults, absent when none — ``post_type``, ``topic_tag`` and
``community_id`` keep their own keys in the answer.
"""

from __future__ import annotations

from typing import Any, Optional

from app.mcp import networks
from app.mcp.errors import McpFailure

#: The call's own fields an account's ``network_settings`` replaces on the primary
#: (``drafts_ops.update`` leaves the top-level one out).
TOP_LEVEL = ("topic_tag", "community_id", "share_with_followers")
#: The schema widget of a field that holds a library file's id.
COVER_WIDGET = "cover"


def parse(raw, where: str = "network_settings") -> Optional[dict]:
    """``{UUID: {field: value}}``, or None when not sent. A key that is no id or
    a value that is no object is refused, naming the key."""
    if raw is None:
        return None
    from app.mcp.common import parse_uuid

    if not isinstance(raw, dict):
        raise McpFailure(f"{where} is an object: {{connection_id: {{field: value}}}}.",
                         code="invalid_argument")
    out: dict = {}
    for key, fields in raw.items():
        cid = parse_uuid(str(key), f"{where} key")
        if not isinstance(fields, dict):
            raise McpFailure(f"{where}[{key}] is an object of that account's settings: {{field: value}}.",
                             code="invalid_argument")
        out[cid] = {**out.get(cid, {}), **fields}
    return out


def _accounts(targets) -> list:
    from app.mcp.default_account import account_ref

    return [account_ref(c) for c in targets]


def _target(targets, cid):
    found = next((c for c in targets if c.id == cid), None)
    if found is None:
        raise McpFailure(
            f"network_settings names {cid}, which is not an account of this draft.",
            code="invalid_argument",
            accounts=_accounts(targets),
            hint="Use one of the draft's accounts (name a new one in connection_ids too).",
        )
    return found


def _keys(conn) -> frozenset:
    provider = networks.provider(conn.platform)
    return provider.setting_keys() if provider is not None else frozenset()


def _check_fields(conn, fields: dict) -> None:
    keys = _keys(conn)
    unknown = sorted(set(fields) - keys)
    if not unknown:
        return
    network = networks.name(conn.platform)
    lead = f"network_settings for {conn.id}: {', '.join(unknown)} "
    raise McpFailure(
        lead + (f"is not a {network} setting; its settings: {', '.join(sorted(keys))}." if keys
                else f"is not a setting: a {network} account takes no post settings."),
        code="invalid_argument",
        connection_id=str(conn.id),
        platform=conn.platform,
        fields=unknown,
        settings=sorted(keys),
    )


def _check_creator_preview(conn, fields: dict) -> None:
    """A field the creator picks on Postory's review screen for each delivery
    (``x-postory-creator-preview``, TikTok's rules): a value is refused, never saved
    and silently not sent; ``null`` (clear) passes. The schedule or publish answers
    that screen's link (``preview_url``)."""
    provider = networks.provider(conn.platform)
    keys = [k for k in (provider.creator_preview_keys() if provider is not None else ()) if fields.get(k) is not None]
    if not keys:
        return
    network = networks.name(conn.platform)
    raise McpFailure(
        f"network_settings for {conn.id}: {', '.join(keys)} {'is' if len(keys) == 1 else 'are'} picked by the "
        f"creator on Postory's {network} review screen for each delivery, never set on a draft. Leave "
        f"{'it' if len(keys) == 1 else 'them'} out: schedule_draft or publish_draft answers that screen's link "
        "(preview_url) for the user to open.",
        code="creator_preview",
        message_id="creator_preview",
        connection_id=str(conn.id),
        platform=conn.platform,
        fields=keys,
    )


def _invalid(conn, errors: list) -> McpFailure:
    # A whole-model rule has no field (``__root__``): its code names it.
    names = ", ".join(dict.fromkeys(
        str(e.get("field") or "").split(".")[0] if e.get("field") not in (None, "", "__root__")
        else str(e.get("code")) for e in errors))
    return McpFailure(
        f"These {networks.name(conn.platform)} settings are not valid: {names or 'see errors'}.",
        code="network_settings_invalid",
        connection_id=str(conn.id),
        platform=conn.platform,
        errors=errors,
    )


def _input(conn, values: dict):
    """``values`` as the write's ``ConnectionPlatformSettingsInput``; a value its
    field type refuses (``made_for_kids: "maybe"``) is ``network_settings_invalid``."""
    from pydantic import ValidationError

    from app.schemas.post import ConnectionPlatformSettingsInput

    try:
        return ConnectionPlatformSettingsInput(**values)
    except ValidationError as exc:
        errors = [{"field": ".".join(str(p) for p in err["loc"]) or "__root__", "code": err["type"]}
                  for err in exc.errors()]
    # The other fields through the network's model too, so one refusal names
    # every bad field; a whole-model rule (no field) is left to the save.
    from app.services.networks.settings_models import NetworkSettingsInvalid

    bad = {e["field"].split(".")[0] for e in errors}
    rest = {k: v for k, v in values.items() if k not in bad and v is not None}
    try:
        networks.provider(conn.platform).validate_settings(rest)
    except NetworkSettingsInvalid as more:
        errors += [e for e in more.errors if e["field"].split(".")[0] in rest]
    raise _invalid(conn, errors)


def _check_cover(db, user_id, conn, fields: dict) -> None:
    from app.services.publish_media_youtube import cover_asset, cover_problem

    properties = (networks.provider(conn.platform).settings_schema().get("properties") or {})
    for name, value in fields.items():
        if not value or (properties.get(name) or {}).get("x-postory-widget") != COVER_WIDGET:
            continue
        problem = cover_problem(cover_asset(db, user_id, value))
        if problem is not None:
            raise McpFailure(
                problem[1],
                code=problem[0],
                connection_id=str(conn.id),
                platform=conn.platform,
                field=name,
                hint="list_media_library type=image lists the library's image ids; "
                "save_media_to_library adds a draft's image.",
                hint_id="cover_from_library",
            )


def check(db, user, targets, settings: Optional[dict], stored: Optional[dict] = None) -> None:
    """Refuse ``network_settings`` before anything is written: an id that is not
    an account of the draft (``targets``), a field its network has not, a value
    its model refuses (merged over the account's ``stored`` entry, as the save
    will), a cover that is not the user's live JPEG or PNG library file, a value
    for a field the creator picks on Postory's review screen (``creator_preview``)."""
    if not settings:
        return
    from fastapi import HTTPException

    from app.services.post_variants import merge_platform_settings

    for cid, fields in settings.items():
        conn = _target(targets, cid)
        _check_creator_preview(conn, fields)
        _check_fields(conn, fields)
        values = _input(conn, fields).model_dump(exclude_unset=True)
        try:
            merge_platform_settings(
                {str(cid): dict((stored or {}).get(str(cid)) or {})},
                {str(cid): values},
                platforms={str(cid): conn.platform},
            )
        except HTTPException as exc:
            errors = (getattr(exc, "fields", None) or {}).get("errors")
            if errors is None:
                raise
            raise _invalid(conn, errors) from None
        _check_cover(db, user.id, conn, fields)


def merge(base: dict, targets, settings: Optional[dict]) -> dict:
    """``base`` (``connection_platform_settings``: id → input) with each named
    account's ``network_settings`` laid over its entry (they win)."""
    if not settings:
        return base
    out = dict(base)
    for cid, fields in settings.items():
        conn = _target(targets, cid)
        known = out[cid].model_dump(exclude_unset=True) if cid in out else {}
        out[cid] = _input(conn, {**known, **fields})
    return out


def drop_top_level(payload: dict, targets, settings: Optional[dict]) -> None:
    """An edit's top-level ``topic_tag``/``community_id``/``share_with_followers``
    left out where the primary's ``network_settings`` names it: ``update_post``
    applies a top-level field after the entry, and ``network_settings`` wins."""
    if settings and targets:
        for key in set(TOP_LEVEL) & set(settings.get(targets[0].id) or {}):
            payload.pop(key, None)


def stored(post, conn) -> dict:
    """``conn``'s stored settings on ``post`` that differ from its network's
    defaults (``post_plan.network_settings_for``, what a delivery freezes), plus
    ``is_ghost``/``share_with_followers`` off their defaults; ``post_type`` has
    its own key. ``{}`` when none."""
    if conn is None:
        return {}
    from app.services.post_plan import network_settings_for
    from app.services.post_variants import effective_connection_settings

    out = network_settings_for(post, conn)
    out.pop("post_type", None)
    keys = _keys(conn)
    legacy: dict[str, Any] = effective_connection_settings(post, conn.id)
    if "is_ghost" in keys and legacy["is_ghost"]:
        out["is_ghost"] = True
    if "share_with_followers" in keys and not legacy["share_with_followers"]:
        out["share_with_followers"] = False
    return out


__all__ = ["check", "merge", "parse", "drop_top_level", "stored", "TOP_LEVEL"]
