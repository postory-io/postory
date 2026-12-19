import { apiRequest } from "./api"
import { transformPost, type BackendPost } from "./posts"
import type { components } from "@/types/api.generated"
import type { Post } from "@/types/post"

/**
 * The user's Sets over `back/app/api/routes/post_sets.py`: a saved draft's accounts and
 * setup under a name, and a new draft started from one.
 */

export type PostSet = components["schemas"]["PostSetResponse"]
export type PostSetAccount = components["schemas"]["PostSetAccountOut"]
export type DroppedAccount = components["schemas"]["DroppedAccount"]

/** The most characters a Set's name takes (`MAX_SET_NAME_CHARS`). */
export const SET_NAME_MAX = 40

/** The user's Sets by name. */
export async function listPostSets(): Promise<PostSet[]> {
  const res = await apiRequest<components["schemas"]["PostSetListResponse"]>("/api/sets")
  return res.sets
}

/**
 * Save a saved draft as a Set. 409 `set_name_taken` (send `replace` to overwrite it) or `set_limit_reached`;
 * 422 `set_too_many_accounts`, `set_no_accounts`, `set_name_invalid`.
 */
export async function savePostSet(postId: string, name: string, replace = false): Promise<PostSet> {
  return apiRequest<PostSet>("/api/sets", { method: "POST", body: { post_id: postId, name, replace } })
}

/** Rename a Set; 409 `set_name_taken`. */
export async function renamePostSet(id: string, name: string): Promise<PostSet> {
  return apiRequest<PostSet>(`/api/sets/${id}`, { method: "PATCH", body: { name } })
}

/** Delete a Set; the posts made from it stay. */
export async function deletePostSet(id: string): Promise<void> {
  await apiRequest<void>(`/api/sets/${id}`, { method: "DELETE" })
}

export interface DraftFromSet {
  post: Post
  /** The Set's accounts that are no longer connected: the draft is without them. */
  droppedAccounts: DroppedAccount[]
  /** What of the Set was not applied: `auto_plug` (no Auto-plug on the plan), `labels` (no plan). */
  skipped: string[]
}

/** A new draft from the Set; 422 `set_accounts_gone` when none of its accounts is connected any more. */
export async function draftFromPostSet(id: string): Promise<DraftFromSet> {
  const res = await apiRequest<{ post: BackendPost; dropped_accounts?: DroppedAccount[]; skipped?: string[] }>(
    `/api/sets/${id}/draft`,
    { method: "POST" },
  )
  return { post: transformPost(res.post), droppedAccounts: res.dropped_accounts ?? [], skipped: res.skipped ?? [] }
}
