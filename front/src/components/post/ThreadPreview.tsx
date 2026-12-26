"use client"

import { useLayoutEffect, useRef, useState } from "react"
import { Clock } from "lucide-react"
import { useIntl } from "react-intl"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import { MediaGallery } from "@/components/post/MediaGallery"
import { usePictureTool } from "@/components/post/media/pictureTool"
import type { MediaDensity } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"
import { networkFold } from "@/lib/networkFold"
import type { PostMedia } from "@/types/post"
import { useFormatDelay } from "@/components/post/useFormatDelay"
import { atHandle } from "@/lib/platformNames"

/** One read-only thread part with its own media. */
export interface ThreadPreviewPart {
  content: string
  media: PostMedia[]
  /** Wait before this part; shown as a marker above it. */
  delaySeconds?: number | null
  /** A delivery plan's finisher or first comment, labelled in place of "n/N". */
  kind?: "thread" | "finisher" | "comment"
}

interface ThreadPreviewProps {
  /** Full ordered list of parts (part 1 first), each with its own media. */
  parts: ThreadPreviewPart[]
  platform?: string | null
  userName?: string | null
  userAvatarUrl?: string | null
  verifiedType?: string | null
  className?: string
  /**
   * Compact mode: only part 1 is shown in full; parts 2..N are clipped behind a
   * fade with a "show all" affordance. Clicking the card calls `onExpand`.
   */
  collapsed?: boolean
  /** Invoked when the user clicks the collapsed preview to expand/edit. */
  onExpand?: () => void
  /**
   * When rendered inside a card whose header already shows part 1's avatar +
   * name (PostCard / SessionPostCard), omit them from the part-1 row and pull
   * the rail left so every part lines up under that header avatar (X-style).
   */
  firstPartInCardHeader?: boolean
  /** With it: part 1 keeps its avatar and name, as the card's header is of several channels. */
  firstPartIdentity?: boolean
  /**
   * Force every part to render in full with no "show more/less" or compact peek
   * (used on the chat page where the full thread is always shown).
   */
  alwaysExpanded?: boolean
  /** card: media capped for a list; full: at the network's own size (the composer's preview, the share page). */
  density?: MediaDensity
}

/** Read-only social-media-style render of a thread. */
export function ThreadPreview({
  parts,
  platform,
  userName,
  userAvatarUrl,
  verifiedType,
  className,
  collapsed = false,
  onExpand,
  firstPartInCardHeader = false,
  firstPartIdentity = false,
  alwaysExpanded = false,
  density = "card",
}: ThreadPreviewProps) {
  const tool = usePictureTool()
  const total = parts.filter((part) => (part.kind ?? "thread") === "thread").length
  const intl = useIntl()
  const formatDelay = useFormatDelay()
  const displayName = userName
    ? atHandle(userName, platform)
    : intl.formatMessage({ id: "posts.card.user_fallback", defaultMessage: "User" })
  // Read-only expand/collapse (used when there's no `onExpand` edit handler).
  const [expanded, setExpanded] = useState(false)
  // Per-part "show more/less" for long content (mirrors single-post behavior).
  const [expandedParts, setExpandedParts] = useState<Set<number>>(new Set())
  const togglePart = (index: number, e: React.MouseEvent) => {
    e.stopPropagation()
    setExpandedParts((prev) => {
      const next = new Set(prev)
      if (next.has(index)) next.delete(index)
      else next.add(index)
      return next
    })
  }

  const renderPart = (part: ThreadPreviewPart, index: number, isLast: boolean) => {
    // Part 1's avatar + name live in the parent card header in this mode.
    const hideHeader = firstPartInCardHeader && !firstPartIdentity && index === 0
    // The network's own feed fold (X's long post at ~280) shows even when expanded;
    // elsewhere a card clips past 500 unless it is always expanded.
    const fold = networkFold(platform, part.content)
    const isLong = fold !== null || (!alwaysExpanded && platform !== "x" && part.content.length > 500)
    const partExpanded = expandedParts.has(index)
    const shownContent = !isLong || partExpanded
      ? part.content
      : fold !== null ? `${fold}…` : part.content.slice(0, 500)
    const kind = part.kind ?? "thread"
    const badge = kind === "finisher"
      ? intl.formatMessage({ id: "composer.preview.finisher", defaultMessage: "Finisher" })
      : kind === "comment"
        ? intl.formatMessage({ id: "composer.preview.first_comment", defaultMessage: "First comment" })
        : `${index + 1}/${total}`
    const badgeClass = "shrink-0 bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground tabular-nums"
    return (
    <div key={index}>
    {index > 0 && !!part.delaySeconds && (
      <div
        data-testid="preview-delay-marker"
        className="flex items-center gap-3 pb-2"
      >
        <div className="flex w-9 shrink-0 justify-center">
          <Clock className="size-3.5 text-muted-foreground" />
        </div>
        <span className="text-[11px] text-muted-foreground">
          {intl.formatMessage(
            { id: "composer.preview.delay_marker", defaultMessage: "{delay} later" },
            { delay: formatDelay(part.delaySeconds) },
          )}
        </span>
      </div>
    )}
    <div className="relative flex gap-3" data-part-kind={kind}>
      {/* Avatar column with connector line */}
      <div className="relative flex w-9 shrink-0 flex-col items-center">
        {!hideHeader && (userName || userAvatarUrl) && (
          <PlatformAvatar
            platform={platform}
            avatarUrl={userAvatarUrl}
            username={userName}
            size={36}
            className="size-9"
          />
        )}
        {!isLast && hideHeader && <RailToCardAvatar />}
        {!isLast && <div className={cn("w-px flex-1 bg-border", !hideHeader && "mt-1")} />}
      </div>

      <div className="min-w-0 flex-1 pb-4">
        {!hideHeader && (
          <div className="flex items-center gap-1.5 text-sm">
            {(userName || userAvatarUrl) && (
              <span className="inline-flex items-center gap-0.5 truncate font-semibold text-foreground">
                <span className="ltr-run">{displayName}</span>
                <VerifiedBadge type={verifiedType} />
              </span>
            )}
            <span className={cn(badgeClass, (userName || userAvatarUrl) && "ml-auto")}>
              {badge}
            </span>
          </div>
        )}
        {/* Under the card's header part 1 has no name row: its number sits beside the text. */}
        {hideHeader && total > 1 && <span className={cn(badgeClass, "float-right ml-2")}>{badge}</span>}
        {part.content && (
          <p className={cn("whitespace-pre-wrap break-words text-md leading-relaxed text-foreground", !hideHeader && "mt-0.5")}>
            {shownContent}
          </p>
        )}
        {isLong && (
          <button
            type="button"
            onClick={(e) => togglePart(index, e)}
            aria-expanded={partExpanded}
            data-testid="preview-show-more"
            className="mt-0.5 block text-sm text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left"
          >
            {partExpanded
              ? intl.formatMessage({ id: "posts.card.show_less", defaultMessage: "Show less" })
              : intl.formatMessage({ id: "posts.card.show_more", defaultMessage: "Show more" })}
          </button>
        )}
        {part.media.length > 0 && (
          <div className="clear-both mt-2">
            <MediaGallery media={part.media} isEditable={false} platform={platform} density={density} renderBadge={tool ?? undefined} />
          </div>
        )}
      </div>
    </div>
    </div>
    )
  }

  // Compact: part 1 in full, the rest peeking behind a fade.
  const collapsible = !alwaysExpanded && collapsed && total > 1
  const isCompact = collapsible && !expanded
  const interactive = Boolean(onExpand)

  const handleShowAll = (e: React.MouseEvent | React.KeyboardEvent) => {
    e.stopPropagation()
    if (onExpand) onExpand()
    else setExpanded(true)
  }

  if (isCompact) {
    return (
      <div
        className={cn("flex flex-col", firstPartInCardHeader && "-ml-12", "cursor-text", className)}
        onClick={handleShowAll}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault()
            handleShowAll(e)
          }
        }}
      >
        {/* Part 1 — full */}
        {renderPart(parts[0], 0, false)}

        {/* Parts 2..N — clipped peek with bottom fade */}
        <div className="relative max-h-24 overflow-hidden [mask-image:linear-gradient(to_bottom,black_35%,transparent)]">
          {parts.slice(1).map((part, i) => renderPart(part, i + 1, i + 1 === parts.length - 1))}
        </div>

        <button
          type="button"
          onClick={handleShowAll}
          className="tap-target mt-1 self-start pl-12 text-[11px] text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left"
        >
          {intl.formatMessage(
            { id: "thread_preview.show_all", defaultMessage: "Show all {count, plural, one {# post} other {# posts}}" },
            { count: total },
          )}
        </button>
      </div>
    )
  }

  const clickToExpand = alwaysExpanded && interactive

  return (
    <div
      className={cn("flex flex-col", firstPartInCardHeader && "-ml-12", clickToExpand && "cursor-text", className)}
      onClick={clickToExpand ? handleShowAll : undefined}
      role={clickToExpand ? "button" : undefined}
      tabIndex={clickToExpand ? 0 : undefined}
      onKeyDown={clickToExpand ? (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault()
          handleShowAll(e)
        }
      } : undefined}
    >
      {parts.map((part, index) => renderPart(part, index, index === parts.length - 1))}
      {collapsible && expanded && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            setExpanded(false)
          }}
          className={cn("tap-target mt-1 self-start text-sm text-spot-text hover:underline cursor-pointer bg-transparent border-none p-0 text-left", firstPartInCardHeader && "pl-12")}
        >
          {intl.formatMessage({ id: "thread_preview.show_less", defaultMessage: "Show less posts" })}
        </button>
      )}
    </div>
  )
}

/**
 * Part 1 under a card's header: its rail runs up to the card's avatar (above the channel row
 * between them), so the thread reads as one line from the avatar down.
 */
function RailToCardAvatar() {
  const ref = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState(0)
  useLayoutEffect(() => {
    const line = ref.current
    const row = line?.parentElement
    const avatar = row?.closest('[data-slot="card"]')?.querySelector<HTMLElement>("[data-card-avatar]")
    if (!line || !row || !avatar) return
    const measure = () => {
      const gap = row.getBoundingClientRect().top - avatar.getBoundingClientRect().bottom
      setHeight(Math.max(0, Math.round(gap) - 4))
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(avatar.parentElement ?? avatar)
    observer.observe(row)
    return () => observer.disconnect()
  }, [])
  return (
    <div
      ref={ref}
      aria-hidden
      data-testid="thread-rail-to-avatar"
      className="pointer-events-none absolute bottom-full left-1/2 w-px -translate-x-1/2 bg-border"
      style={{ height }}
    />
  )
}
