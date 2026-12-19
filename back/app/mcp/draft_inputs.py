"""The draft tools' inputs: a thread's parts and an account's own version.

Split out of ``tools_drafts.py`` at the 500-line cap (when
``versions`` joined ``parts``): the part and version models a model's call is
validated against, and the coercion that turns them into the service layer's
inputs without ever echoing a value. ``tools_drafts`` (the four tools),
``tools_bulk`` and ``bulk_drafts_ops`` read them from here.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, WithJsonSchema
from pydantic.json_schema import SkipJsonSchema

from app.mcp import networks
from app.mcp.common import parse_uuid
from app.mcp.errors import McpFailure
from app.mcp.input_validation import InputModel, validation_issues
from app.models.post_label import MAX_LABEL_NAME_CHARS, MAX_LABELS_PER_POST
from app.schemas.post import MAX_FIRST_COMMENT_CHARS
from app.services.post_delivery_validation import MAX_PARTS
from app.services.media_types import MAX_MEDIA_PER_POST

#: The widest platform text ceiling (X's), the same number
#: ``post_delivery_validation`` enforces; Threads and Bluesky are narrower and
#: their limits are preflight issues, so a draft over them still saves.
PART_TEXT_CAP = 25_000
#: Per-part attachment ceiling (``media.MAX_MEDIA_PER_POST``). A bound, not a
#: platform rule: the connectors enforce their own smaller limits at publish.
MEDIA_PER_PART_CAP = MAX_MEDIA_PER_POST
#: How many accounts one draft may name. Above any real user's X, Threads,
#: Bluesky and LinkedIn accounts; a bound, not a plan rule.
MAX_DRAFT_ACCOUNTS = 10

MediaId = Annotated[str, Field(max_length=36)]
PartId = Annotated[Optional[str], Field(max_length=36)]
AccountId = Annotated[str, Field(max_length=36)]


# --------------------------------------------------------------------------- #
# Parameters
# --------------------------------------------------------------------------- #
class NewPart(InputModel):
    # One part on create, and of an account's version: text only. No
    # docstring: it was served in every schema that holds a
    # part, and `create_draft`/`update_draft` say it ("text only").
    #
    # No ``media_ids`` on purpose. Every ``PostMedia`` row belongs to a post, so
    # while the post is being created there is no id that could be valid —
    # advertising the field would invite an agent to send one and believe it
    # took (``create_draft`` refuses a non-empty value rather than dropping it).
    text: Annotated[str, Field(max_length=PART_TEXT_CAP)] = ""


#: ``post_type``: the kind of post on the accounts whose
#: network offers it (``draft_post_type``). The enum is every provider's kinds
#: (``networks.post_type_ids``); the value is checked per account. On an edit
#: ``""`` clears it.
def _post_type(*extra: str):
    schema = {"type": "string", "enum": [*networks.post_type_ids(), *extra]}
    return Optional[Annotated[str, Field(max_length=16), WithJsonSchema(schema)]]


PostType = _post_type()
EditPostType = _post_type("")

#: ``network_settings``: ``{connection_id: {field: value}}``,
#: an account's own post settings (``draft_network_settings``). Served as a bare
#: object of objects: the fields are each network's (``get_platform_rules``
#: ``settings_schema``), checked per account on save.
NETWORK_SETTINGS_SCHEMA = {"type": "object", "additionalProperties": {"type": "object"}}
NetworkSettings = Optional[Annotated[
    dict[str, dict[str, Any]], Field(max_length=MAX_DRAFT_ACCOUNTS), WithJsonSchema(NETWORK_SETTINGS_SCHEMA),
]]
#: ``create_draft``'s own, described once (``update_draft`` points at it).
NETWORK_SETTINGS_RULE = (
    "Network Settings: {connection_id: {field: value}}; only fields sent change, null clears one; wins over the "
    "call's own fields; answers show those off the defaults."
)
NetworkSettingsParam = Optional[Annotated[
    dict[str, dict[str, Any]], Field(max_length=MAX_DRAFT_ACCOUNTS),
    WithJsonSchema({**NETWORK_SETTINGS_SCHEMA, "description": NETWORK_SETTINGS_RULE}),
]]


def post_type_param(value: Optional[str]) -> Optional[str]:
    """``post_type`` as sent, trimmed and lower-cased (``""`` clears)."""
    return None if value is None else value.strip().lower()


#: A part's wait after the previous part went out (``schemas.post``, the
#: column CHECKs): 0 = straight after, else 1 minute .. 2 hours.
PartDelay = Annotated[Optional[int], Field(ge=0, le=7200)]


class ThreadPart(NewPart):
    # One part of the shared thread on create: text plus
    # ``delay_seconds``, the wait after the previous part (parts 2..N; part 1
    # has none and ignores it). An account's version stays text only
    # (``NewPart``): delays are the thread's, as in the web composer.
    delay_seconds: PartDelay = None


class EditPart(ThreadPart):
    # One part on update. ``id``: the part id from ``get_draft`` (part 1 has
    # none) — keep it to keep the part; a part whose id is dropped is deleted
    # with its attachments. ``media_ids``: omit to keep this part's
    # attachments; a list replaces them (what it leaves out moves to part 1;
    # nothing is deleted). Served as the schema's description until
    # (~300 characters in two tools, a copy of ``update_draft``'s docstring),
    # which paid for ``versions`` with it.
    #
    # The rest of the rule — ``update_draft``'s own docstring is where a model
    # reads it. A list is the whole truth about
    # this part: it re-orders this part's media, or re-homes media from another
    # part of the same draft onto it, and anything it leaves out is DETACHED
    # and handed back to part 1, where the user can re-attach it. On parts 2..N
    # ``[]`` therefore leaves the part with no attachments; part 1 IS that pool,
    # so a list there cannot detach anything. Nothing here deletes a stored file
    # — only ``remove_media`` does. A part left with neither text nor media is
    # refused, because saving one would drop the part.
    #
    # ``None`` (the default) is the sentinel that carries "not supplied" through
    # pydantic — a ``[]`` default cannot be told from a caller's own empty list,
    # and that was one silent way to destroy a media-only part.
    id: PartId = None
    media_ids: Optional[
        Annotated[list[MediaId], Field(max_length=MEDIA_PER_PART_CAP)]
    ] = None


VersionParts = Annotated[list[NewPart], Field(min_length=1, max_length=MAX_PARTS)]


class NewVersion(InputModel):
    # One account's own copy: its whole thread, text only; media
    # stays on the shared parts. No docstring: it would be served in the
    # schema on every session, and the tool's docstring says it.
    connection_id: AccountId
    parts: VersionParts


class EditVersion(InputModel):
    # `update_draft`: `parts` replaces that account's copy, `use_shared_text`
    # drops it so the account takes the shared parts again.
    connection_id: AccountId
    parts: Optional[VersionParts] = None
    use_shared_text: Optional[bool] = None


NewVersions = Annotated[Optional[list[NewVersion]], Field(max_length=MAX_DRAFT_ACCOUNTS)]
EditVersions = Annotated[Optional[list[EditVersion]], Field(max_length=MAX_DRAFT_ACCOUNTS)]


Parts = Annotated[list[ThreadPart], Field(min_length=1, max_length=MAX_PARTS)]
EditParts = Annotated[
    Optional[list[EditPart]], Field(min_length=1, max_length=MAX_PARTS)
]


#: ``create_draft`` ``posts``: how many posts one call saves.
MAX_POSTS = 10


AssetId = Annotated[str, Field(max_length=36)]
#: Library files on a new post in the call that makes it: a video just generated took a second call, so a
#: second card, and the first card showed the post without it (claude.ai).
MAX_DRAFT_ASSETS = 10
NewAssetIds = Optional[Annotated[list[AssetId], Field(max_length=MAX_DRAFT_ASSETS)]]


class NewPost(InputModel):
    # One post of a ``create_draft`` batch: its thread, and what
    # may differ per post; an omitted field takes the call's own. No
    # ``versions`` (one post's own text per account is ``update_draft``'s)
    # and no docstring: ``create_draft``'s says it, once.
    parts: Parts
    connection_ids: Optional[
        Annotated[list[AccountId], Field(max_length=MAX_DRAFT_ACCOUNTS)]
    ] = None
    labels: Optional[
        Annotated[
            list[Annotated[str, Field(max_length=MAX_LABEL_NAME_CHARS)]],
            Field(max_length=MAX_LABELS_PER_POST),
        ]
    ] = None
    first_comment: Optional[Annotated[str, Field(max_length=MAX_FIRST_COMMENT_CHARS)]] = None
    scheduled_at: Optional[Annotated[str, Field(max_length=40)]] = None
    post_type: PostType = None
    network_settings: NetworkSettings = None
    asset_ids: NewAssetIds = None
    # Accepted, in no served schema, folded into this post's `connection_ids`
    # as the call's own hidden `connection_id` is (`errors.HIDDEN_PARAMS`).
    connection_id: SkipJsonSchema[Optional[AccountId]] = None


NewPosts = Annotated[Optional[list[NewPost]], Field(min_length=1, max_length=MAX_POSTS)]


def _part_field(part, name: str):
    """One field of a part however it arrived — model or raw dict.

    The registry wrapper is what FastMCP validates against, so a real call
    hands these in as models; a direct in-process call (a test, a future
    service caller) hands in dicts.
    """
    if isinstance(part, dict):
        return part.get(name)
    return getattr(part, name, None)


def _part_text(part) -> str:
    value = _part_field(part, "text")
    return value if isinstance(value, str) else ""


#: One ``TypeAdapter`` per part model, built once. Constructing one builds a
#: schema, and this is on a write path.
_PART_ADAPTERS: dict[type[BaseModel], TypeAdapter] = {}


def _part_list_adapter(model: type[BaseModel]) -> TypeAdapter:
    if model not in _PART_ADAPTERS:
        _PART_ADAPTERS[model] = TypeAdapter(list[model])
    return _PART_ADAPTERS[model]


def _coerce_parts(raw, model: type[BaseModel]) -> list[BaseModel]:
    """Validate the part list ourselves, and never echo what was in it.

    Validating ourselves is deliberate: a direct in-process call bypasses
    FastMCP's schema validation entirely, so the caps in ``NewPart`` would only
    hold over the wire. Pydantic's own message can quote the offending value,
    which an error must never do — so the failure carries the
    field paths and the error kinds, and nothing else.

    The list is validated as a LIST (``TypeAdapter``), because a per-part
    ``model_validate`` loses the index: an agent told ``parts.text`` is too long
    does not know which part to shorten.
    """
    if not raw:
        raise McpFailure(
            "parts must hold at least one part.", code="validation_failed"
        )
    if len(raw) > MAX_PARTS:
        raise McpFailure(
            f"A thread can hold at most {MAX_PARTS} parts.",
            code="validation_failed",
        )
    try:
        return _part_list_adapter(model).validate_python(list(raw))
    except ValidationError as exc:
        raise McpFailure(
            "parts are not shaped as expected. Each part is {text, delay_seconds} "
            "(update also takes id and media_ids).",
            code="validation_failed",
            issues=validation_issues(exc, set(model.model_fields), "parts"),
        ) from exc


def _to_part_inputs(parts: list[BaseModel]) -> list:
    """The service layer's ``PartInput`` list, ids parsed.

    ``getattr`` for the two edit-only fields: a create part is text only
    (``NewPart``), and this builds the same ``PartInput`` for both.
    """
    from app.schemas.post import PartInput

    out = []
    for index, part in enumerate(parts):
        # Only a delay the caller sent reaches the service: an omitted one keeps
        # the part's stored delay on an edit (``posts.parts.apply_thread_parts``).
        # Part 1 has none (it goes first), as in the web composer.
        sent = "delay_seconds" in getattr(part, "model_fields_set", ()) and index > 0
        out.append(
            PartInput(
                id=parse_uuid(getattr(part, "id", None), f"parts[{index}].id"),
                content=part.text,
                media_ids=[
                    parse_uuid(value, f"parts[{index}].media_ids")
                    for value in getattr(part, "media_ids", None) or []
                ],
                **({"delay_seconds": _delay(part.delay_seconds, index)} if sent else {}),
            )
        )
    return out


def _delay(value, index: int) -> Optional[int]:
    """A part's wait as the web stores it (None: straight after), or a refusal
    naming the part — never the service's pydantic error."""
    from app.schemas.post import normalize_delay_seconds

    try:
        return normalize_delay_seconds(value)
    except ValueError:
        raise McpFailure(
            f"parts[{index}].delay_seconds is 0 (straight after the previous part) "
            "or 60 to 7200 seconds.",
            code="validation_failed",
        ) from None


def _account_ids(connection_ids, connection_id) -> Optional[list[UUID]]:
    """``connection_ids`` parsed, the hidden ``connection_id`` alias folded in
    (``errors.HIDDEN_PARAMS``; ``draft_accounts.fold_ids``)."""
    from app.mcp.draft_accounts import fold_ids

    ids = [
        parse_uuid(value, f"connection_ids[{index}]")
        for index, value in enumerate(connection_ids or [])
    ]
    return fold_ids(ids, parse_uuid(connection_id, "connection_id"))


def _coerce_versions(raw, model: type[BaseModel]) -> Optional[list[dict]]:
    """``versions`` validated like ``parts`` (field paths, never values) and
    flattened to ``{connection_id, parts: [text], use_shared_text}``."""
    if raw is None:
        return None
    try:
        rows = _part_list_adapter(model).validate_python(list(raw))
    except ValidationError as exc:
        raise McpFailure(
            "versions are not shaped as expected. Each is {connection_id, parts: "
            "[{text}]} (update also takes use_shared_text).",
            code="validation_failed",
            issues=validation_issues(
                exc, set(model.model_fields) | set(NewPart.model_fields), "versions"
            ),
        ) from exc
    return [
        {
            "connection_id": parse_uuid(row.connection_id, f"versions[{index}].connection_id"),
            "parts": [part.text for part in row.parts] if row.parts else None,
            "use_shared_text": bool(getattr(row, "use_shared_text", None)),
        }
        for index, row in enumerate(rows)
    ]
