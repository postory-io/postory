"""``/api/v1/drafts`` writes — create, edit, archive, restore, duplicate, delete, and a draft's
delivery: preflight → publish now, or schedule.

Each route runs one MCP operation through the guard (``v1_invoke``), so a
call is the MCP call: same scope (``postory:drafts`` for the draft, the
publish scope for a delivery), rate bucket taken once, kill switch, audit row
(transport ``rest``) and credits. A body's field names are the operation's
own parameter names (``tests/unit/api_v1`` checks it). A write made with an
API key is stamped ``created_via`` ``api``.

Publishing now is two calls: the preflight mints a single-use
``confirmation_token``; ``/publish`` spends it. No approval step: the key's
publish permission is the consent.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import CREDITS_OUTLOOK, Answer, SoldOutlook, op, public_router
from app.api.v1_invoke import (
    api_operation,
    idempotent,
    invoke,
    json_answer,
    problem_response,
    run_operation,
)
from app.edition_text import sold
from app.mcp import networks, tools_removal
from app.mcp.draft_inputs import (
    MAX_DRAFT_ACCOUNTS,
    MAX_DRAFT_ASSETS,
    MAX_POSTS,
    AccountId,
    EditPart,
    EditPostType,
    EditVersion,
    NetworkSettings,
    NewAssetIds,
    NewPost,
    NewVersion,
    PartDelay,
    PostType,
    ThreadPart,
)
from app.schemas.post import MAX_FIRST_COMMENT_CHARS
from app.models.post_label import MAX_LABEL_NAME_CHARS, MAX_LABELS_PER_POST
from app.mcp.ratelimit import RateClass
from app.mcp.tools_drafts import MAX_MEDIA_URLS
from app.mcp.tools_media import URL_CAP
from app.mcp.registry import SCOPE_DRAFTS, ToolClass
from app.services.post_delivery_validation import MAX_PARTS

router = public_router("Drafts")

PostId = Annotated[str, Path(max_length=36)]
IdOrNone = Annotated[Optional[str], Field(default=None, max_length=36)]
#: Label names, as ``create_draft``/``update_draft`` take them (a new name makes one).
LabelNames = Annotated[
    Optional[list[Annotated[str, Field(max_length=MAX_LABEL_NAME_CHARS)]]],
    Field(default=None, max_length=MAX_LABELS_PER_POST),
]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


#: One wording per field the create, edit and ``/posts`` bodies share.
_ACCOUNTS = (
    "Every account the post is for (`connection_id`s from `GET /accounts`), the first "
    f"primary; at most {MAX_DRAFT_ACCOUNTS}. Omitted: the default account, else the only one."
)
_VERSIONS = (
    "An account's own text where it differs from `parts`: `{connection_id, parts}`, one per account, "
    f"at most {MAX_DRAFT_ACCOUNTS}. Media stays on the shared `parts`."
)
_COMMUNITY = networks.fill("{networks_with:community} only: the id of a Community to post in.")
_FOLLOWERS = networks.fill(
    "{networks_with:community} only, with `community_id`: also show the Community post to your followers "
    "(default `true`)."
)
_EVENT_DATE = (
    "The post's slot on the Postory calendar (ISO 8601, in your Postory time zone when it has no offset). Not a publish time: "
    "scheduling is `POST /drafts/{post_id}/schedule`."
)
_TOPIC = networks.fill("{networks_with:topic_tag} only: the post's topic tag, up to 50 characters.")
_POST_TYPE = networks.fill(
    "The kind of post where a network has several ({post_types}): set on every account of the post whose "
    "network offers it, skipped on the others; refused (`422 invalid_argument`, `capability: post_type`) when "
    "no account offers it."
)
_NETWORK_SETTINGS = (
    "Each account's own post settings, as the composer's settings panel sets them: `{connection_id: {field: "
    "value}}`, each key an account of this post, each value fields of that account's network settings "
    "(`GET /platforms/{platform}/rules` `settings_schema`; a field marked `x-postory-no-default`, such as "
    "YouTube's `title`, `privacy_status` and `made_for_kids`, must be set before the post is scheduled or "
    "published). Only the fields sent change; `null` clears one back to its default. A cover field "
    "(`thumbnail_media_id`) takes the `id` of a JPEG or PNG in your media library (`GET /media-library?type=image`; "
    "`POST /media-library` saves a draft's image there). A field marked `x-postory-options` takes one of the "
    "account's own choices: `account_choices` of `GET /platforms/{platform}/rules?connection_id=…` "
    "(`POST /accounts/{connection_id}/choices/{field}` makes one). For its account it wins over `post_type`, `topic_tag`, "
    "`community_id` and `share_with_followers`. Refused, nothing saved: `422 invalid_argument` (not an account "
    "of the post, or not a setting of its network: `settings` lists them), `422 network_settings_invalid` "
    "(`platform`, `errors` `[{field, code}]`), `422 cover_unavailable`, `cover_unsupported_type` or "
    "`cover_too_large`, `422 creator_preview` (a field the creator picks on Postory's review screen for each "
    "delivery, not in the served `settings_schema`; the schedule answers its `preview_url`). Answers show each account's `network_settings` that differ from the defaults."
)
_PREVIEW = "`true` makes a read-only public link to the post, opened with no login: `preview_url`."
_CONNECTION = (
    "With 2+ accounts on the draft: only this account (a `connection_id`). Omitted: every account of the draft."
)
_FIRST_COMMENT = networks.fill(
    "A reply to part 1 sent after the last part, by the post's {networks_with:first_comment} accounts only "
    "(`draft.first_comment_note` names the others); refused when no account of the post takes one. Checked "
    "against each account's own text limit (`422 first_comment_too_long`)."
)
_MEDIA_URLS = (
    f"Public `https://` links to image or video files, at most {MAX_MEDIA_URLS}, attached to part 1 in this order "
    "before the post is scheduled or published. A link that cannot be attached refuses the request and nothing is "
    "saved. With `posts`, only when it holds one post."
)
_ASSET_IDS = (
    f"Ids of your media library files (`GET /media-library`, or the `asset_id` of a generated image or video), at most "
    f"{MAX_DRAFT_ASSETS}, attached to part 1 in this order, before any `media_urls`, and before the post is scheduled or "
    "published. One that cannot be attached refuses the request and nothing is saved. With `posts`: inside each post."
)
_COMMENT_DELAY = "Seconds after the last part before the first comment goes out: 0 (straight after) or 60-7200."
FirstComment = Annotated[Optional[str], Field(default=None, max_length=MAX_FIRST_COMMENT_CHARS)]
_KEY = (
    "A UUID you choose: a retry with the same key answers the first result (`replayed: true`) instead of "
    "doing it again. The `Idempotency-Key` header does the same for the whole request."
)


class DraftFields(_Body):
    """What a new draft holds."""

    parts: Annotated[Optional[list[ThreadPart]], Field(default=None, min_length=1, max_length=MAX_PARTS)] = Field(
        None,
        description=f"The post, or a thread of 1 to {MAX_PARTS} parts in order, part 1 first. Text only: media by link is "
        "`media_urls`, from your media library `asset_ids`; or attach it to the saved draft with `POST /media` or "
        "`POST /drafts/{post_id}/media/from-url`. Required unless `set` gives the text (or media is sent).",
    )
    set: Annotated[Optional[str], Field(max_length=40)] = Field(
        None,
        description="Start from a saved set (its id or name, `GET /sets`): its accounts, account settings, text, "
        "first comment, labels and Auto-plug; a field you send wins. Disconnected accounts of the set are "
        "left out (`dropped_accounts`); an Auto-plug needs the publish permission"
        + sold(", its labels a plan (else `skipped`)") + ".",
    )
    connection_ids: Annotated[
        Optional[list[AccountId]], Field(default=None, max_length=MAX_DRAFT_ACCOUNTS)
    ] = Field(None, description=_ACCOUNTS)
    versions: Annotated[
        Optional[list[NewVersion]], Field(default=None, max_length=MAX_DRAFT_ACCOUNTS)
    ] = Field(None, description=_VERSIONS)
    community_id: Annotated[Optional[str], Field(max_length=32)] = Field(None, description=_COMMUNITY)
    share_with_followers: Optional[bool] = Field(None, description=_FOLLOWERS)
    event_date: Annotated[Optional[str], Field(max_length=40)] = Field(None, description=_EVENT_DATE)
    topic_tag: Annotated[Optional[str], Field(max_length=50)] = Field(None, description=_TOPIC)
    post_type: PostType = Field(None, description=_POST_TYPE + " Omitted: the post's media decide.")
    network_settings: NetworkSettings = Field(None, description=_NETWORK_SETTINGS)
    labels: LabelNames = Field(
        None,
        description=f"Names of your labels for the post, at most {MAX_LABELS_PER_POST} of up to "
        f"{MAX_LABEL_NAME_CHARS} characters; a new name makes the label.",
    )
    share_preview: Optional[bool] = Field(None, description=_PREVIEW)
    first_comment: FirstComment = Field(None, description=_FIRST_COMMENT)
    first_comment_delay_seconds: PartDelay = Field(None, description=_COMMENT_DELAY)
    media_urls: Annotated[
        Optional[list[Annotated[str, Field(max_length=URL_CAP)]]], Field(default=None, max_length=MAX_MEDIA_URLS)
    ] = Field(None, description=_MEDIA_URLS)
    asset_ids: NewAssetIds = Field(None, description=_ASSET_IDS)


class CreateDraftBody(DraftFields):
    #: ``create_draft``'s ``posts`` and ``scheduled_at``.
    parts: Annotated[Optional[list[ThreadPart]], Field(default=None, min_length=1, max_length=MAX_PARTS)] = Field(
        None,
        description=f"The post, or a thread of 1 to {MAX_PARTS} parts in order, part 1 first. Text only: media by link is "
        "`media_urls`, from your media library `asset_ids`; or attach it to the saved draft with `POST /media` or "
        "`POST /drafts/{post_id}/media/from-url`. Not with `posts`.",
    )
    posts: Annotated[Optional[list[NewPost]], Field(default=None, min_length=1, max_length=MAX_POSTS)] = Field(
        None,
        description=f"Several posts in one request instead of `parts`: 1 to {MAX_POSTS}, each `{{parts, "
        "connection_ids, labels, first_comment, scheduled_at, post_type, network_settings, asset_ids}`; a field a post omits "
        "takes this request's. "
        "Answers `drafts` (and `deliveries`).",
    )
    scheduled_at: Annotated[Optional[str], Field(max_length=40)] = Field(
        None,
        description='Also schedule the post (with `posts`: each post without its own) on every account: ISO 8601 '
        '(in your Postory time zone when it has no offset), 2 minutes to 30 days from now, or `"next_slot"` (`409 slots_off` when an account\'s posting slots '
        f'are off). The accounts{sold(",", " and")} times{sold(" and the credits")} '
        "of every delivery are checked before anything is saved; then each delivery is checked as "
        "`POST /drafts/{post_id}/schedule` checks it and answered in `deliveries` (`ok`, or its `error`; that "
        "post stays a draft).",
    )
    idempotency_key: IdOrNone = Field(None, description=_KEY)


class UpdateDraftBody(_Body):
    """Only what is sent changes."""

    parts: Annotated[Optional[list[EditPart]], Field(default=None, min_length=1, max_length=MAX_PARTS)] = Field(
        None,
        description="REPLACES the thread: send every part to keep, each with the `id` `GET /drafts/{post_id}` "
        "gave it (part 1 has none). A part left out is deleted with its attachments.",
    )
    connection_ids: Annotated[
        Optional[list[AccountId]], Field(default=None, max_length=MAX_DRAFT_ACCOUNTS)
    ] = Field(None, description=f"REPLACES the draft's accounts, the first primary; at most {MAX_DRAFT_ACCOUNTS}.")
    versions: Annotated[
        Optional[list[EditVersion]], Field(default=None, max_length=MAX_DRAFT_ACCOUNTS)
    ] = Field(
        None,
        description="Per account: `parts` replaces its own text, `use_shared_text: true` drops it so the account "
        "takes the shared `parts` again. Accounts not listed keep theirs.",
    )
    community_id: Annotated[Optional[str], Field(max_length=32)] = Field(
        None, description=_COMMUNITY + ' `""` clears it.',
    )
    share_with_followers: Optional[bool] = Field(None, description=_FOLLOWERS)
    event_date: Annotated[Optional[str], Field(max_length=40)] = Field(None, description=_EVENT_DATE)
    topic_tag: Annotated[Optional[str], Field(max_length=50)] = Field(None, description=_TOPIC + ' `""` clears it.')
    post_type: EditPostType = Field(
        None, description=_POST_TYPE + ' `null` or `""`: back to what the post\'s media make it.',
    )
    network_settings: NetworkSettings = Field(None, description=_NETWORK_SETTINGS)
    labels: LabelNames = Field(
        None, description="REPLACES the post's labels by name (`[]` clears them; a new name makes the label).",
    )
    first_comment: FirstComment = Field(None, description=_FIRST_COMMENT + ' `""` removes it.')
    first_comment_delay_seconds: PartDelay = Field(None, description=_COMMENT_DELAY)


class PreflightBody(_Body):
    connection_id: IdOrNone = Field(
        None,
        description="With 2+ accounts on the draft: check only this account. Omitted: every account, each "
        "answered in `deliveries` with its own `confirmation_token`.",
    )


class PublishBody(_Body):
    confirmation_token: Annotated[str, Field(max_length=128)] = Field(
        description="From `POST /drafts/{post_id}/preflight` for this post and account: single-use, valid 10 "
        "minutes, void once the draft changes.",
    )
    connection_id: IdOrNone = Field(
        None, description="The account to publish to. Omitted: the account the token was issued for.",
    )
    idempotency_key: IdOrNone = Field(None, description=_KEY)
    allow_republish: Optional[bool] = Field(
        None,
        description="`true` publishes a post already published to this account again, on purpose (otherwise "
        "`409 already_published`).",
    )


class ScheduleBody(_Body):
    scheduled_at: Annotated[str, Field(max_length=40)] = Field(
        description='When to publish: ISO 8601 (in your Postory time zone when it has no offset), 2 minutes to 30 days from now; or '
        '`"next_slot"`, the account\'s next free posting slot (`409 slots_off` when its posting slots are off).',
    )
    connection_id: IdOrNone = Field(None, description=_CONNECTION)
    idempotency_key: IdOrNone = Field(
        None,
        description="A UUID you choose: a retry with the same key answers the delivery it queued, while that "
        "delivery exists. Use a new key for each new schedule.",
    )
    share_preview: Optional[bool] = Field(None, description=_PREVIEW)
    allow_republish: Optional[bool] = Field(
        None,
        description="`true` schedules a post already published to this account again, on purpose (otherwise "
        "`409 already_published`).",
    )


class DraftWriteAnswer(Answer):
    #: The draft's id, as ``POST /posts`` and ``GET /drafts/{post_id}`` name it
    #: (also ``draft.id``, kept for clients that read it).
    post_id: Optional[str] = None
    draft: Optional[dict] = None
    preview_url: Optional[str] = None
    #: ``posts`` sent: every draft saved, in order.
    drafts: Optional[list[dict]] = None
    #: ``scheduled_at`` sent: one entry per account of each scheduled post.
    deliveries: Optional[list[dict]] = None
    credits_outlook: SoldOutlook = CREDITS_OUTLOOK
    #: ``set`` sent: its accounts that were disconnected, left out of the draft.
    dropped_accounts: Optional[list[dict]] = None
    #: ``set`` sent: what of it was not applied (``auto_plug``).
    skipped: Optional[list[str]] = None


class PreflightAnswer(Answer):
    ok: Optional[bool] = None
    confirmation_token: Optional[str] = None
    deliveries: Optional[list[dict[str, Any]]] = Field(
        None, description="Several accounts on the draft: one answer per account (`connection_id`, `label`, `ok`, "
        "its own `confirmation_token`); the top level then has no token.",
    )
    all_ok: Optional[bool] = Field(None, description="Several accounts: whether every one passed.")


class PublishAnswer(Answer):
    status: Optional[str] = None
    task_id: Optional[str] = None


class ScheduleAnswer(Answer):
    scheduled_post_id: Optional[str] = None
    deliveries: Optional[list[dict[str, Any]]] = Field(
        None, description="Several accounts on the draft: one line per account (`ok`, `scheduled_post_id`, or "
        "`error`). A `201` can hold refused lines: read each `ok`.",
    )
    all_ok: Optional[bool] = Field(None, description="Several accounts: whether every one was queued.")
    preview_url: Optional[str] = None
    credits_outlook: SoldOutlook = CREDITS_OUTLOOK


class RemovedAnswer(Answer):
    #: An archive (``removal_ops.archived_answer``): the posts list's Archive
    #: tab, where a post that never went out is restored, or deleted for good by hand.
    archive_url: Optional[str] = Field(
        None, description="An archive: the Postory Archive's link, where a post that never went out is restored, "
        "or deleted by hand.",
    )


# A permanent delete is the API's, never an AI
# app's — `delete_draft` left the MCP catalog in MCP 2.0.0 and runs here as a
# REST-only operation: the same body, scope, DELETE class and bucket, and the
# same audit row (tool `delete_draft`, `target_post_id`).
api_operation(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.DELETE, rate_class=RateClass.DELETE,
    title="Delete a draft permanently", destructive=True, extract_targets=tools_removal.post_target,
)(tools_removal.delete_draft)


def with_preview(result) -> dict:
    """``preview_url`` on a write's answer: the post's public preview link
    (``/p/<token>``) as the operation answered it, or null. ``share_preview:
    true`` makes one; ``create_draft`` answers it on ``draft``,
    ``schedule_draft`` at the top (``services/post_share_links``)."""
    if isinstance(result, dict):
        url = result.get("preview_url") or (result.get("draft") or {}).get("preview_url")
        result = {**result, "preview_url": url}
    return result


def draft_id(result) -> Optional[str]:
    if isinstance(result, dict):
        return (result.get("draft") or {}).get("id")
    return None


def draft_answer(result) -> dict:
    """A create/edit answer: ``post_id`` at the top (B7 qa: one field for every
    answer that names a draft) and ``preview_url``."""
    result = with_preview(result)
    if isinstance(result, dict) and draft_id(result):
        result = {"post_id": draft_id(result), **result}
    return result


@router.post(
    "/drafts", status_code=201, response_model=DraftWriteAnswer,
    openapi_extra=op("create_draft", errors=(400, 404, 409, 422), idempotent=True),
)
async def post_draft(request: Request, caller: ApiCaller, body: CreateDraftBody) -> Response:
    """Save a new draft (or thread), or several (`posts`); with `scheduled_at`
    also schedule it on every account. `Idempotency-Key` replays the first
    answer for 24 hours."""

    async def answer() -> Response:
        try:
            result = await run_operation("create_draft", caller, **body.model_dump(exclude_none=True))
        except Exception as exc:  # noqa: BLE001 — the guard audited it
            return problem_response(exc, caller)
        return json_answer(draft_answer(result), 201)

    return await idempotent(request, caller, answer)


@router.patch("/drafts/{post_id}", response_model=DraftWriteAnswer, openapi_extra=op("update_draft", errors=(400, 404, 409, 422)))
async def patch_draft(caller: ApiCaller, post_id: PostId, body: UpdateDraftBody) -> Response:
    """Edit a draft: only what is sent changes; `parts` replaces the thread."""
    try:
        fields = body.model_dump(exclude_none=True)
        if "post_type" in body.model_fields_set and body.post_type is None:
            fields["post_type"] = ""  # an explicit null clears it, as `""` does
        result = await run_operation("update_draft", caller, post_id=post_id, **fields)
    except Exception as exc:  # noqa: BLE001 — the guard audited it
        return problem_response(exc, caller)
    return json_answer(draft_answer(result))


@router.delete("/drafts/{post_id}", response_model=RemovedAnswer, openapi_extra=op("delete_draft", errors=(404, 409)))
async def delete_draft(caller: ApiCaller, post_id: PostId) -> Response:
    """Delete a draft permanently, with its attachments. `POST …/archive` is reversible.
    A post that was ever published is refused (`409 conflict`)."""
    return await invoke("delete_draft", caller, post_id=post_id)


@router.post(
    "/drafts/{post_id}/archive", response_model=RemovedAnswer, openapi_extra=op("archive_draft", errors=(404, 409)),
)
async def archive_draft(caller: ApiCaller, post_id: PostId) -> Response:
    """Move a draft to the archive (`POST …/restore` brings back one that never went out)."""
    return await invoke("archive_draft", caller, post_id=post_id)


@router.post(
    "/drafts/{post_id}/restore", response_model=DraftWriteAnswer,
    openapi_extra=op("restore_draft", errors=(404, 409)),
)
async def restore_draft(caller: ApiCaller, post_id: PostId) -> Response:
    """Bring an archived post back to the drafts, as the Archive's Restore does: a
    draft again, dated its cancelled delivery's time (none: its own day, or
    today when that is past), nothing scheduled again. A post that was ever
    published, or a scheduled one: `409 conflict`. Already a draft: `200`."""
    try:
        result = await run_operation("restore_draft", caller, post_id=post_id)
    except Exception as exc:  # noqa: BLE001 — the guard audited it
        return problem_response(exc, caller)
    return json_answer(draft_answer(result))


class DuplicateBody(_Body):
    idempotency_key: IdOrNone = Field(None, description=_KEY)


@router.post(
    "/drafts/{post_id}/duplicate", status_code=201, response_model=DraftWriteAnswer,
    openapi_extra=op("duplicate_draft", errors=(404, 409), idempotent=True),
)
async def duplicate_draft(
    request: Request, caller: ApiCaller, post_id: PostId, body: Optional[DuplicateBody] = None,
) -> Response:
    """Copy any post (a draft, scheduled, published or archived) into a new draft,
    as the app's Duplicate does: its parts, each part's media with alt text, its
    labels and account settings; no schedule, no reply target. Every stored file
    is copied or nothing is saved (`503 storage_unavailable`: retry;
    `429 media_library_full`); `media_not_copied` counts source files no longer
    stored (a body `idempotency_key` replay leaves it out). `Idempotency-Key`
    replays the first answer for 24 hours."""

    async def answer() -> Response:
        try:
            result = await run_operation(
                "duplicate_draft", caller, post_id=post_id,
                **(body.model_dump(exclude_none=True) if body else {}),
            )
        except Exception as exc:  # noqa: BLE001 — the guard audited it
            return problem_response(exc, caller)
        return json_answer(draft_answer(result), 201)

    return await idempotent(request, caller, answer)


@router.post(
    "/drafts/{post_id}/preflight", response_model=PreflightAnswer,
    openapi_extra=op("preflight_publish", errors=(400, 402, 404, 409, 422)),
)
@networks.doc
async def preflight_draft(
    caller: ApiCaller, post_id: PostId, body: Optional[PreflightBody] = None,
) -> Response:
    """Check[$ and price$] publishing NOW; an ok answer carries a single-use
    `confirmation_token` (10 minutes). A draft with several accounts
    answers `deliveries`, each account with its own token: publish once per
    token. Nothing is published[$ or charged$]. A {creator_confirmed} account answers no
    token but the issue `tiktok_consent_required` with a `preview_url`: the account's owner opens it, signed in to
    Postory, chooses who sees the post and confirms, which publishes it."""
    return await invoke(
        "preflight_publish", caller, post_id=post_id,
        **(body.model_dump(exclude_none=True) if body else {}),
    )


@router.post(
    "/drafts/{post_id}/publish", response_model=PublishAnswer,
    openapi_extra=op("publish_draft", errors=(400, 402, 404, 409, 422), idempotent=True),
)
async def publish_draft(
    request: Request, caller: ApiCaller, post_id: PostId, body: PublishBody,
) -> Response:
    """Publish now with the preflight's `confirmation_token`. Waits for the outcome; a thread with part
    delays answers once part 1 is live, with the remaining parts."""

    async def answer() -> Response:
        return await invoke("publish_draft", caller, post_id=post_id, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.post(
    "/drafts/{post_id}/schedule", status_code=201, response_model=ScheduleAnswer,
    openapi_extra=op("schedule_draft", errors=(400, 402, 404, 409, 422), idempotent=True),
)
@networks.doc
async def schedule_draft(
    request: Request, caller: ApiCaller, post_id: PostId, body: ScheduleBody,
) -> Response:
    """Queue a draft for `scheduled_at` (2 minutes to 30 days away); no
    confirmation. Several accounts and no `connection_id`: one delivery each.
    Only {creator_confirmed} asks for one: its delivery is refused with the issue `tiktok_consent_required` and a
    `preview_url`, which the account's owner opens, signed in to Postory, to choose who sees the post and confirm;
    that schedules it for the time you sent."""

    async def answer() -> Response:
        try:
            result = await run_operation(
                "schedule_draft", caller, post_id=post_id, **body.model_dump(exclude_none=True),
            )
        except Exception as exc:  # noqa: BLE001 — the guard audited it
            return problem_response(exc, caller)
        return json_answer(with_preview(result), 201)

    return await idempotent(request, caller, answer)


__all__ = ["router", "DraftFields", "with_preview", "draft_id", "draft_answer"]
