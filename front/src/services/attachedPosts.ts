import { apiRequest } from "@/services/api"
import type { AttachedPost, PostChat } from "@/types/attachedPost"

/** The user's own post a Postory link names; 404 `post_link_not_found` for any other address. */
export function resolvePostLink(url: string): Promise<AttachedPost> {
  return apiRequest<AttachedPost>(`/api/posts/resolve-link?url=${encodeURIComponent(url)}`)
}

/** A post by its id, as the chat composer's tile shows it. */
export function getAttachedPost(postId: string): Promise<AttachedPost> {
  return apiRequest<AttachedPost>(`/api/posts/${postId}/attached`)
}

/** The chats whose board holds the post, the last used first. */
export async function listPostChats(postId: string): Promise<PostChat[]> {
  const { chats } = await apiRequest<{ chats: PostChat[] }>(`/api/posts/${postId}/chats`)
  return chats
}
