import type { SessionPost } from "@/types/session"

/**
 * The DB post a Studio board card's media lives on: its saved draft once saved (or the
 * post its placement names), else its session shadow; a published card shows its
 * shadow's. Null before the card has either.
 */
export function cardMediaPostId(post: SessionPost): string | null {
  return (post.placement?.state === "published" ? null : post.savedDraftId ?? post.placement?.postId) ?? post.dbPostId ?? null
}

/**
 * The DB post a Studio board card's deliveries are read from: its saved draft (a board card is one
 * draft), else the post its placement names; an older chat's shadow that was scheduled itself, its own.
 */
export function cardDeliveryPostId(post: SessionPost): string | null {
  return post.savedDraftId ?? post.placement?.postId ?? post.dbPostId ?? null
}
