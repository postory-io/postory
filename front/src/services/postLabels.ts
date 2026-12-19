import { apiRequest } from "./api"
import type { PostLabel, PostLabelList } from "@/types/postLabel"

/**
 * The user's post labels over `back/app/api/routes/post_labels.py`:
 * the list with its palette, making, editing and deleting one, and
 * putting one on or off a post. Hand-typed until the contract is regenerated.
 */

interface BackendLabelList {
  labels: PostLabel[]
  colors: string[]
  default_color: string
}

interface BackendPostLabels {
  post_id: string
  labels: PostLabel[]
}

/** The user's labels by name, and the palette tokens a label may take. */
export async function listPostLabels(): Promise<PostLabelList> {
  const res = await apiRequest<BackendLabelList>("/api/post-labels")
  return { labels: res.labels, colors: res.colors, defaultColor: res.default_color }
}

/** Make a label; 409 `label_name_taken` / `label_limit_reached`. */
export async function createPostLabel(name: string, color?: string): Promise<PostLabel> {
  return apiRequest<PostLabel>("/api/post-labels", {
    method: "POST",
    body: color ? { name, color } : { name },
  })
}

/** Rename and/or recolour a label; 409 `label_name_taken`, 422 `label_name_invalid`. */
export async function updatePostLabel(id: string, patch: { name?: string; color?: string }): Promise<PostLabel> {
  return apiRequest<PostLabel>(`/api/post-labels/${id}`, { method: "PATCH", body: patch })
}

/** Delete a label: it leaves every post that has it; the posts stay. */
export async function deletePostLabel(id: string): Promise<void> {
  await apiRequest<void>(`/api/post-labels/${id}`, { method: "DELETE" })
}

/** Put a label on a post; answers the post's labels after it. */
export async function attachPostLabel(postId: string, labelId: string): Promise<PostLabel[]> {
  const res = await apiRequest<BackendPostLabels>(`/api/posts/${postId}/labels/${labelId}`, { method: "PUT" })
  return res.labels
}

/** Take a label off a post; answers the post's labels after it. */
export async function detachPostLabel(postId: string, labelId: string): Promise<PostLabel[]> {
  const res = await apiRequest<BackendPostLabels>(`/api/posts/${postId}/labels/${labelId}`, { method: "DELETE" })
  return res.labels
}
