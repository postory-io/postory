import { safeSessionStorage } from "@/lib/safeStorage"
import type { AttachedPost } from "@/types/attachedPost"

/** Where Open in chat was pressed, for the funnel. `assistant`: the post window's assistant could not do the ask. */
export type OpenInChatSource =
  | "calendar_menu" | "calendar_peek" | "list_menu" | "post_window" | "assistant"

export interface OpenInChatRequest {
  /** Null: there is no saved post, only the ask goes (an empty new post; a chat card that is no draft yet). */
  postId: string | null
  source: OpenInChatSource
  /** Words put in the chat's box with the post, never sent. */
  ask?: string | null
  /** The chat it was pressed in (a board card's post window): no choice is offered, it goes there. */
  sessionId?: string | null
}

const REQUEST_EVENT = "postory:open-post-in-chat"
const HANDOFF_EVENT = "postory:post-handoff"
const KEY = "postory.postHandoff"
const MAX_AGE_MS = 10 * 60 * 1000

/** Opens a saved post in the agent's chat: `OpenInChatHost` (the signed-in layout) finds its chats and asks which. */
export function openPostInChat(request: OpenInChatRequest): void {
  window.dispatchEvent(new CustomEvent<OpenInChatRequest>(REQUEST_EVENT, { detail: request }))
}

export function onOpenPostInChat(listener: (request: OpenInChatRequest) => void): () => void {
  const handle = (event: Event) => listener((event as CustomEvent<OpenInChatRequest>).detail)
  window.addEventListener(REQUEST_EVENT, handle)
  return () => window.removeEventListener(REQUEST_EVENT, handle)
}

/** A post on its way to a composer: Home's (`"home"`) or a chat's, by its session id. */
export interface PostHandoff {
  post: AttachedPost | null
  ask: string | null
}

/**
 * Leaves a post for `target`'s composer: one already on screen takes it at once, else the page it opens on does.
 * This tab only (sessionStorage); ten minutes old, dropped unread.
 */
export function handOffPost(target: string, handoff: PostHandoff): void {
  safeSessionStorage.setItem(KEY, JSON.stringify({ target, ...handoff, at: Date.now() }))
  window.dispatchEvent(new Event(HANDOFF_EVENT))
}

/** The post left for `target`, once; one left for another composer stays for it. */
export function takePostHandoff(target: string, now: number = Date.now()): PostHandoff | null {
  const raw = safeSessionStorage.getItem(KEY)
  if (!raw) return null
  try {
    const left = JSON.parse(raw) as Partial<PostHandoff & { target: string; at: number }> | null
    if (left?.target !== target) return null
    safeSessionStorage.removeItem(KEY)
    if (typeof left.at !== "number" || now - left.at > MAX_AGE_MS || left.post === undefined) return null
    const post = typeof left.post?.id === "string" ? left.post : null
    const ask = typeof left.ask === "string" && left.ask ? left.ask : null
    return post || ask ? { post, ask } : null
  } catch {
    safeSessionStorage.removeItem(KEY)
    return null
  }
}

/** A post was left for some composer: the ones on screen look whether it is theirs. */
export function onPostHandoff(listener: () => void): () => void {
  window.addEventListener(HANDOFF_EVENT, listener)
  return () => window.removeEventListener(HANDOFF_EVENT, listener)
}
