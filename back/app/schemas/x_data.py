"""Request/response schemas for the channel-data endpoints (X, Threads, Bluesky).

The run shape is pinned here rather than derived from the model: the drawer
polls it once a second, so what it carries is a contract, and ``result_json``
in particular is returned by the single-run route ONLY (a history page of 50
runs would otherwise ship every stop reason of every stream).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from app.edition_doc import sold_docs

#: The three streams a run can walk. The first two are CONTENT — they land in
#: ``x_imported_*``; ``received_replies`` is replies
#: OTHER people left on the user's posts, in ``x_received_replies``. Mirrors
#: ``x_data.classify.STREAMS`` and must stay in that order.
Stream = Literal["posts", "replies", "received_replies"]
#: ``classify.STREAMS``, restated because ``schemas`` must not import a service.
STREAM_ORDER: tuple[str, ...] = ("posts", "replies", "received_replies")
ContentStream = Literal["posts", "replies"]
#: Who may start a refresh from the web (chat and MCP call the service).
RefreshTrigger = Literal["user", "analytics"]


class RunProgress(BaseModel):
    step: Optional[str] = None
    pct: int = 0
    pages: int = 0
    posts: int = 0
    replies: int = 0
    received_replies: int = 0


class XDataRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    trigger: str
    mode: Optional[str] = None
    status: str
    requested_posts: int = 0
    requested_replies: int = 0
    requested_received_replies: int = 0
    progress: RunProgress
    new_posts: int = 0
    new_replies: int = 0
    #: Replies other people left that this run SAVED — what that stream bills on.
    new_received_replies: int = 0
    #: Archived rows this run DELETED because X no longer shows them inside the
    #: stretch the walk read (``x_data/prune.py``). Never billed.
    removed_posts: int = 0
    removed_replies: int = 0
    #: Held posts whose numbers this run re-read (``result_json["posts"]["refreshed"]``).
    refreshed_posts: int = 0
    #: The follower count this refresh recorded; None when it read none.
    followers: Optional[int] = None
    credit_budget: float = 0
    credits_charged: float = 0
    error_code: Optional[str] = None
    #: The failure in the user's own words. On the LIST as well as the detail
    #: route: the history list is where a user goes to find out why
    #: a run went red, and it never asks for ``detail``, so the row could show a
    #: failed status and no reason. Every writer stores a user-safe sentence —
    #: see ``read.serialize_run``.
    error_message: Optional[str] = None
    source_id: Optional[str] = None
    #: Which product caused the run — ``audit`` (an account audit), ``recovery``
    #: (a retired account scan, on old rows) or ``scan``
    #: (a scan with no product named). Read off
    #: ``result_json["source_kind"]`` by ``read.source_kind_of``; None on every
    #: run the user (or the scheduler) started directly. On the LIST too, not
    #: only the detail route: it is what lets the history row say "Profile
    #: Audit" instead of "Scan".
    source_kind: Optional[str] = None
    #: The streams the run was CREATED for, in drawer order. On the LIST as well
    #: as the detail route, and that is the point: ``result_json`` never leaves
    #: the single-run route, so without this field the history row had to infer
    #: the selection from ``requested_posts``/``requested_replies`` — both 0 on
    #: every ``update`` run, whatever the user ticked. None on a run created
    #: before this field existed; the client falls back to the counters there.
    streams: Optional[list[Stream]] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    # Detail only — never on the history list. (``error_message`` used to live
    # here and moved up to the base payload; a page of 50 runs can carry one
    # sentence each, it cannot carry every stop reason of every stream.)
    result_json: Optional[dict] = None
    cancel_requested: Optional[bool] = None


@sold_docs
class StreamCoverage(BaseModel):
    """What the archive holds for one stream.

    No ``exhausted`` field: no provider cursor is stored. Nothing resumes
    from anywhere, so "this timeline ran out" is not a state the UI carries — a
    run that finds nothing new saves nothing[$ and costs the 1-credit minimum$].
    """

    total: int = 0
    oldest_at: Optional[datetime] = None
    newest_at: Optional[datetime] = None


class XDataTotals(BaseModel):
    posts: int = 0
    replies: int = 0
    received_replies: int = 0
    last_updated_at: Optional[datetime] = None


class XDataCoverage(BaseModel):
    posts: StreamCoverage
    replies: StreamCoverage
    #: Replies other people left on the user's posts; ``newest_at`` is the
    #: newest such reply's post date. REQUIRED like its siblings — an optional
    #: field would be optional in the generated TS too, and every reader would
    #: need a `?? 0`.
    received_replies: StreamCoverage


class XDataPrices(BaseModel):
    """What the Data page quotes: flat, per run (``x_data.pricing``)."""

    #: Credits one refresh of this account costs (free within the hour's cache).
    refresh: float = 1.0
    #: Credits one voice-profile rebuild costs.
    voice_refresh: float
    #: False for a caller on another user's account (``foreign_access``) — nothing is billed.
    charged: bool = True


class CanRun(BaseModel):
    ok: bool = True
    reason: Optional[str] = None


class XDataSummary(BaseModel):
    totals: XDataTotals
    coverage: XDataCoverage
    active_run: Optional[XDataRun] = None
    last_run: Optional[XDataRun] = None
    voice_refreshed_at: Optional[datetime] = None
    voice_ready: bool = False
    prices: XDataPrices
    balance: Optional[float] = None
    can_run: CanRun
    #: The account's platform: x, threads or bluesky.
    platform: str = "x"
    #: The streams this platform walks, in walk order.
    streams: list[Stream] = Field(default_factory=lambda: list(STREAM_ORDER))
    #: When this account's data was last refreshed — the START of its last
    #: successful refresh (``x_data.refresh.refreshed_at``), with its timezone.
    #: None: never refreshed.
    refreshed_at: Optional[datetime] = None
    #: Until when the chat and AI apps read this data free; None once they refresh it.
    next_free_at: Optional[datetime] = None


class XDataContentPage(BaseModel):
    items: list[dict]
    has_more: bool = False
    coverage: StreamCoverage


class XDataRunList(BaseModel):
    runs: list[XDataRun]
    has_more: bool = False


class RefreshDataRequest(BaseModel):
    """``POST /api/accounts/{id}/data/refresh``."""

    #: Where "Refresh now" was pressed: the channel's data page (``user``) or
    #: Analytics (``analytics``).
    trigger: RefreshTrigger = "user"
    #: Client-minted UUID: a replay returns the same run, never a second charge.
    idempotency_key: Optional[uuid.UUID] = None


class RefreshDataResponse(BaseModel):
    """One refresh request's answer: the cache, the live run, or a new run."""

    run_id: str
    #: The run's status: ``completed``/``partial`` for the cache, else live.
    status: str
    #: True: the last refresh is under an hour old and was handed back free.
    cached: bool
    #: True: a refresh was already running and this request joined it, free.
    joined: bool = False
    #: When the data on screen was refreshed (the cache's run start, or the
    #: previous refresh's while a new one runs); None: never.
    refreshed_at: Optional[datetime] = None
    #: ``refreshed_at`` + 1 h on a cache hit: until then refreshes are free.
    next_free_at: Optional[datetime] = None
    #: Credits THIS request committed: 1 for a new paid run (held, charged only
    #: if the posts and the profile land), 0 for the cache, a joined run, a
    #: run on another user's account or the connect refresh.
    credits_charged: float = 0
    run: XDataRun
