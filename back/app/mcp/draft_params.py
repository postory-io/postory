"""What a ``create_draft`` / ``update_draft`` call's arguments mean: each one
parsed into the operation's params (``drafts_ops``, ``drafts_batch_ops``).

Split out of ``tools_drafts.py`` past the 500-line cap (
when ``network_settings`` joined): the tool module keeps the surface — the
schemas and docstrings a model reads — and this one the parsing between it and
the operation: the first comment's fields, ``scheduled_at``, a ``posts`` batch
and each of its posts over the call's own fields. Nothing here touches the
database or is registered as a tool.
"""

from __future__ import annotations

from typing import Optional

from app.mcp import draft_network_settings, schedule_ops
from app.mcp.common import invalid_argument, parse_uuid
from app.mcp.draft_inputs import (
    NewPost,
    ThreadPart,
    _account_ids,
    _coerce_parts,
    _part_field,
    _to_part_inputs,
    post_type_param,
)
from app.mcp.errors import McpFailure


def comment_params(first_comment: Optional[str], delay: Optional[int]) -> dict:
    """The first-comment fields a call sent, as the web's request takes them:
    a key only when supplied (``""`` clears the comment, ``0`` the delay)."""
    out: dict = {}
    if first_comment is not None:
        out["first_comment"] = first_comment
    if delay is not None:
        from app.schemas.post import normalize_delay_seconds

        try:
            out["first_comment_delay_seconds"] = normalize_delay_seconds(delay)
        except ValueError:
            raise McpFailure(
                "first_comment_delay_seconds is 0 (straight after the last part) or "
                "60 to 7200 seconds.",
                code="validation_failed",
            ) from None
    return out


def when(value, name: str, zone=None):
    """``scheduled_at`` parsed (an instant or ``"next_slot"``), None when not sent."""
    return None if value is None else schedule_ops.parse_when(value, name, zone)


def refuse_media(parts, where: str) -> None:
    # Give direct callers actionable media guidance; the strict ThreadPart model
    # rejects every unsupported key (including empty media_ids) over the wire.
    if any(_part_field(part, "media_ids") for part in parts or []):
        raise McpFailure(
            f"Media cannot be attached while the draft is being created ({where}).",
            code="validation_failed",
            hint="Send library files as `asset_ids`, public links as `media_urls`; both go on part 1. "
            "Media for a later part: attach it to the saved draft.",
        )


def asset_ids_param(asset_ids, where: str) -> list:
    """``asset_ids`` as UUIDs, each once, in order."""
    return list(dict.fromkeys(parse_uuid(one, f"{where}[{i}]") for i, one in enumerate(asset_ids or [])))


def coerce_posts(posts) -> list:
    """``posts`` validated as a list (the index survives), never echoing a value."""
    from pydantic import TypeAdapter, ValidationError

    from app.mcp.draft_inputs import MAX_POSTS
    from app.mcp.input_validation import validation_issues

    if not posts or len(posts) > MAX_POSTS:
        raise invalid_argument(
            f"posts holds 1 to {MAX_POSTS} posts. Split more into calls of {MAX_POSTS}."
        )
    try:
        return TypeAdapter(list[NewPost]).validate_python(list(posts))
    except ValidationError as exc:
        raise McpFailure(
            "posts are not shaped as expected. Each is {parts, connection_ids, "
            "labels, first_comment, scheduled_at, post_type, network_settings, asset_ids}.",
            code="validation_failed",
            issues=validation_issues(exc, set(NewPost.model_fields), "posts"),
        ) from None


def post_params(index: int, post, shared: dict, at, key, zone=None) -> dict:
    """One post of ``posts`` as ``create_draft``'s params: its own fields over
    the call's (``shared``, ``at``); ``zone``: the clock of a time with no offset."""
    where = f"posts[{index}]"
    refuse_media(post.parts, f"{where}.parts")
    try:
        parts = _to_part_inputs(_coerce_parts(post.parts, ThreadPart))
        own_ids = _account_ids(post.connection_ids, post.connection_id)
        own_when = when(post.scheduled_at, f"{where}.scheduled_at", zone)
        comment = (
            comment_params(post.first_comment, None) if post.first_comment is not None else {}
        )
        own_settings = draft_network_settings.parse(post.network_settings)
    except McpFailure as exc:
        exc.message = f"{where}: {exc.message}"
        exc.args = (exc.message,)
        raise
    return {
        **shared,
        **comment,
        # A Set's own are fitted or left off (``set_ops.fit``); this post's are refused as ever.
        **({"comment_from_set": False} if comment else {}),
        **({"labels_from_set": False} if post.labels is not None else {}),
        "parts": parts,
        "versions": None,
        "connection_ids": own_ids or shared["connection_ids"],
        "labels": post.labels if post.labels is not None else shared["labels"],
        "post_type": post_type_param(post.post_type) if post.post_type is not None else shared["post_type"],
        "network_settings": own_settings if own_settings is not None else shared.get("network_settings"),
        "scheduled_at": own_when if own_when is not None else at,
        "asset_ids": asset_ids_param(post.asset_ids, f"{where}.asset_ids"),
        "idempotency_key": key,
    }
