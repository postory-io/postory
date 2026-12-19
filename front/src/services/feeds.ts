/**
 * Configs → Feeds (`/api/feeds`, `back/app/api/routes/feeds.py`).
 *
 * RSS / Atom feeds whose new items become Studio drafts. A refusal carries a
 * `code` (`ApiError.code`): `not_found`, `conflict`, `limit`,
 * `invalid_argument`, `not_a_feed`, and the fetch codes (`invalid_url`,
 * `private_address`, `unsafe_url`, `timeout`, `connect`, `too_large`,
 * `http_status`). Snake_case kept, as served.
 */
import { apiRequest } from "./api";

export type FeedMode = "draft" | "queue" | "auto_publish";
export type FeedStatus = "active" | "off" | "paused_credits" | "paused_failing" | "paused_plan";
export type FeedEntryStatus = "new" | "drafting" | "drafted" | "skipped" | "failed";
/**
 * Why waiting items are not being written now (`drafts.WAIT_REASONS`): the
 * feed is off, paused after failed reads, out of credits, at its hourly cap
 * (`wait_until` says when the next starts), or in line behind another item.
 */
export type FeedWaitReason = "off" | "failing" | "plan" | "credits" | "capped" | "in_line";

export interface Feed {
  id: string;
  url: string;
  title: string | null;
  site_url: string | null;
  connection_ids: string[];
  mode: FeedMode;
  is_active: boolean;
  status: FeedStatus;
  paused_reason: "credits" | "failing" | "plan" | null;
  /** The last poll's fetch or parse code, when it failed. */
  last_error: string | null;
  failure_count: number;
  last_polled_at: string | null;
  next_poll_at: string | null;
  created_at: string | null;
  drafted_count: number;
  waiting_count: number;
  /** Null when nothing waits or the next item starts now. */
  wait_reason: FeedWaitReason | null;
  wait_until: string | null;
}

export interface FeedsResponse {
  feeds: Feed[];
  max_feeds: number;
  max_accounts: number;
}

export interface FeedPreview {
  url: string;
  title: string | null;
  site_url: string | null;
  entry_count: number;
  entries: { title: string | null; url: string | null; published_at: string | null }[];
}

export interface FeedPoll {
  status: "ok" | "not_modified" | "failed";
  new_entries: number;
  seeded: number;
  error: string | null;
}

export interface FeedPollResponse {
  feed: Feed;
  poll: FeedPoll;
}

export interface FeedEntry {
  id: string;
  title: string | null;
  url: string | null;
  published_at: string | null;
  status: FeedEntryStatus;
  /** `seeded` | `stale` | `no_post` | `timeout` | `no_account` | `account_suspended` | `start_failed` | `save_refused` | `not_scheduled` | `slots_off`. */
  error: string | null;
  post_id: string | null;
  session_id: string | null;
  created_at: string | null;
  /** A waiting (`new`) item's reason, as the feed's. */
  wait_reason: FeedWaitReason | null;
  wait_until: string | null;
}

// Suffixes are written at the call (`${path(id)}/check`), so the OpenAPI lock
// (`openapi.integration.test.ts`) reads each route whole.
const path = (id: string) => `/api/feeds/${encodeURIComponent(id)}`;

export async function listFeeds(): Promise<FeedsResponse> {
  return apiRequest<FeedsResponse>("/api/feeds", { method: "GET" });
}

export async function getFeed(id: string): Promise<Feed> {
  return apiRequest<Feed>(path(id), { method: "GET" });
}

export async function previewFeed(url: string): Promise<FeedPreview> {
  return apiRequest<FeedPreview>("/api/feeds/preview", { method: "POST", body: { url }, retryIdempotent: false });
}

export async function createFeed(input: {
  url: string;
  connection_ids: string[];
  mode: FeedMode;
}): Promise<FeedPollResponse> {
  return apiRequest<FeedPollResponse>("/api/feeds", { method: "POST", body: input, retryIdempotent: false });
}

export async function updateFeed(
  id: string,
  changes: Partial<{ connection_ids: string[]; mode: FeedMode; title: string; is_active: boolean }>
): Promise<Feed> {
  return apiRequest<Feed>(path(id), { method: "PATCH", body: changes });
}

export async function deleteFeed(id: string): Promise<void> {
  await apiRequest(path(id), { method: "DELETE" });
}

export async function checkFeed(id: string): Promise<FeedPollResponse> {
  return apiRequest<FeedPollResponse>(`${path(id)}/check`, { method: "POST", retryIdempotent: false });
}

export async function listFeedEntries(id: string): Promise<{ feed_id: string; entries: FeedEntry[] }> {
  return apiRequest(`${path(id)}/entries`, { method: "GET" });
}
