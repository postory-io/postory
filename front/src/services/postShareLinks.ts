import { apiRequest } from "./api"
import type { components } from "@/types/api.generated"

/**
 * A post's public preview link, over
 * `back/app/api/routes/post_share_links.py`: the owner reads, makes and revokes
 * it; `/p/<token>` reads `GET /api/public/share/{token}` with no login.
 */

export type PostShareLink = components["schemas"]["PostShareLinkResponse"]
export type SharedPostPreview = components["schemas"]["SharedPostPreview"]
export type SharedAccount = components["schemas"]["SharedAccount"]
export type SharedPart = components["schemas"]["SharedPart"]

/** The post's live link, or null when it has none. */
export async function getShareLink(postId: string): Promise<PostShareLink | null> {
  const res = await apiRequest<components["schemas"]["PostShareLinkStateResponse"]>(
    `/api/posts/${postId}/share-link`,
  )
  return res.link ?? null
}

/** Make the post's link; the existing one when it has one. */
export async function createShareLink(postId: string): Promise<PostShareLink> {
  return apiRequest<PostShareLink>(`/api/posts/${postId}/share-link`, { method: "POST" })
}

/** Revoke the post's link: its URL answers 404 from now on. */
export async function revokeShareLink(postId: string): Promise<void> {
  await apiRequest<void>(`/api/posts/${postId}/share-link`, { method: "DELETE" })
}
