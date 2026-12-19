import type { components } from "@/types/api.generated";
import type { ThreadsPost } from "@/types/connector";
import type { AccountDataReceivedReply } from "@/types/accountDataReceived";
import type {
  AccountDataRun,
  AccountDataRunKind,
  AccountDataRunMode,
} from "@/types/accountDataRun";

export type {
  AccountDataReceivedAuthor,
  AccountDataReceivedReply,
} from "@/types/accountDataReceived";

/**
 * The run shapes live in `accountDataRun.ts` (split 2026-09-18, this file was
 * over the 500-line cap). Re-exported whole — `export *` and not `export type`
 * because `ACTIVE_RUN_STATUSES` and `isRunActive` are values — so every
 * importer keeps reading them from here.
 */
export * from "@/types/accountDataRun";

/**
 * The X account-data contract: one lifecycle for an account's archive — profile,
 * own posts, own replies — as the Data drawer and the connector card read it.
 *
 * Wire shapes, snake_case, exactly as `GET /api/accounts/{id}/data…` sends them.
 * Nothing here is transformed to camelCase: this is a new domain, so
 * it follows the generated-types convention rather than the legacy connector
 * mapping it sits beside.
 */

/**
 * A stream whose rows live in `x_imported_posts` / `x_imported_replies`: it can
 * be listed through `GET /data/content`, embedded, and fed to the voice corpus.
 *
 * This is the NARROW half of the split, and it is narrow on purpose: only these
 * two are embedded and fed to the voice corpus, so the capability is in the type.
 */
export type AccountDataContentStream = "posts" | "replies";

/**
 * Replies OTHER people left on the user's posts, in `x_received_replies`: not
 * the user's writing (never in the voice corpus). Priced like
 * a post; listed by `GET /data/content` with its own item shape.
 */
export type AccountDataReceivedStream = "received_replies";

/** Every stream a run can target, a price can name and a total can count. */
export type AccountDataStream = AccountDataContentStream | AccountDataReceivedStream;

/** What `GET /data/content` lists; `AccountDataFeedItem<S>` picks the item shape. */
export type AccountDataFeedStream = AccountDataContentStream | AccountDataReceivedStream;

/**
 * THE display order — tabs, tiles, checklists, steppers, Remove rows. The
 * following and followers lists left with account health; the
 * server canonicalises every list it takes.
 */
export const ACCOUNT_DATA_STREAMS: readonly AccountDataStream[] = [
  "posts",
  "replies",
  "received_replies",
];

export function isReceivedStream(
  stream: AccountDataStream,
): stream is AccountDataReceivedStream {
  return stream === "received_replies";
}

export interface AccountDataStreamCoverage {
  total: number;
  oldest_at: string | null;
  newest_at: string | null;
  /**
   * When an import that COVERED this stream last finished — data age, not a
   * post date: a quiet account's newest post can be from March while its
   * archive was refreshed an hour ago.
   * Only the summary fills it; `GET /data/content` leaves it null.
   */
  last_import_at?: string | null;
}

export interface AccountDataCoverage {
  posts: AccountDataStreamCoverage;
  replies: AccountDataStreamCoverage;
  received_replies: AccountDataStreamCoverage;
}

export interface AccountDataTotals {
  posts: number;
  replies: number;
  received_replies: number;
  last_updated_at: string | null;
}

/** Server-owned prices (`XDataPrices`): flat, per refresh. */
export interface AccountDataPrices {
  /** Credits one refresh costs. */
  refresh: number;
  voice_refresh: number;
  /** False for a caller on another user's account: nothing is billed. */
  charged: boolean;
}

export interface AccountDataCanRun {
  ok: boolean;
  reason: string | null;
}

/** `GET /api/accounts/{id}/data`. */
export interface AccountDataSummary {
  totals: AccountDataTotals;
  coverage: AccountDataCoverage;
  active_run: AccountDataRun | null;
  last_run: AccountDataRun | null;
  voice_refreshed_at: string | null;
  /**
   * The archive has enough VECTORISED posts to build a voice — the same gate the
   * chat agent uses (`x_data/voice.voice_post_count >= VOICE_MIN_POSTS`). Not
   * `totals.posts`: a media-only post is archived with no text and no vector, so
   * the raw total offered a voice the writer had no corpus for.
   */
  voice_ready: boolean;
  prices: AccountDataPrices;
  balance: number | null;
  can_run: AccountDataCanRun;
  /** `x`, `threads` or `bluesky`. Absent on a server that predates it (X). */
  platform?: string;
  /** The streams this account's platform walks. */
  streams?: AccountDataStream[];
  /**
   * When this account's data was last refreshed — the START of its last
   * successful refresh; null: never.
   */
  refreshed_at?: string | null;
  /** Until when a refresh is free (the hour's cache); null once it costs. */
  next_free_at?: string | null;
}

/**
 * One archived item. The feed shape the insights view already renders, plus the
 * three fields the X archive adds — `video_urls` carries the playable mp4 while
 * `media_urls[0]` stays the thumbnail.
 */
export interface AccountDataContentItem extends ThreadsPost {
  video_urls?: string[];
  is_nested?: boolean;
  is_self_thread?: boolean;
}

export interface AccountDataContentPage {
  items: AccountDataContentItem[];
  has_more: boolean;
  /**
   * THIS stream's coverage, not both — `GET /data/content` is scoped to the
   * `stream` query parameter and sends `{total, oldest_at, newest_at}` for it
   * (`services/x_data/read.py`, `list_content`). Both streams together are the
   * summary's `coverage`, which is where the Data page reads them from.
   */
  coverage: AccountDataStreamCoverage;
}

/** The item a feed stream lists: archive items, or received replies. */
export type AccountDataFeedItem<S extends AccountDataFeedStream> =
  S extends AccountDataReceivedStream ? AccountDataReceivedReply : AccountDataContentItem;

/** `GET /data/content` for any feed stream. */
export interface AccountDataFeedPage<S extends AccountDataFeedStream> {
  items: AccountDataFeedItem<S>[];
  has_more: boolean;
  coverage: AccountDataStreamCoverage;
}

/** `GET /data/runs`. The list key is `runs`, not `items` (`XDataRunList`). */
export interface AccountDataRunsPage {
  runs: AccountDataRun[];
  has_more: boolean;
}

/** `POST /api/accounts/{id}/data/refresh`. */
export type AccountDataRefreshRequest = components["schemas"]["RefreshDataRequest"];
/** The cache, the joined live run, or a new run holding 1 credit. */
export type AccountDataRefreshResponse = components["schemas"]["RefreshDataResponse"];
/** Who may start a refresh from the web. */
export type AccountDataRefreshTrigger = NonNullable<AccountDataRefreshRequest["trigger"]>;

export interface AccountDataContentQuery {
  /** `GET /data/content`'s own `stream` regex is `^(posts|replies|received_replies)$`. */
  stream: AccountDataFeedStream;
  limit?: number;
  before_posted_at?: string;
  before_id?: string;
  /** Free-text filter on the body; composes with the cursor, narrows `coverage`. */
  q?: string;
  /** `received_replies` only: answered / unanswered; omitted lists both. */
  answered?: boolean;
  /**
   * `received_replies` only: `failed` lists replies whose answer failed to
   * send — the list Home's "N replies couldn't send" row links to.
   */
  answer?: "failed";
}

export interface AccountDataRunsQuery {
  limit?: number;
  before_created_at?: string;
  before_id?: string;
}

/**
 * The card-sized digest `GET /api/accounts` fills from one aggregate query, so
 * the accounts page can poll the whole list without a query per card.
 */
export interface ConnectorDataSummary {
  posts: number;
  replies: number;
  last_updated_at: string | null;
  /**
   * When the account's data was last refreshed (the start of its last
   * successful refresh) — the card's "Data refreshed …" line; null: never.
   */
  refreshed_at?: string | null;
  /**
   * When the held data was last fetched by a successful run of any kind (an
   * import from before refreshes too): "Data from …" while nothing refreshed.
   */
  data_from?: string | null;
  /**
   * `mode` is optional, not nullable-required: it was added to this aggregate
   * after the field shipped, and a cached or replayed payload can still arrive
   * without the key. It is here because `kind` alone cannot say which fetch is
   * walking — every drawer- and MCP-started run is `kind: "import"` whatever was
   * asked for (`isUpdateFetch` in `dataRunLabels.ts` is the one reader).
   */
  active_run: {
    id: string;
    kind: AccountDataRunKind;
    mode?: AccountDataRunMode | null;
    pct: number | null;
  } | null;
  /** Status of the newest terminal run, so the card can flag a failed import. */
  last_status?: "completed" | "partial" | "failed" | "cancelled" | null;
  /**
   * That run's failure, so the card can say WHY instead of only colouring the
   * row. `last_error_message` is the user-facing sentence the server wrote;
   * `last_error_code` is the machine name (`stale`, `at_capacity`, …).
   */
  last_error_code?: string | null;
  last_error_message?: string | null;
}
