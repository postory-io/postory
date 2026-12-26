"use client"

import { createElement, useEffect, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react"
import { Globe, type LucideIcon } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { AccountAvatar } from "@/components/ui/account-avatar"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits"
import { useExampleLoading } from "@/components/post/media/autoplayVideos"
import { PostMediaLayout } from "@/components/post/media/PostMediaLayout"
import { MEDIA_PRESETS, layoutMedia, placeholderRatio, type MediaPresetId } from "@/components/post/media/mediaLayout"
import { AudioAttachmentRows } from "@/components/post/media/AudioAttachmentRows"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { useFormatDelay } from "@/components/post/useFormatDelay"
import { delayParts } from "@/lib/partDelay"
import { extractUrls } from "@/components/chat/LinkPreviewCard"
import { fetchLinkPreview } from "@/services/link-preview"
import { captionFold, feedFold } from "@/lib/networkFold"
import { xEntitySpans } from "@/lib/unicodeFonts"
import { displayUrl, timelineCut } from "@/lib/xText"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"
import type { CardAuthor, CardLink, CardPart, CardPlatform, NetworkPost } from "./types"
import { useCardMediaCap } from "./mediaCap"

/** The pieces every network's card is drawn from. One surface for all: a card paints no background of its own. */

export const compact = (intl: IntlShape, n: number | undefined) =>
  n === undefined ? undefined : intl.formatNumber(n, { notation: "compact", maximumFractionDigits: 1 })

/** The author's picture, or their initials. `square`: a LinkedIn company page; `ring`: Instagram's story ring. */
export function CardAvatar({
  author,
  size,
  ring = false,
  square = false,
  className,
}: {
  author: CardAuthor
  size: number
  ring?: boolean
  square?: boolean
  className?: string
}) {
  const loading = useExampleLoading()
  const face = (
    <AccountAvatar
      avatarUrl={author.avatarUrl}
      username={author.handle || author.name}
      displayName={author.name}
      size={size}
      loading={loading}
      className={cn("shrink-0", square && "rounded-[4px]", className)}
    />
  )
  if (!ring) return face
  return (
    <span aria-hidden className="shrink-0 rounded-full bg-[conic-gradient(from_200deg,#feda75,#fa7e1e,#d62976,#962fbf,#4f5bd5,#feda75)] p-[2px]">
      <span className="block rounded-full bg-card p-[2px]">{face}</span>
    </span>
  )
}

/** One action of a network's row: its icon, and its count where there is one. */
export function Stat({ icon, value, className, size = 18 }: { icon: LucideIcon; value?: string; className?: string; size?: number }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5", className)}>
      {createElement(icon, { "aria-hidden": true, strokeWidth: 1.75, style: { width: size, height: size } })}
      {value && <span className="tabular-nums">{value}</span>}
    </span>
  )
}

/** The account's check; `tone`, a network that draws its own colour of it (TikTok's cyan, Instagram's blue). */
export function Verified({ type, tone }: { type?: string | null; tone?: "tiktok" | "instagram" }) {
  return <VerifiedBadge type={type} tone={tone} className="size-[15px]" />
}

/** The colour each network gives a link, @mention and #hashtag: its one accent in the text. */
const ENTITY_TONE: Record<CardPlatform, string> = {
  x: "text-[#1d9bf0]",
  bluesky: "text-[#1083fe]",
  threads: "text-[#0095f6]",
  linkedin: "font-semibold text-[#0a66c2] dark:text-[#71b7fb]",
  facebook: "font-semibold text-[#0866ff] dark:text-[#4599ff]",
  instagram: "text-[#00376b] dark:text-[#e0f1ff]",
  tiktok: "font-semibold",
  pinterest: "",
  snapchat: "font-semibold",
  google_business: "text-[#1a73e8] dark:text-[#8ab4f8]",
  mastodon: "text-[#6364ff] dark:text-[#8c8dff]",
  telegram: "text-[#3390ec] dark:text-[#6ab2f2]",
  discord: "text-[#006ce7] dark:text-[#00a8fc]",
  youtube: "text-[#065fd4] dark:text-[#3ea6ff]",
}

/** `text` with the network's entities in its accent; X prints a link short. */
function Entities({ platform, text }: { platform: CardPlatform; text: string }) {
  const out: ReactNode[] = []
  let pos = 0
  for (const { start, end, kind } of xEntitySpans(text)) {
    if (start > pos) out.push(text.slice(pos, start))
    const raw = text.slice(start, end)
    out.push(
      <span key={start} className={ENTITY_TONE[platform]} data-entity={kind}>
        {kind === "link" && platform === "x" ? displayUrl(raw) : raw}
      </span>,
    )
    pos = end
  }
  if (pos < text.length) out.push(text.slice(pos))
  return <>{out}</>
}

/** Where the network folds `text` in its feed, or null when it shows it whole. */
function foldFor(platform: CardPlatform, text: string): string | null {
  switch (platform) {
    case "x":
      return timelineCut(text)
    case "linkedin":
    case "facebook":
      return feedFold(platform, text)
    case "instagram":
    case "youtube":
      // YouTube's description box opens on about two lines, then "...more".
      return captionFold(text)
    default:
      // Threads (500), Bluesky (300), Mastodon and Telegram show a post whole; TikTok clamps its caption.
      return null
  }
}

const stop = (e: MouseEvent) => e.stopPropagation()

/**
 * A part's text as its network prints it: its entities in the network's accent,
 * folded where its feed folds it behind its own "more" (X "Show more" on its own
 * line, LinkedIn "…more", Facebook "See more", Instagram "… more"). `lead`: words
 * before the text on its line (Instagram's handle).
 */
export function CardText({
  platform,
  text,
  className,
  lead,
}: {
  platform: CardPlatform
  text: string
  className?: string
  lead?: ReactNode
}) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const trimmed = text.replace(/\s+$/u, "")
  if (!trimmed && !lead) return null
  const fold = open ? null : foldFor(platform, trimmed)
  // The ellipsis after a cut stands for the stop it lands on: never "later.…".
  const shown = fold !== null && platform !== "x" ? fold.replace(/[\s.,;:…]+$/u, "") : fold ?? trimmed
  const more = (label: string, tone: string) => (
    <button
      type="button"
      data-testid="network-card-more"
      onClick={(e) => {
        e.stopPropagation()
        setOpen(true)
      }}
      className={cn("tap-target cursor-pointer border-none bg-transparent p-0 hover:underline", tone)}
    >
      {label}
    </button>
  )
  return (
    <div className={cn("whitespace-pre-wrap break-words text-[15px] leading-[1.4] text-ink", className)} data-testid="network-card-text">
      {lead}
      <Entities platform={platform} text={shown} />
      {fold !== null && platform === "x" && (
        <span className="block">
          {more(intl.formatMessage({ id: "network_card.x.show_more", defaultMessage: "Show more" }), "text-[#1d9bf0]")}
        </span>
      )}
      {fold !== null && platform === "linkedin" && (
        <>
          {"…"}
          {more(intl.formatMessage({ id: "network_card.more", defaultMessage: "more" }), "text-faint")}
        </>
      )}
      {fold !== null && platform === "facebook" && (
        <>
          {"… "}
          {more(intl.formatMessage({ id: "network_card.fb.see_more", defaultMessage: "See more" }), "font-semibold text-ink")}
        </>
      )}
      {fold !== null && platform === "youtube" && (
        <>
          {"..."}
          {more(intl.formatMessage({ id: "network_card.more", defaultMessage: "more" }), "font-medium text-ink")}
        </>
      )}
      {fold !== null && platform === "instagram" && (
        <>
          {"… "}
          {more(intl.formatMessage({ id: "network_card.more", defaultMessage: "more" }), "text-faint")}
        </>
      )}
    </div>
  )
}

/** "First comment" or "Finisher": one quiet tag beside a part's time; a thread part has none. */
export function PartTag({ kind }: { kind: CardPart["kind"] }) {
  const intl = useIntl()
  if (kind !== "comment" && kind !== "finisher") return null
  return (
    <span data-testid="network-card-tag" className="shrink-0 whitespace-nowrap text-[12px] text-faint">
      {kind === "finisher"
        ? intl.formatMessage({ id: "composer.preview.finisher", defaultMessage: "Finisher" })
        : intl.formatMessage({ id: "composer.preview.first_comment", defaultMessage: "First comment" })}
    </span>
  )
}

/**
 * Each part's time label: part 1's own (`post.time`), later parts with the wait
 * since part 1 added ("in 5m"). No `post.time`: no labels.
 */
export function usePartTimes(post: NetworkPost): (string | null)[] {
  const intl = useIntl()
  const formatDelay = useFormatDelay()
  // "5m", "1h", "1h 7m": the network's own short time.
  const shortWait = (seconds: number) => {
    const { hours, minutes } = delayParts(seconds)
    return hours > 0 && minutes > 0 ? `${formatDelay(hours * 3600, true)} ${formatDelay(minutes * 60, true)}` : formatDelay(seconds, true)
  }
  // The wait since part 1: each later part's own delay added up.
  const waits = post.parts.map((_, index) => post.parts.slice(1, index + 1).reduce((sum, part) => sum + (part.delaySeconds ?? 0), 0))
  return post.parts.map((_, index) => {
    if (!post.time) return null
    const wait = waits[index]
    return wait > 0
      ? intl.formatMessage({ id: "network_card.time_in", defaultMessage: "in {delay}" }, { delay: shortWait(wait) })
      : post.time
  })
}

/** "9h · 🌐": the time under a Facebook or LinkedIn name. */
export function TimeGlobe({ time, separator = "·" }: { time: string | null; separator?: string }) {
  return (
    <span className="flex items-center gap-1">
      {time && (
        <>
          {time}
          <span aria-hidden>{separator}</span>
        </>
      )}
      <Globe aria-hidden className="size-3.5" strokeWidth={1.75} />
    </span>
  )
}

/**
 * Part 1's link card: the one given, else read from its first link when it has
 * no media (`/api/link-preview`, cached per URL). The networks draw the first
 * link's card only when the post carries no media. `link: null` draws and reads
 * none on any part: the read needs a login, which a public page's guest has not.
 */
export function useLinkCard(post: NetworkPost, part = 0): CardLink | null {
  const given = part === 0 || post.link === null ? post.link : undefined
  const content = post.parts[part]?.content ?? ""
  const hasMedia = (post.parts[part]?.media.length ?? 0) > 0
  const url = given === undefined && !hasMedia ? extractUrls(content)[0] ?? null : null
  const [read, setRead] = useState<{ url: string; card: CardLink | null } | null>(null)
  useEffect(() => {
    if (!url) return
    let live = true
    // A link being typed changes on every key (https://e, https://ex, …): read
    // it once typing pauses, not one server fetch per keystroke.
    const timer = setTimeout(() => void fetchLinkPreview(url).then((data) => {
      if (!live) return
      const domain = (() => {
        try {
          return new URL(data?.url ?? url).hostname.replace(/^www\./, "")
        } catch {
          return ""
        }
      })()
      setRead({ url, card: data && (data.title || data.image) ? { url, domain, title: data.title, image: data.image } : null })
    }), 500)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [url])
  if (given !== undefined) return given
  return url && read?.url === url ? read.card : null
}

/**
 * A link card's picture while it loads: a page's og:image is often gone or
 * refused, and the card then takes its no-picture form instead of an empty box.
 */
export function useLinkPicture(link: CardLink): [string | null, () => void] {
  const [broken, setBroken] = useState<string | null>(null)
  const src = link.image && link.image !== broken ? link.image : null
  return [src, () => setBroken(link.image ?? null)]
}

/** The link card's picture, at 1.91:1, cropped. */
export function LinkImage({ src, onError, className }: { src: string; onError: () => void; className?: string }) {
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a page's og:image from anywhere
    <img
      src={src}
      alt=""
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      onError={onError}
      className={cn("block aspect-[1.91/1] w-full object-cover", className)}
    />
  )
}

/**
 * A part's media laid out as its network lays them out (`MEDIA_PRESETS`): one
 * item at its own shape, a mosaic, a hero and tiles, a strip. `bleed`: edge to
 * edge with no corners (Facebook, LinkedIn).
 */
export function CardMedia({
  preset,
  media,
  bleed = false,
  bordered = false,
  className,
}: {
  preset: MediaPresetId
  media: PostMedia[]
  bleed?: boolean
  bordered?: boolean
  className?: string
}) {
  const sizeOf = useMediaSizes(media)
  // A list's card caps the media's height (`CardMediaCap`); else the network's own size.
  const capped = useCardMediaCap() !== null
  const kept = media.filter((item) => item.status !== "removed" || item.removedReason === "retention")
  // An audio file shows as the networks play one: a row with its name, length and play, above any picture.
  const audios = kept.filter((item) => item.mediaType === "audio" && item.status !== "removed")
  const shown = kept.filter((item) => item.mediaType !== "audio")
  const audioRows = audios.length > 0 && <AudioAttachmentRows items={audios} className={cn(bleed && "px-3", shown.length > 0 && "mb-2")} />
  if (shown.length === 0) return audioRows ? <div className={className} data-testid="network-card-media">{audioRows}</div> : null
  const spec = MEDIA_PRESETS[preset]
  const ratios = shown.map((item) => {
    const size = sizeOf(item)
    return size ? size.width / size.height : placeholderRatio(item.mediaType)
  })
  const layout = layoutMedia(spec, ratios, { density: capped ? "card" : "full" })
  if (!layout) return null
  const strip = layout.mode === "strip"
  return (
    <div className={cn(strip && "relative z-[1]", className)} data-testid="network-card-media">
      {audioRows}
      <PostMediaLayout
        layout={layout}
        count={shown.length}
        radius={bleed ? 0 : spec.radius}
        gap={spec.gap}
        keyOf={(index) => shown[index].id}
        testId="gallery-slides"
        className={cn(bordered && !strip && "border border-line2/70", bleed && "w-full")}
        renderTile={(index, { mode }) => {
          const item = shown[index]
          const alone = mode === "single" && item.mediaType === "video"
          return <PreviewMediaItem item={item} className="size-full" fit={alone ? "contain" : "cover"} player={alone} />
        }}
      />
    </div>
  )
}

/**
 * The card's root: one surface for every network (the host's, `bg-card`), the
 * network named for tests and assistive tech. A click on it (not on a control)
 * opens the host's editor.
 */
export function CardRoot({
  platform,
  postType,
  onOpen,
  className,
  children,
}: {
  platform: CardPlatform
  postType?: string | null
  onOpen?: (field?: "title") => void
  className?: string
  children: ReactNode
}) {
  const open = onOpen
    ? (e: MouseEvent<HTMLElement>) => {
        if ((e.target as HTMLElement).closest("button, a, video, [role=group], input, textarea")) return
        onOpen((e.target as HTMLElement).closest("[data-card-title]") ? "title" : undefined)
      }
    : undefined
  const key = onOpen
    ? (e: KeyboardEvent<HTMLElement>) => {
        if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return
        e.preventDefault()
        onOpen()
      }
    : undefined
  return (
    <article
      data-testid="network-post-card"
      data-network={platform}
      data-post-type={postType ?? undefined}
      onClick={open}
      onKeyDown={key}
      role={onOpen ? "button" : undefined}
      tabIndex={onOpen ? 0 : undefined}
      className={cn(
        "@container/card min-w-0 text-ink",
        onOpen && "cursor-text rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring",
        className,
      )}
    >
      {children}
    </article>
  )
}

export { stop as stopClick }
