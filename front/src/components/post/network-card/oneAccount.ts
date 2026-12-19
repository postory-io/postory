import { isCardPlatform, type CardAuthor, type CardPlatform } from "./types"

/**
 * The network a host card (the calendar's Cards list, the chat's posts) draws
 * its post as: its one account's network when the post goes to exactly one
 * account; several accounts or none keep our own card.
 */
export function oneAccountNetwork(accountCount: number, platform: string | null | undefined): CardPlatform | null {
  return accountCount === 1 && isCardPlatform(platform) ? platform : null
}

interface AccountLike {
  platform_username?: string | null
  platform_display_name?: string | null
  platform_avatar_url?: string | null
  verified_type?: string | null
  followers_count?: number | null
}

/** A connected account as its network names it: display name (else the handle), handle, avatar, badge, audience. */
export function accountAuthor(account: AccountLike | null | undefined, fallback?: { name?: string | null; avatarUrl?: string | null; verified?: string | null }): CardAuthor {
  const handle = account?.platform_username?.replace(/^@/, "") || null
  return {
    name: account?.platform_display_name || handle || fallback?.name || "",
    handle: handle ?? fallback?.name ?? null,
    avatarUrl: account?.platform_avatar_url ?? fallback?.avatarUrl ?? null,
    verified: account?.verified_type ?? fallback?.verified ?? null,
    followers: account?.followers_count ?? null,
  }
}
