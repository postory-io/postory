import { apiRequest } from "./api"

/**
 * Who a post on one account may @-mention, over
 * `back/app/api/routes/mentions.py`: X from the account's archive plus the
 * exact handle, Bluesky through its typeahead; Threads answers
 * `state: "not_available_yet"` and no results.
 */

// `back/app/schemas/mentions.py` (MentionSearchResponse / MentionCandidateResponse).
// Written out until the Phase 1 contract regeneration lands those schemas in
// `types/api.generated.ts`; then these two become aliases of the generated ones.
export interface MentionCandidate {
  /** Insert as `@handle`; a Bluesky handle is the full `name.bsky.social`. */
  handle: string
  display_name?: string | null
  avatar_url?: string | null
  /** null: not known. */
  verified?: boolean | null
  source: "archive" | "lookup" | "search"
}

export interface MentionSearch {
  connection_id: string
  platform: string
  state: "available" | "needs_reconnect" | "not_available_yet" | "unsupported"
  query: string
  results: MentionCandidate[]
}

/** Candidates for `query` (the text after `@`) on the account `connectionId`.
 *  `exact` also checks `query` as one whole X handle — a paid lookup, so the
 *  composer asks for it only once the user paused on a handle. */
export async function searchMentions(
  connectionId: string,
  query: string,
  signal?: AbortSignal,
  exact = false,
): Promise<MentionSearch> {
  const params = new URLSearchParams({ q: query })
  if (exact) params.set("exact", "1")
  return apiRequest<MentionSearch>(`/api/accounts/${connectionId}/mentions?${params}`, { signal })
}
