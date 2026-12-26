"use client"

import { useState } from "react"
import { Bookmark, Ellipsis, Heart, MessageCircle, Send } from "lucide-react"
import { useIntl } from "react-intl"
import { MEDIA_PRESETS, layoutMedia } from "@/components/post/media/mediaLayout"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { cn } from "@/lib/utils"
import { InstagramCarousel, InstagramDots } from "./InstagramCarousel"
import { CardAvatar, CardRoot, CardText, PartTag, Stat, Verified, compact, usePartTimes } from "./parts"
import type { CardAuthor, CardPart, NetworkCardProps } from "./types"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"
import { MediaAsk } from "./MediaAsk"

/**
 * A comment as Instagram draws it: the handle in bold and the text on one line, a
 * heart at the right, and "30m · 8 likes · Reply" in grey under it; a first
 * comment or finisher adds its quiet tag at the end of that line.
 */
function InstagramComment({
  author,
  part,
  time,
  likes,
  hideEngagement = false,
}: {
  author: CardAuthor
  part: CardPart
  time: string | null
  likes?: number
  hideEngagement?: boolean
}) {
  const intl = useIntl()
  const handle = author.handle || author.name
  return (
    <div className="flex gap-3" data-testid="network-card-comment" data-part-kind={part.kind ?? "thread"}>
      <CardAvatar author={author} size={32} />
      <div className="min-w-0 flex-1">
        <CardText platform="instagram" text={part.content} className="text-[14px] leading-[18px]" lead={<><span className="font-semibold">{handle}</span>{" "}</>} />
        <p data-testid="network-card-comment-meta" className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[12px] font-medium text-faint">
          {time && <span>{time}</span>}
          {likes !== undefined && (
            <span>
              {intl.formatMessage({ id: "start.gallery.ig.likes", defaultMessage: "{count, plural, one {# like} other {# likes}}" }, { count: likes })}
            </span>
          )}
          <span className="font-semibold">{intl.formatMessage({ id: "network_card.action.reply", defaultMessage: "Reply" })}</span>
          <PartTag kind={part.kind} />
        </p>
      </div>
      {!hideEngagement && <Heart aria-hidden className="mt-0.5 size-3.5 shrink-0 text-faint" strokeWidth={1.75} />}
    </div>
  )
}

/**
 * Instagram: a ring avatar, the handle • time and
 * "···"; the media inset and rounded in the card — at the first item's shape
 * (4:5–1.91:1) for a post or carousel ("1/N", its dots over its foot), whole in
 * a 9:16 frame on black for a reel, whole over a blur of itself under its own chrome
 * (progress bar, author, reply pill) for a story — then heart
 * and comment with their counts, share, save; the caption under the handle, cut at
 * "… more"; later parts and the first comment as comments. A story shows its media
 * alone, with no caption.
 */
export function InstagramCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, carouselEdit, onOpen, bleed = false, className }: NetworkCardProps) {
  const intl = useIntl()
  const [slide, setSlide] = useState(0)
  const times = usePartTimes(post)
  const { author, stats, postType } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const media = first.media.filter((item) => item.status !== "removed" || item.removedReason === "retention")
  const sizeOf = useMediaSizes(media)
  const vertical = postType?.frame === "vertical"
  // A 9:16 frame shows its media whole: a reel on black bars, a story over a blur of itself, as Instagram does.
  const story = vertical && postType?.caption === false
  const caption = postType?.caption !== false
  const comments = postType?.comments === false ? [] : post.parts.slice(1).filter((part) => part.content.trim())
  const handle = author.handle || author.name
  const firstSize = media[0] ? sizeOf(media[0]) : null
  // The frame takes the first slide's shape, held in the feed's range (4:5–1.91:1).
  const frame = layoutMedia(MEDIA_PRESETS.instagram, [firstSize ? firstSize.width / firstSize.height : 1], {
    frameRange: postType?.image_aspect,
    density: "full",
  })
  const ratio = vertical ? 9 / 16 : frame?.mode === "single" ? frame.ratio : 1
  // A list's card: the frame no taller than its cap, the width follows its shape.
  const frameMaxWidth = cappedFrameWidth(useCardMediaCap(), ratio)
  const shown = Math.min(slide, Math.max(media.length - 1, 0))
  // The feed itself (`bleed`): a reel's frame runs edge to edge under the header, as Instagram's feed shows it.
  const reelBleed = bleed && vertical
  const pad = hideAuthor || reelBleed ? undefined : story ? "px-4 pt-4" : "px-4"

  const frameBox = firstMedia !== undefined ? firstMedia : (
    <div className={pad}>
      <div
        data-testid="network-card-frame"
        data-frame={vertical ? "vertical" : "auto"}
        style={frameMaxWidth && !reelBleed ? { maxWidth: frameMaxWidth } : undefined}
        className={cn("group/frame relative mx-auto w-full overflow-hidden", reelBleed ? "bg-black" : "rounded-lg", vertical && !reelBleed && "max-w-80 bg-black")}
      >
        {story && (
          // A story wears its own chrome over the media: the progress bar, the author, and the reply pill; a video's player takes its place.
          <div aria-hidden data-testid="network-card-story-chrome" className="pointer-events-none absolute inset-0 z-[2] flex flex-col justify-between group-has-[video[controls]]/frame:hidden bg-gradient-to-b from-black/35 via-transparent via-25% to-black/35 p-2.5 text-white">
            <div>
              <div className="h-0.5 overflow-hidden rounded-full bg-white/40">
                <div className="h-full w-1/3 bg-white" />
              </div>
              {!hideAuthor && (
                <div className="mt-2.5 flex items-center gap-2 text-[13px]">
                  <CardAvatar author={author} size={28} />
                  <span className="truncate font-semibold">{handle}</span>
                  {times[0] && <span className="shrink-0 text-white/70">{times[0]}</span>}
                  <Ellipsis className="ml-auto size-5 shrink-0" />
                </div>
              )}
            </div>
            <div className="flex items-center gap-3">
              <span className="flex-1 truncate rounded-full border border-white/70 px-3.5 py-2 text-[13px]">
                {intl.formatMessage({ id: "network_card.ig.send_message", defaultMessage: "Send message" })}
              </span>
              {!hideEngagement && <Heart className="size-6 shrink-0" strokeWidth={1.75} />}
              {!hideEngagement && <Send className="size-6 shrink-0" strokeWidth={1.75} />}
            </div>
          </div>
        )}
        {media.length > 1 && !story && <InstagramDots count={media.length} index={shown} />}
        {media.length > 0 ? (
          <InstagramCarousel slides={media} index={shown} onIndex={setSlide} ratio={ratio} fit={vertical ? "contain" : "cover"} backdrop={story} badges={!story} edit={story ? undefined : carouselEdit} />
        ) : story ? (
          // A story's chrome needs its 9:16 frame: the same ask, inside it.
          <div style={{ aspectRatio: String(ratio) }} className="flex w-full items-center bg-black px-3">
            <MediaAsk className="bg-white/10 text-white/70" />
          </div>
        ) : (
          <MediaAsk />
        )}
      </div>
    </div>
  )

  return (
    <CardRoot platform="instagram" postType={postType?.id} onOpen={onOpen} className={className}>
      {!hideAuthor && !story && (
        <div className="flex items-center gap-2.5 px-4 pb-3 pt-3.5">
          <CardAvatar author={author} size={32} ring />
          <p className="flex min-w-0 flex-1 items-center gap-1 text-[14px]">
            <span className="truncate font-semibold text-ink">{handle}</span>
            {author.verified && <Verified type={author.verified} tone="instagram" />}
            {times[0] && (
              <>
                <span aria-hidden className="text-faint">•</span>
                <span className="shrink-0 text-faint">{times[0]}</span>
              </>
            )}
          </p>
          <Ellipsis aria-hidden className="size-5 shrink-0 text-ink" />
        </div>
      )}
      {frameBox}
      {caption ? (
        <div className={hideAuthor ? "pt-3" : "px-4 pb-4 pt-3"}>
          {!hideEngagement && (
            <div aria-hidden className="relative flex items-center gap-4 text-[14px] font-semibold text-ink">
              <Stat icon={Heart} size={24} value={compact(intl, stats?.likes)} />
              <Stat icon={MessageCircle} size={24} value={compact(intl, stats?.replies)} className="[&>svg]:-scale-x-100" />
              <Stat icon={Send} size={23} />
              <Stat icon={Bookmark} size={24} className="ml-auto" />
            </div>
          )}
          {firstText !== undefined ? (
            <div className="mt-2.5">{firstText}</div>
          ) : (
            <CardText
              platform="instagram"
              text={first.content}
              className="mt-2.5 text-[14px] leading-[18px]"
              lead={first.content.trim() ? <><span className="font-semibold">{handle}</span>{" "}</> : undefined}
            />
          )}
          {comments.length > 0 && (
            <div className="mt-4 flex flex-col gap-3.5">
              {comments.map((part) => {
                const at = post.parts.indexOf(part)
                return <InstagramComment key={at} author={author} part={part} time={times[at]} likes={stats?.commentLikes} hideEngagement={hideEngagement} />
              })}
            </div>
          )}
        </div>
      ) : (
        <div className={hideAuthor ? undefined : "pb-4"}>
          {first.content.trim() && (
            <p data-testid="network-card-no-caption" className="px-3 pt-2.5 text-center text-xs text-faint">
              {intl.formatMessage(
                { id: "composer.preview.no_caption", defaultMessage: "{type} shows no caption" },
                { type: post.postTypeLabel ?? postType?.label ?? "" },
              )}
            </p>
          )}
        </div>
      )}
    </CardRoot>
  )
}
