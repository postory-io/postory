"""``/api/v1/imports`` — an account's data refreshes: price, start, cancel
and follow one (the MCP import tools, same scopes and credits).

The route names are the import product's, kept for clients:
what they run is one refresh of the account, cached for an hour.
The import-era fields are still accepted so an old client gets a clear
``422 parameter_retired`` naming the replacement, or are ignored where the
refresh already does what they asked; each is marked deprecated."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import (
    ACCOUNT_ERRORS,
    Answer,
    connection_query,
    cursor_query,
    limit_query,
    op,
    public_router,
)
from app.api.v1_invoke import invoke
from app.edition_doc import ALWAYS_ZERO
from app.edition_text import sold
from app.mcp import import_runs_ops
from app.mcp.tools_import import ConfirmationToken, ConnectionId, PostRef, RunKind, RunTrigger, Stream

router = public_router("Imports")

class ImportRunsAnswer(Answer):
    items: list[dict[str, Any]]
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None


class ImportRunAnswer(Answer):
    id: Optional[str] = Field(None, description="The run, as a read or a cancel answers it.")
    run_id: Optional[str] = Field(None, description="The run, as `POST /imports` answers it.")
    kind: Optional[str] = None
    status: Optional[str] = None
    new: Optional[dict[str, int]] = Field(None, description="What it saved, by stream; a stream with nothing new is left out.")
    credits_charged: Optional[float] = Field(None, description=ALWAYS_ZERO)
    created_at: Optional[str] = None
    completed_at: Optional[str] = None


@router.get("/imports", response_model=ImportRunsAnswer, openapi_extra=op("list_import_runs", errors=ACCOUNT_ERRORS))
async def get_imports(
    caller: ApiCaller,
    connection_id: Annotated[Optional[str], connection_query()] = None,
    limit: Annotated[Optional[int], limit_query(import_runs_ops.LIST_CAP, import_runs_ops.LIST_DEFAULT, "runs")] = None,
    cursor: Annotated[Optional[str], cursor_query(512)] = None,
    kind: Annotated[Optional[RunKind], Query(
        description="Only runs of this kind: `refresh`, `voice` (a writing profile rebuild) or `connect`; "
        "`import`, `update`, `voice_refresh`, `scan` and `reset` are older runs.",
    )] = None,
    trigger: Annotated[Optional[RunTrigger], Query(
        description="Only runs started this way: `user` (the Postory app), `analytics`, `chat`, `mcp` (an AI app "
        "or an API key, a read's refresh too), `connect` or `admin`; `auto`, `mcp_auto` and `scan` are older runs.",
    )] = None,
) -> Response:
    """The account's data refreshes and style rebuilds, newest first."""
    return await invoke(
        "list_import_runs", caller, connection_id=connection_id, limit=limit,
        cursor=cursor, kind=kind, trigger=trigger,
    )


@router.get("/imports/{run_id}", response_model=ImportRunAnswer, openapi_extra=op("get_import_run", errors=(404,)))
async def get_import(
    caller: ApiCaller,
    run_id: Annotated[str, Path(max_length=36)],
    wait_s: Annotated[Optional[int], Query(
        description=f"Seconds to wait for the run to finish before answering, 0-{import_runs_ops.MAX_WAIT_S} "
        "(default 0).",
    )] = None,
) -> Response:
    """One run's status and counts; `wait_s` waits for it to finish, briefly."""
    return await invoke("get_import_run", caller, run_id=run_id, wait_s=wait_s)


# --------------------------------------------------------------------------- #
# Writes: the MCP import tools — price, start, cancel a refresh
# --------------------------------------------------------------------------- #
class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


_ACCOUNT = "The account (a `connection_id` from `GET /accounts`). Omitted: the default account, else the only one."
_IGNORED = "Retired: a refresh fetches the whole account; accepted and ignored."
_RETIRED_COUNT = "Retired with full imports: sending it answers `422 parameter_retired`."
_RETIRED_POSTS = (
    "Retired: a refresh fetches the comments under the last week's posts; sending it answers "
    "`422 parameter_retired`."
)


def _retired(description: str) -> Any:
    return Field(None, deprecated=True, description=description)


class ImportQuoteBody(_Body):
    connection_id: ConnectionId = Field(None, description=_ACCOUNT)
    mode: Optional[Literal["update", "import"]] = Field(
        None, deprecated=True,
        description=f"Retired: `update` or none {sold('prices', 'quotes')} the refresh; `import` answers `422 parameter_retired`.",
    )
    streams: Optional[list[Stream]] = _retired(_IGNORED)
    posts_count: Optional[int] = _retired(_RETIRED_COUNT)
    replies_count: Optional[int] = _retired(_RETIRED_COUNT)
    received_replies_count: Optional[int] = _retired(_RETIRED_COUNT)
    post_ids: Annotated[Optional[list[PostRef]], Field(max_length=5)] = _retired(_RETIRED_POSTS)


class StartImportBody(_Body):
    connection_id: ConnectionId = Field(None, description=_ACCOUNT)
    wait_s: Optional[int] = Field(
        None,
        description="Seconds to wait for the refresh to land before answering, up to 25 (default 25; 0 answers "
        "at once).",
    )
    confirmation_token: ConfirmationToken = _retired(
        "Retired with full imports: a refresh needs no token; sending one answers `422 parameter_retired`."
    )
    mode: Optional[Literal["update", "import", "metrics"]] = Field(
        None, deprecated=True,
        description="Retired: `update`, `metrics` or none starts the refresh; `import` answers "
        "`422 parameter_retired`.",
    )
    streams: Optional[list[Stream]] = _retired(_IGNORED)
    post_ids: Annotated[Optional[list[PostRef]], Field(max_length=5)] = _retired(_RETIRED_POSTS)
    days: Optional[int] = _retired(_IGNORED)


class ImportSettingsBody(_Body):
    connection_id: ConnectionId = Field(None, description=_ACCOUNT)
    autoupdate_enabled: Optional[bool] = _retired("Retired with automatic updates.")
    autoupdate_streams: Optional[list[Stream]] = _retired("Retired with automatic updates.")
    autoupdate_interval_days: Optional[int] = _retired("Retired with automatic updates.")
    rewrite_existing: Optional[bool] = _retired("Retired with automatic updates.")


class ImportQuoteAnswer(Answer):
    price: Optional[float] = Field(None, description=ALWAYS_ZERO)
    charge_now: Optional[float] = None
    cached_until: Optional[str] = None
    what_it_fetches: Optional[str] = None


class ImportSettingsAnswer(Answer):
    pass


@router.post(
    "/imports/quote", response_model=ImportQuoteAnswer,
    openapi_extra=op("preflight_import", errors=(404, 409)),
)
async def post_import_quote(caller: ApiCaller, body: ImportQuoteBody) -> Response:
    """[$The price of refreshing the account (1 credit), what a refresh now
    would charge (0 while the last one is under an hour old, until
    `cached_until`) and what|What a refresh of the account$] it fetches. Nothing is started[$ or charged$]."""
    return await invoke("preflight_import", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/imports", response_model=ImportRunAnswer,
    openapi_extra=op("start_import", errors=(402, 404, 409)),
)
async def post_import(caller: ApiCaller, body: StartImportBody) -> Response:
    """Refresh the account: posts of the last 90 days with their counts (at
    most 200), the profile and comments under the last week's posts. Under an
    hour since the last refresh: `cached: true`[$, 0 credits$]; a refresh already
    running: `joined: true`[$, no extra charge$]; otherwise [$1 credit, charged only
    when the data lands|one starts$]. `wait_s` waits briefly; `GET /imports/{run_id}`
    follows it."""
    return await invoke("start_import", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/imports/{run_id}/cancel", response_model=ImportRunAnswer,
    openapi_extra=op("cancel_import", errors=(404, 409)),
)
async def post_import_cancel(caller: ApiCaller, run_id: Annotated[str, Path(max_length=36)]) -> Response:
    """Stop a running refresh[$; a cancelled refresh costs 0 credits$]. A finished
    run is `409 already_finished`."""
    return await invoke("cancel_import", caller, run_id=run_id)


@router.patch(
    "/imports/settings", response_model=ImportSettingsAnswer,
    openapi_extra=op("update_import_settings", errors=ACCOUNT_ERRORS),
    deprecated=True,
)
async def patch_import_settings(caller: ApiCaller, body: ImportSettingsBody) -> Response:
    """Retired: Postory has no automatic updates, so this changes nothing and
    answers `422 parameter_retired`. `POST /imports` refreshes an account[$$]."""
    return await invoke("update_import_settings", caller, **body.model_dump(exclude_none=True))
