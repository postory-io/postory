import { networkName } from "@/lib/capabilities";
import { networkCapability } from "@/lib/networkLimits";
import {
  ACCOUNT_DATA_STREAMS,
  type AccountDataStream,
  type AccountDataSummary,
} from "@/types/accountData";

/** Bluesky counts no views (`x_data/platform_metrics.NO_VIEW_PLATFORMS`). */
const NO_VIEW_PLATFORMS = new Set(["bluesky"]);

/**
 * Whether the account's network has a channel archive Postory reads (posts,
 * counts, comments): the network registry's `archive` capability, from the
 * catalog (`GET /api/networks`, `useNetworks`). False until the catalog has
 * loaded — a component that branches on it calls `useNetworks()` so it
 * re-renders then. The server enforces it; this only decides what the UI offers.
 */
export function hasAccountData(platform: string | null | undefined): boolean {
  return networkCapability(platform, "archive") === "available";
}

/** The networks whose posts Postory analyses itself, each with its own retry route (`handleRetryAnalysis`). */
const RETRYABLE_ANALYSIS = new Set(["x", "threads", "bluesky"]);

/** Whether the account's analysis can be run again; another network's data refreshes from its Data page. */
export function canRetryAnalysis(platform: string | null | undefined): boolean {
  return RETRYABLE_ANALYSIS.has(platform ?? "");
}

/**
 * Whether Postory reads the comments other people leave under the account's
 * posts: the registry's `replies` capability (TikTok's scopes read none). Copy
 * and tabs name comments only where it does.
 */
export function readsComments(platform: string | null | undefined): boolean {
  return networkCapability(platform, "replies") === "available";
}

/** Whether `platform` counts views — copy names them only where it does. */
export function countsViews(platform: string | null | undefined): boolean {
  return !NO_VIEW_PLATFORMS.has(platform ?? "");
}

/** The streams `platform` walks, in display order. */
export function accountDataStreams(
  platform: string | null | undefined,
): readonly AccountDataStream[] {
  if (!hasAccountData(platform)) return [];
  return ACCOUNT_DATA_STREAMS;
}

/**
 * The streams a loaded summary offers, in display order. A summary from a
 * server that predates `streams` offers all three.
 */
export function summaryStreams(
  summary: Pick<AccountDataSummary, "streams"> | null | undefined,
): readonly AccountDataStream[] {
  const offered = summary?.streams;
  if (!offered) return ACCOUNT_DATA_STREAMS;
  return ACCOUNT_DATA_STREAMS.filter((stream) => offered.includes(stream));
}

/** "X", "Threads", "Instagram" — the name copy uses for the account's network (the catalog's). */
export function dataPlatformName(platform: string | null | undefined): string {
  return platform ? networkName(platform) : "X";
}
