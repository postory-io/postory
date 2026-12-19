"""The upload card over several drafts: one upload, every draft.

A model that makes several drafts in one request calls
``attach_media_from_chat`` once for each: the first call shows the card and
the others join it (``upload_tokens.claim``). (A draft for several accounts,
is one target whose file must suit each account.) Their token then
reaches ``access.targets`` — the card's own draft part first, then each one
that joined — and nothing else. This module is the three verbs for such a
token; a one-draft token never comes here (``upload_card_ops``).

* **Upload**: the received file goes through the SAME attach once per target
  (``media_ops.attach_one`` with ``card_fetch``, which re-reads the received
  bytes from the start), so each draft gets its own row and R2 object, its own
  platform rule (X 20 images or 1 GIF or 1 video, Threads JPEG/PNG only,
  Bluesky), its own dedupe and position. One target refusing never blocks the
  others; the answer lists each target's outcome. Only when every target
  refused is the upload an error. The MEDIA budget is charged once per upload
  that stored a new row anywhere — never per target, never for a refusal or a
  duplicate (the rule).
* **Remove**: the rows one upload made are remembered per card
  (``upload_tokens.remember_upload``), so Remove takes that file off every
  target it went to — resolved on the server from the clicked row, never from
  ids the card sends for other drafts.
* **State**: the first target's state as before, plus ``targets`` (each draft
  part's platform, handle, media, rule) and the rules of every platform.
"""

from __future__ import annotations

import logging
import time
from typing import IO, Optional
from uuid import UUID

from app.mcp import errors, ratelimit, upload_tokens
from app.mcp.errors import McpFailure
from app.mcp.ratelimit import RateClass

logger = logging.getLogger(__name__)


#: A target the state could not read (its draft deleted): no platform to name.
UNKNOWN_LABEL = "A draft"


def _label(platform: Optional[str]) -> str:
    from app.mcp import networks

    return networks.name(platform) if networks.provider(platform) is not None else UNKNOWN_LABEL


def _refusal(exc: BaseException) -> dict:
    """``{code, message}`` of one target's refusal, in our own words."""
    body = errors.error_body(exc)
    code = str(body.get("code") or "internal_error")
    if code == "internal_error":
        logger.error("upload card: a target failed", exc_info=exc,
                     extra={"failure_kind": "mcp_upload_card_error"})
    return {"code": code, "message": str(body.get("message") or "")}


def _all_refused(targets: list, refusals: list) -> BaseException:
    """The error of an upload no target took: the one reason when they agree
    (a HEIC file, an empty file), else each platform's own."""
    first_exc, first = refusals[0]
    if all(r == first for _exc, r in refusals):
        return first_exc
    lines = []
    for target, (_exc, refusal) in zip(targets, refusals):
        line = f"{target.get('label', UNKNOWN_LABEL)}: {refusal['message']}"
        if line not in lines:
            lines.append(line)
    return McpFailure(" ".join(lines), code=first["code"])


def upload(access, fileobj: IO[bytes], file_name: Optional[str]) -> dict:
    """One file onto every target of the card (module docstring)."""
    from app.mcp.media_ops import attach_one
    from app.mcp.upload_card_ops import _record, _size_of, card_fetch
    from app.mcp.widgets.payloads_media_upload import attached_item

    started = time.monotonic()
    summary = {"action": "upload", "part": access.part, "size_bytes": _size_of(fileobj),
               "targets": len(access.targets)}
    fetch = card_fetch(fileobj)
    results: list[dict] = []
    refusals: list = []
    members: dict = {}
    sha = None
    stored_new = False
    first_media = None
    for post_id, part in access.targets:
        row = {"post_id": str(post_id), "part": part}
        try:
            body = attach_one(
                access.caller, post_id=post_id, part=part,
                file_name=(file_name or "")[:120] or None,
                url="upload://card", fetch=fetch,
            )
        except Exception as exc:  # noqa: BLE001 — one draft never blocks the rest
            refusal = _refusal(exc)
            refusals.append((exc, refusal))
            results.append({**row, "status": "refused", **refusal})
            continue
        media = body["media"]
        duplicate = media.get("duplicate") is True
        stored_new = stored_new or not duplicate
        sha = sha or body.get("content_sha")
        members[upload_tokens.target_key(post_id, part)] = media["id"]
        first_media = first_media or media
        results.append({**row, "status": "duplicate" if duplicate else "added",
                        "media": attached_item(media)})
    if first_media is None:
        _describe(results, _safe_state(access))
        exc = _all_refused(results, refusals)
        _record(access, summary, started, exc=exc)
        raise exc
    if stored_new:
        ratelimit.charge(access.caller.user_id, RateClass.MEDIA)
    upload_id = upload_tokens.remember_upload(access.card_id, sha, members)
    current = _safe_state(access)
    _describe(results, current)
    summary.update(content_sha=sha, media_type=first_media.get("type"), stored=len(members))
    result = {"media": attached_item(first_media), "results": results, "state": current}
    if upload_id:
        result["upload_id"] = upload_id
    _record(access, summary, started, response=result)
    return result


def _safe_state(access) -> Optional[dict]:
    """The card's state after a write, or None when it cannot be read — the
    write already happened and its answer must still reach the card."""
    try:
        return state(access)
    except Exception:  # noqa: BLE001
        logger.warning("upload card: state after a write failed", exc_info=True)
        return None


def _describe(results: list, current: Optional[dict]) -> None:
    """Each result gains its draft's platform, label and handle."""
    by_target = {
        (t["post_id"], t["part"]): t for t in (current or {}).get("targets") or []
    }
    for row in results:
        target = by_target.get((row["post_id"], row["part"])) or {}
        platform = target.get("platform")
        if platform:
            row["platform"] = platform
        row["label"] = _label(platform)
        if target.get("handle"):
            row["handle"] = target["handle"]


def remove(access, media_id: UUID) -> dict:
    """Take one uploaded file off every target it went to. The clicked row
    must be on one of the card's targets; the rest of its group comes from
    the server's own record of the upload."""
    from app.mcp import media_ops
    from app.mcp.upload_card_ops import _record

    started = time.monotonic()
    summary = {"action": "delete", "part": access.part, "media_id": str(media_id),
               "targets": len(access.targets)}
    try:
        current = state(access)
        on_target = {
            m.get("id"): (t["post_id"], t["part"])
            for t in current["targets"] for m in t["media"]
        }
        clicked = str(media_id)
        if clicked not in on_target:
            raise McpFailure("That attachment is not on these drafts.", code="not_found")
        _group, rows = upload_tokens.upload_groups(access.card_id).get(clicked, (None, {}))
        wanted = {}
        for target in current["targets"]:
            key = upload_tokens.target_key(target["post_id"], target["part"])
            ids = {m.get("id") for m in target["media"]}
            candidate = clicked if on_target[clicked] == (target["post_id"], target["part"]) else rows.get(key)
            if candidate and candidate in ids:
                wanted[candidate] = target
        removed: list[str] = []
        refused: list = []
        for mid, target in wanted.items():
            try:
                media_ops.remove(access.caller, {"post_id": UUID(target["post_id"]),
                                                 "media_id": UUID(mid)})
                removed.append(mid)
            except Exception as exc:  # noqa: BLE001 — the other drafts still go
                refused.append((exc, {**_refusal(exc), "label": _label(target["platform"])}))
        if not removed:
            raise refused[0][0]
    except Exception as exc:
        _record(access, summary, started, exc=exc)
        raise
    result = {"removed": {"id": clicked}, "removed_ids": removed, "state": _safe_state(access)}
    if refused:
        result["not_removed"] = [
            {"label": r["label"], "code": r["code"], "message": r["message"]} for _e, r in refused
        ]
    _record(access, summary, started, response=result)
    return result


def state(access) -> dict:
    """The first target as ``upload_card_ops.state`` draws it, plus every
    target under ``targets``. A draft that is gone (deleted, not found) drops
    out — the card's own one too, so the others still draw; only
    when none is left does the read fail, with the first draft's reason."""
    from app.mcp.media_chat_ops import FORMATS
    from app.mcp.upload_card_ops import part_state

    caller = access.caller
    entries = []
    first_failure = None
    for post_id, part in access.targets:
        try:
            entries.append(part_state(caller, post_id, part, handle=True))
        except Exception as exc:  # noqa: BLE001 — a gone draft; a fault re-raises
            if errors.error_body(exc).get("code") == "internal_error":
                raise
            first_failure = first_failure or exc
    if not entries:
        raise first_failure
    groups = upload_tokens.upload_groups(access.card_id)
    for entry in entries:
        for item in entry["media"]:
            group = groups.get(item.get("id"))
            if group:
                item["upload_id"] = group[0]
    out = dict(entries[0])
    keys = ("post_id", "part", "platform", "handle", "accounts", "editable", "media", "remaining")
    out["targets"] = [
        {**{k: e[k] for k in keys if k in e}, "label": _label(e["platform"])} for e in entries
    ]
    out.pop("handle", None)
    out.pop("accounts", None)
    out["editable"] = any(e["editable"] for e in entries)
    out["rule_lines"] = [*dict.fromkeys(line for entry in entries for line in entry["rule_lines"][:-1]), FORMATS]
    out["rules"] = " ".join(out["rule_lines"])
    out["limits"] = {
        "image_bytes": max(e["limits"]["image_bytes"] for e in entries),
        "video_bytes": max(e["limits"]["video_bytes"] for e in entries),
        "audio_bytes": max(e["limits"]["audio_bytes"] for e in entries),
    }
    return out
