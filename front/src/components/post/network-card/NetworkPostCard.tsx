"use client"

import type { ComponentType, ReactNode } from "react"
import { cn } from "@/lib/utils"
import { BlueskyCard } from "./BlueskyCard"
import { DiscordCard } from "./DiscordCard"
import { FacebookCard } from "./FacebookCard"
import { GoogleBusinessCard } from "./GoogleBusinessCard"
import { InstagramCard } from "./InstagramCard"
import { LinkedInCard } from "./LinkedInCard"
import { MastodonCard } from "./MastodonCard"
import { PinterestCard } from "./PinterestCard"
import { SnapchatCard } from "./SnapchatCard"
import { TelegramCard } from "./TelegramCard"
import { ThreadsCard } from "./ThreadsCard"
import { TikTokCard } from "./TikTokCard"
import { XCard } from "./XCard"
import { YouTubeCard } from "./YouTubeCard"
import type { CardPlatform, NetworkCardProps } from "./types"

/**
 * One post card per network: the only drawing of a post "as its network shows
 * it", reused by the composer's preview, the chat's and the calendar's
 * one-account cards and the home gallery. A new network ships with its card
 * here (`networkCards.coverage.test.ts`).
 */
export const NETWORK_CARDS: Record<CardPlatform, ComponentType<NetworkCardProps>> = {
  x: XCard,
  threads: ThreadsCard,
  bluesky: BlueskyCard,
  linkedin: LinkedInCard,
  instagram: InstagramCard,
  facebook: FacebookCard,
  tiktok: TikTokCard,
  pinterest: PinterestCard,
  snapchat: SnapchatCard,
  google_business: GoogleBusinessCard,
  mastodon: MastodonCard,
  telegram: TelegramCard,
  discord: DiscordCard,
  youtube: YouTubeCard,
}

/** The post drawn by its network's card. */
export function NetworkPostCard(props: NetworkCardProps) {
  const Card = NETWORK_CARDS[props.post.platform]
  return <Card {...props} />
}

/**
 * The one surface every network's card sits on where no host card holds it
 * (the composer's preview): the app's card colour, never a network's own.
 */
export function NetworkCardSurface({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div data-testid="network-card-surface" className={cn("overflow-hidden rounded-2xl border border-line2/80 bg-card", className)}>
      {children}
    </div>
  )
}
