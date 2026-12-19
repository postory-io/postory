"use client"

import { useState } from "react"
import { ChevronDown, Ellipsis, Heart, MessageCircle, Share } from "lucide-react"
import { useIntl } from "react-intl"
import { MEDIA_PRESETS, layoutMedia } from "@/components/post/media/mediaLayout"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { InstagramCarousel, InstagramDots } from "./InstagramCarousel"
import { CardAvatar, CardRoot, CardText, Stat, compact } from "./parts"
import type { NetworkCardProps } from "./types"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"
import { MediaAsk } from "./MediaAsk"

/** A Pin's destination as Pinterest names it under the picture: its host, no "www.". */
function linkDomain(link: unknown): string | null {
  if (typeof link !== "string" || !link) return null
  try {
    return new URL(link).hostname.replace(/^www\./, "")
  } catch {
    return null
  }
}

/**
 * Pinterest (a Pin's close-up): the picture first at its own shape, rounded, a
 * carousel of 2-5 swiping with its dots, a video playing in place; heart and
 * comment with their counts, share and "···", the board (no Save button); the
 * link's domain, the title in bold, the description; the author under them. No
 * media yet: a compact frame asks for one (a Pin needs it).
 */
export function PinterestCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, carouselEdit, titleField, onOpen, className }: NetworkCardProps) {
  const intl = useIntl()
  const [slide, setSlide] = useState(0)
  const { author, stats, settings } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const media = first.media.filter((item) => item.status !== "removed" || item.removedReason === "retention")
  const sizeOf = useMediaSizes(media)
  const firstSize = media[0] ? sizeOf(media[0]) : null
  const frame = layoutMedia(MEDIA_PRESETS.pinterest, [firstSize ? firstSize.width / firstSize.height : 2 / 3], { density: "full" })
  const ratio = frame?.mode === "single" ? frame.ratio : 2 / 3
  const frameMaxWidth = cappedFrameWidth(useCardMediaCap(), ratio)
  const shown = Math.min(slide, Math.max(media.length - 1, 0))
  const title = typeof settings?.title === "string" ? settings.title.trim() : ""
  const domain = linkDomain(settings?.link)

  const picture = firstMedia !== undefined ? firstMedia : (
    <div data-testid="network-card-frame" data-frame="auto" style={frameMaxWidth ? { maxWidth: frameMaxWidth } : undefined} className="relative mx-auto w-full overflow-hidden rounded-[16px]">
      {media.length > 1 && <InstagramDots count={media.length} index={shown} />}
      {media.length > 0 ? (
        <InstagramCarousel slides={media} index={shown} onIndex={setSlide} ratio={ratio} edit={carouselEdit} />
      ) : (
        <MediaAsk />
      )}
    </div>
  )

  return (
    <CardRoot platform="pinterest" onOpen={onOpen} className={className}>
      <div className={hideAuthor ? undefined : "px-4 pb-4 pt-4"}>
        {picture}
        <div aria-hidden className="mt-3 flex items-center gap-4 text-[14px] font-semibold text-ink">
          {!hideEngagement && (
            <>
              <Stat icon={Heart} size={22} value={compact(intl, stats?.likes)} />
              <Stat icon={MessageCircle} size={22} value={compact(intl, stats?.replies)} />
              <Stat icon={Share} size={22} />
              <Stat icon={Ellipsis} size={22} />
            </>
          )}
          <span className="ml-auto flex min-w-0 items-center gap-2">
            {post.choiceLabel && (
              <span data-testid="network-card-board" className="flex min-w-0 items-center gap-0.5 text-[14px]">
                <span className="truncate">{post.choiceLabel}</span>
                <ChevronDown className="size-4 shrink-0" strokeWidth={2} />
              </span>
            )}
          </span>
        </div>
        {domain && <p data-testid="network-card-pin-link" className="mt-3 truncate text-[14px] text-ink underline underline-offset-2">{domain}</p>}
        {titleField !== undefined ? (
          <div className="mt-2 text-[20px] font-semibold leading-tight">{titleField}</div>
        ) : (
          title && <p data-testid="network-card-pin-title" data-card-title="" className="mt-2 break-words text-[20px] font-semibold leading-tight text-ink">{title}</p>
        )}
        {firstText !== undefined ? (
          <div className="mt-2">{firstText}</div>
        ) : (
          <CardText platform="pinterest" text={first.content} className="mt-2 text-[14px] leading-[1.45]" />
        )}
        {!hideAuthor && (
          <div className="mt-3 flex items-center gap-2.5">
            <CardAvatar author={author} size={32} />
            <span className="min-w-0 truncate text-[14px] font-semibold text-ink">{author.name}</span>
          </div>
        )}
      </div>
    </CardRoot>
  )
}
