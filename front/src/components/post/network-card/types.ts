import type { NetworkPostType } from "@/lib/networkLimits"
import type { PostMedia } from "@/types/post"

export {
  CONNECTABLE_PLATFORMS as CARD_PLATFORMS,
  isPlatformId as isCardPlatform,
} from "@/lib/connectablePlatforms"
import type { PlatformId as CardPlatform } from "@/lib/connectablePlatforms"
export type { CardPlatform }

/** Who posts: as the network names them. */
export interface CardAuthor {
  /** The display name (a Facebook Page's, a LinkedIn member's); the handle when there is none. */
  name: string
  /** The handle, no "@". */
  handle?: string | null
  avatarUrl?: string | null
  /** The account's verified tier (`VerifiedBadge`'s type). */
  verified?: string | null
  /** LinkedIn: the line under the name when the followers count is unknown. */
  headline?: string | null
  /** LinkedIn: "2,871 followers" under the name. Not on the account list yet: a seam for the developer. */
  followers?: number | null
  /** LinkedIn: a company page, its logo square. */
  brand?: boolean
}

/** One part of a delivery: the post, a later thread part, the finisher or the first comment. */
export interface CardPart {
  content: string
  media: PostMedia[]
  kind?: "thread" | "finisher" | "comment"
  /** The wait before this part goes out. */
  delaySeconds?: number | null
}

/** The link card under a post's text: its page's picture, title and domain. */
export interface CardLink {
  url?: string
  domain: string
  title?: string | null
  image?: string | null
}

/** Counts under a post. Only the home gallery's examples carry them: a preview of the user's own post invents none. */
export interface CardStats {
  replies?: number
  /** Facebook's shares, LinkedIn's and X's reposts. */
  reposts?: number
  likes?: number
  views?: number
  /** TikTok's rail. */
  shares?: number
  saves?: number
  /** The likes under each comment (Instagram's "8 likes · Reply"). */
  commentLikes?: number
}

/** A post as one network shows it — the neutral model every card draws. */
export interface NetworkPost {
  platform: CardPlatform
  author: CardAuthor
  /** Part 1 first. Later thread parts, the finisher and the first comment follow in delivery order. */
  parts: CardPart[]
  /**
   * Part 1's link card. Given (the gallery's examples) it is drawn as is; absent, the
   * card reads part 1's first link when part 1 has no media (`/api/link-preview`).
   * `null`: no link card, on any part.
   */
  link?: CardLink | null
  stats?: CardStats | null
  /** Part 1's time label ("4h", "now"); later parts add their wait ("in 5m"). None: no time shown. */
  time?: string | null
  /** The account's post type (an Instagram story or reel, a Facebook reel): its frame, caption and comments. */
  postType?: Pick<NetworkPostType, "id" | "label" | "caption" | "comments" | "frame" | "image_aspect"> | null
  /** The post type's name, for a type that shows no caption. */
  postTypeLabel?: string | null
  /** Someone else's post in a feed (the gallery): LinkedIn's "+ Follow", TikTok's follow "+". Absent: the user's own post. */
  follow?: boolean
  /** TikTok: the sound under the caption; absent, "original sound - <handle>". */
  sound?: string | null
  /**
   * The account's network settings the card draws, by the provider's field names
   * (a Pin's `title`, `link`; a Business Profile post's button and event; a toot's
   * `spoiler_text` and `visibility`; Telegram's `disable_link_preview`). Absent: none drawn.
   */
  settings?: Record<string, unknown> | null
  /** YouTube: the cover file's address, where the reader cannot open the library it is in (a public page). */
  coverUrl?: string | null
  /** The settings' account choice by its name, once its list loads (a Pin's board). */
  choiceLabel?: string | null
}

export interface NetworkCardProps {
  post: NetworkPost
  /**
   * The host card's header already shows the account (a calendar or chat card):
   * part 1 has no name line, and a thread's rail starts under the host's avatar.
   */
  hideAuthor?: boolean
  /**
   * No like / comment / repost / share row: a card that shows the user's own post
   * (chat, posts list) is no feed; only the composer's preview keeps it.
   */
  hideEngagement?: boolean
  /** Stands in for part 1's text: the host card's own editable text. */
  firstText?: React.ReactNode
  /** The host's editable title, in place of the settings' one (YouTube, Pinterest). */
  titleField?: React.ReactNode
  /** Stands in for part 1's media: the host card's own editable gallery. */
  firstMedia?: React.ReactNode
  /** The host's own controls on a carousel's shown slide — move it, remove it — where the card is read, not edited. */
  carouselEdit?: CarouselEdit
  /** A click on the card (not on a control in it) opens the host's editor. */
  /** `"title"`: the click was on the post's title. */
  onOpen?: (field?: "title") => void
  /**
   * The feed itself (the site's and the dashboard's examples, "…"):
   * a full-screen format — a TikTok, a reel, a Short — fills the card edge to edge as its app shows it, never inset
   * in a rounded frame, and wears the app's own marks (TikTok's red liked heart).
   */
  bleed?: boolean
  className?: string
}

/**
 * A carousel's slides edited where the card shows them (the chat's post card, "…"):
 * the shown slide moved a place earlier or later, or removed from the post.
 */
export interface CarouselEdit {
  /** The post's media in their new order. */
  onReorder: (mediaIds: string[]) => void | Promise<void>
  onRemove: (mediaId: string) => void | Promise<void>
}
