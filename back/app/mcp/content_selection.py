"""Explicit archive selection and account/filter-bound frozen pagination.

Legacy list cursors remain readable on legacy inputs. Every newly emitted
cursor binds the resolved account and complete effective filters; positions
and the initial date window are the only variable-sized fields it carries.
"""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Optional

from pydantic import Field

from app.mcp.common import bad_cursor, cap_text, decode_cursor, encode_cursor, parse_period

Selection = Annotated[Literal["list", "latest", "unique"], Field(max_length=8)]
Cursor = Annotated[Optional[str], Field(max_length=1024)]
Ref = Annotated[Optional[str], Field(min_length=1, max_length=200)]
_KEYS = ("q", "author", "post_id", "reply_id", "run_id", "unanswered_only",
         "include_low_quality", "under_my_posts_only")


def period_inputs(days, since, until) -> dict:
    start, end = parse_period(None, since, until)
    return {"days": days, "since": start.isoformat() if start else None,
            "until": end.isoformat() if end else None}


def bind(params: dict, cursor, connection_id, stream: str, *, strict=False) -> tuple[dict, dict]:
    """Resolve a cursor only after the owning account has been resolved."""
    params = dict(params)
    mode = params.get("selection", "list")
    raw_period = params.get("_period_inputs") or {
        "days": None, "since": params.get("since"), "until": params.get("until"),
    }
    scope = {"account": str(connection_id), "stream": stream, "mode": mode,
             "sort": params.get("sort", "recent"), "period": raw_period,
             **{k: params.get(k) for k in _KEYS}}
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True, default=str).encode()).hexdigest()
    payload = decode_cursor(cursor)
    if payload and payload.get("v") != 2:
        if strict or mode != "list":
            raise bad_cursor()
        params["_cursor_hash"] = digest
        return params, payload
    if payload:
        if payload.get("h") != digest:
            raise bad_cursor()
        window = payload.get("w")
        if not isinstance(window, list) or len(window) != 2 or any(
            v is not None and (not isinstance(v, str) or len(v) > 40) for v in window
        ):
            raise bad_cursor()
        try:
            params["since"], params["until"] = parse_period(None, *window)
        except Exception:
            raise bad_cursor() from None
    params["_cursor_hash"] = digest
    return params, payload


def next_cursor(params: dict, position: dict) -> str:
    window = [params[k].isoformat() if params.get(k) else None for k in ("since", "until")]
    token = encode_cursor({"v": 2, "h": params["_cursor_hash"], "w": window, **position})
    if len(token) > 1024:
        raise bad_cursor()
    return token


def query_params(params: dict) -> dict:
    return {k: v for k, v in params.items() if not k.startswith("_") and k != "selection"}


def apply(body: dict, params: dict, cursor) -> dict:
    """Select one row, or retain explicit ambiguity on every candidate page."""
    mode = params.get("selection", "list")
    if mode == "list":
        return body
    items = body["items"]
    if mode == "unique" and (cursor or len(items) > 1 or body["has_more"]):
        status = "ambiguous"
        compact = []
        for item in items:
            candidate = {k: v for k, v in item.items()
                         if k in {"id", "timestamp", "posted_at", "permalink"}}
            text = item.get("text") or ""
            candidate["text"] = cap_text(text, 240)
            if len(text) > 240:
                candidate["text_truncated"] = True
            if isinstance(item.get("author"), dict):
                candidate["author"] = {k: v for k, v in item["author"].items()
                                       if k in {"username", "display_name"}}
            compact.append(candidate)
        body["items"] = compact
    else:
        status = "matched" if items else "not_found"
        body["has_more"] = False
        body.pop("next_cursor", None)
    filters = {k: params[k] for k in _KEYS if params.get(k) is not None}
    filters.update({k: params[k].isoformat() if params.get(k) else None for k in ("since", "until")})
    if "unanswered_only" in params:
        filters["include_unavailable"] = False
    body["selection"] = {"mode": mode, "status": status, "filters": filters}
    if status == "ambiguous" and not items:
        body["selection"]["hint"] = "No candidates remain on this page. Start a new selection without cursor to resolve the current matches."
    if status == "not_found":
        body["selection"]["hint"] = _empty_hint(params, filters, body.get("freshness") or {})
    return body


def _empty_hint(params: dict, filters: dict, freshness: dict) -> str:
    received = "unanswered_only" in params
    kind = "comment" if received else "post"
    active = [label for key, label in (
        ("q", "text query"), ("author", "author"), ("post_id", "selected parent post" if received else "selected post"),
        ("reply_id", "selected comment"), ("run_id", "import"), ("under_my_posts_only", "own threads only"),
    ) if filters.get(key)]
    if filters.get("since") or filters.get("until"):
        active.append("date range")
    if received:
        if filters.get("unanswered_only"):
            active.append("unanswered only")
        if not filters.get("include_low_quality"):
            active.append("low-quality exclusion")
    hint = f"No available saved {kind} matches."
    if active:
        hint += " Try changing: " + ", ".join(active) + "."
    return hint + " Archive freshness and saved coverage still apply."
