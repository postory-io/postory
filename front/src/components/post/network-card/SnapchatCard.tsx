"use client"

import { createElement } from "react"
import { Ellipsis, Forward, Heart, Link2, MessageCircle } from "lucide-react"
import { useIntl } from "react-intl"
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits"
import { cn } from "@/lib/utils"
import { CardAvatar, CardRoot, Verified, usePartTimes } from "./parts"
import type { NetworkCardProps } from "./types"
import { MediaAsk } from "./MediaAsk"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"
import { linkDomain } from "./linkDomain"

/**
 * Snapchat: one full-screen 9:16 snap. A Spotlight wears its account, description
 * and link bottom-left and its rail bottom-right; a Story and a Saved Story wear the
 * account on top (a Saved Story its title under it) and no caption: Snapchat shows
 * none. No media yet: the empty frame asks for it.
 * In a host card's editable body: the title, the text and the host's media.
 */
export function SnapchatCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, titleField, onOpen, bleed = false, className }: NetworkCardProps) {
  const intl = useIntl()
  const time = usePartTimes(post)[0]
  const frameMaxWidth = cappedFrameWidth(useCardMediaCap(), 9 / 16)
  const { author, postType, settings } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const cover = first.media.find((item) => item.status !== "removed")
  const spotlight = postType?.caption !== false
  const saved = postType?.id === "saved_story"
  const title = saved && typeof settings?.title === "string" ? settings.title.trim() : ""
  // A Saved Story takes no link.
  const domain = saved ? null : linkDomain(settings?.link)
  const noCaption = !spotlight && first.content.trim() && (
    <p data-testid="network-card-no-caption" className="px-3 pt-2.5 text-center text-xs text-faint">
      {intl.formatMessage(
        { id: "composer.preview.no_caption", defaultMessage: "{type} shows no caption" },
        { type: post.postTypeLabel ?? postType?.label ?? "" },
      )}
    </p>
  )
  const link = domain && (
    <span data-testid="network-card-snap-link" className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-white/90 px-2.5 py-1 text-[12px] font-semibold text-black">
      <Link2 aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">{domain}</span>
    </span>
  )

  // A host card edits the post in place: its fields cannot sit on the snap.
  if (firstText !== undefined || firstMedia !== undefined) {
    return (
      <CardRoot platform="snapchat" postType={postType?.id} onOpen={onOpen} className={className}>
        {titleField !== undefined && <div className="mb-2 text-[16px] font-semibold leading-tight">{titleField}</div>}
        {firstText}
        {firstMedia}
        {link && <div className="mt-2">{link}</div>}
      </CardRoot>
    )
  }

  const account = (
    <span className="flex min-w-0 items-center gap-2 text-[14px] font-semibold">
      <CardAvatar author={author} size={32} />
      <span className="truncate">{author.name}</span>
      {author.verified && <Verified type={author.verified} />}
      {time && <span className="shrink-0 text-[12px] font-normal text-white/75">{time}</span>}
    </span>
  )
  return (
    <CardRoot platform="snapchat" postType={postType?.id} onOpen={onOpen} className={className}>
      <div className={hideAuthor || bleed ? undefined : "p-4"}>
        <div
          data-testid="network-card-frame"
          data-frame="vertical"
          style={frameMaxWidth && !bleed ? { maxWidth: frameMaxWidth } : undefined}
          className={cn("group/frame relative aspect-[9/16] w-full overflow-hidden bg-black", !bleed && "mx-auto max-w-80 rounded-lg")}
        >
          {cover ? (
            <PreviewMediaItem item={cover} className="absolute inset-0 size-full" fit="cover" player badges={false} />
          ) : (
            <div className="absolute inset-0 flex items-center px-3">
              <MediaAsk className="bg-white/10 text-white/70" />
            </div>
          )}
          {/* The app's own chrome over the snap; once a video plays, the player's controls take its place. */}
          <div className="pointer-events-none absolute inset-0 text-white [text-shadow:0_1px_2px_rgba(0,0,0,0.5)] group-has-[video[controls]]/frame:hidden">
            {spotlight ? (
              <>
                <div aria-hidden className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-black/75 via-black/30 to-transparent" />
                {!hideEngagement && (
                  <div aria-hidden className="absolute bottom-4 right-3 flex flex-col items-center gap-5">
                    {[Heart, MessageCircle, Forward, Ellipsis].map((icon, i) => (
                      <span key={i}>{createElement(icon, { className: "size-7 drop-shadow-[0_1px_2px_rgba(0,0,0,0.45)]", strokeWidth: 2 })}</span>
                    ))}
                  </div>
                )}
                <div className={cn("absolute bottom-4 left-3.5 flex flex-col items-start gap-2", hideEngagement ? "right-3.5" : "right-14")}>
                  {account}
                  {first.content.trim() && <p className="line-clamp-3 whitespace-pre-line break-words text-[13px] leading-[1.35]">{first.content}</p>}
                  {link}
                </div>
              </>
            ) : (
              <>
                <div aria-hidden className="absolute inset-x-0 top-0 h-1/4 bg-gradient-to-b from-black/50 to-transparent" />
                <div className="absolute inset-x-3 top-3 flex flex-col gap-1.5">
                  {account}
                  {title && <p data-testid="network-card-snap-title" data-card-title="" className="break-words text-[14px] font-semibold leading-tight">{title}</p>}
                </div>
                {link && <div className="absolute inset-x-3 bottom-4 flex justify-center">{link}</div>}
              </>
            )}
          </div>
        </div>
        {titleField !== undefined && <div className="mt-2 text-[16px] font-semibold leading-tight">{titleField}</div>}
        {noCaption}
      </div>
    </CardRoot>
  )
}
