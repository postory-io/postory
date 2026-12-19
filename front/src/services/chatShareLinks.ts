import { apiRequest } from "./api"
import type { components } from "@/types/api.generated"

/**
 * A chat's public link, over `back/app/api/routes/chat_share_links.py`: its owner reads,
 * makes and revokes it; `/share/<token>` reads `GET /api/public/chat/{token}` with no login. A chat is
 * public while it has a live link.
 */

export type ChatShareLink = components["schemas"]["ChatShareLinkResponse"]
export type SharedChat = components["schemas"]["SharedChatResponse"]
export type SharedChatMessage = components["schemas"]["SharedChatMessage"]
export type SharedChatMedia = components["schemas"]["SharedChatMedia"]
export type SharedChatAction = components["schemas"]["SharedChatAction"]
export type SharedChatPost = components["schemas"]["SharedChatPost"]

const path = (sessionId: string) => `/api/sessions/${encodeURIComponent(sessionId)}/share-link`

/** The chat's live link, or null while it is private. */
export async function getChatShareLink(sessionId: string): Promise<ChatShareLink | null> {
  const res = await apiRequest<components["schemas"]["ChatShareLinkStateResponse"]>(path(sessionId))
  return res.link ?? null
}

/** Make the chat public; its existing link when it already is. */
export async function createChatShareLink(sessionId: string): Promise<ChatShareLink> {
  return apiRequest<ChatShareLink>(path(sessionId), { method: "POST" })
}

/** Make the chat private: its URL answers 404 for good. */
export async function revokeChatShareLink(sessionId: string): Promise<void> {
  await apiRequest<void>(path(sessionId), { method: "DELETE" })
}
