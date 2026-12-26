"use client"

import { createElement, useState } from "react"
import { Forward, Link2, Lock, MessageSquareText, ThumbsDown, ThumbsUp, Video, type LucideIcon } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { MediaTile } from "@/components/post/media/MediaTile"
import { formatDuration, isYouTubeShort } from "@/components/post/media/mediaLayout"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { COVER_FIELD, useCoverFile } from "@/components/post/youtubeCover"
import { xEntitySpans } from "@/lib/unicodeFonts"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"
import { CardAvatar, CardRoot, CardText, Verified, compact } from "./parts"
import type { NetworkCardProps } from "./types"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"
import { useCardReadOnly } from "./readOnly"
import { MEDIA_ASK_BUTTON, useMediaAskAction } from "./MediaAsk"

/** The first three hashtags of the description: YouTube prints them beside the views, unless the title has its own. */
function descriptionTags(description: string, title: string): string[] {
  if (xEntitySpans(title).some((span) => span.kind === "hashtag")) return []
  return xEntitySpans(description)
    .filter((span) => span.kind === "hashtag")
    .map((span) => description.slice(span.start, span.end))
    .slice(0, 3)
}

const addTitleText = (intl: IntlShape) => intl.formatMessage({ id: "network_card.yt.add_title", defaultMessage: "Add a title" })

const usable = (item: PostMedia) => item.status !== "removed" || item.removedReason === "retention"

/** One count of the Shorts player's rail: the glyph in its dark round, the label under it. */
function ShortsStat({ icon, label }: { icon: LucideIcon; label?: string }) {
  return (
    <span className="flex flex-col items-center gap-1 text-[12px] font-medium text-white [text-shadow:0_1px_2px_rgba(0,0,0,0.5)]">
      <span className="grid size-11 place-items-center rounded-full bg-black/35">
        {createElement(icon, { "aria-hidden": true, strokeWidth: 1.75, className: "size-6 fill-white/0 text-white" })}
      </span>
      {label && <span className="tabular-nums">{label}</span>}
    </span>
  )
}

/**
 * YouTube, as its watch page shows a video: the 16:9 player (the cover — the
 * account's Cover setting, else a photo beside the video — over the video until
 * it plays, its length and play mark; a vertical video
 * whole on black), "Unlisted" or "Private" above the title, the title (the
 * account's setting; a placeholder until set), the channel with Subscribe, the
 * like and share pills (no counts: the composer has no real ones ), then
 * the description box — labelled "Description" (the title "Title"), the first
 * three hashtags, the description folded at "...more". The tags field is
 * never shown to viewers, so the card draws none.
 * A vertical or square video known to be up to three minutes is a Short: the
 * Shorts player's 9:16 frame, the rail on the right, channel, Subscribe and the
 * title over the bottom.
 * In a host card's editable body: the host's media and text stand in.
 */
export function YouTubeCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, titleField, onOpen, bleed = false, className }: NetworkCardProps) {
  const intl = useIntl()
  const readOnly = useCardReadOnly()
  const onAddMedia = useMediaAskAction()
  const [started, setStarted] = useState(false)
  const [broken, setBroken] = useState(false)
  const { author, stats, settings } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const media = first.media.filter(usable)
  const video = media.find((item) => item.mediaType === "video")
  // The cover: the account's setting (a library file), else a photo beside the video (older posts).
  const legacyCover = media.find((item) => item.mediaType === "image")
  const coverFile = useCoverFile(settings?.[COVER_FIELD])
  const coverUrl = post.coverUrl ?? coverFile?.url ?? legacyCover?.publicUrl
  const sizeOf = useMediaSizes(video ? [video] : [])
  const title = typeof settings?.title === "string" ? settings.title.trim() : ""
  // The placeholder asks for a title only of who can set it, where the settings are known; a host that passes none draws no title line.
  const titleShown = title || (settings && !readOnly ? addTitleText(intl) : "")
  const privacy = settings?.privacy_status === "unlisted" || settings?.privacy_status === "private" ? settings.privacy_status : null
  const paid = settings?.has_paid_product_placement === true
  const short = firstMedia === undefined && !!video && isYouTubeShort(sizeOf(video), video.durationSeconds)
  const shortCap = cappedFrameWidth(useCardMediaCap(), 9 / 16)

  const t = {
    addVideo: intl.formatMessage({ id: "network_card.yt.add_video", defaultMessage: "Add a video" }),
    subscribe: intl.formatMessage({ id: "network_card.yt.subscribe", defaultMessage: "Subscribe" }),
    paid: intl.formatMessage({ id: "network_card.yt.paid_promotion", defaultMessage: "Includes paid promotion" }),
    share: intl.formatMessage({ id: "network_card.yt.share", defaultMessage: "Share" }),
    dislike: intl.formatMessage({ id: "network_card.yt.dislike", defaultMessage: "Dislike" }),
    title: intl.formatMessage({ id: "network_card.yt.title_label", defaultMessage: "Title" }),
    description: intl.formatMessage({ id: "network_card.yt.description_label", defaultMessage: "Description" }),
  }
  const fieldLabel = (text: string) => (
    <span className="block text-[12px] font-medium uppercase tracking-wide text-faint">{text}</span>
  )
  // "Unlisted" or "Private" as YouTube badges it: grey under the player, on the video's shade in a Short.
  const privacyMark = (onVideo: boolean) => privacy && (
    <span
      data-testid="network-card-yt-privacy"
      className={cn(
        "inline-flex items-center gap-1 rounded-[4px] px-1.5 py-0.5 text-[12px] font-medium",
        onVideo ? "bg-black/60 text-white" : "bg-black/5 text-faint dark:bg-white/10",
      )}
    >
      {createElement(privacy === "private" ? Lock : Link2, { "aria-hidden": true, className: "size-3.5", strokeWidth: 2 })}
      {privacy === "private"
        ? intl.formatMessage({ id: "network_card.yt.private", defaultMessage: "Private" })
        : intl.formatMessage({ id: "network_card.yt.unlisted", defaultMessage: "Unlisted" })}
    </span>
  )
  const paidMark = paid && (
    <span data-testid="network-card-yt-paid" className="pointer-events-none absolute left-2 top-2 rounded-[4px] bg-black/60 px-2 py-1 text-[12px] font-medium text-white">
      {t.paid}
    </span>
  )
  const emptyLook = "absolute inset-0 flex flex-col items-center justify-center gap-2 text-white/70"
  const emptyWords = (
    <>
      <Video aria-hidden className="size-8" />
      {!readOnly && <span className="text-xs">{t.addVideo}</span>}
    </>
  )
  const emptyFrame = onAddMedia && !readOnly ? (
    <button type="button" data-testid="network-card-media-ask" onClick={onAddMedia} className={cn(emptyLook, "w-full rounded-xl", MEDIA_ASK_BUTTON)}>{emptyWords}</button>
  ) : (
    <div className={emptyLook}>{emptyWords}</div>
  )

  if (short && video) {
    return (
      <CardRoot platform="youtube" postType="short" onOpen={onOpen} className={className}>
        <div className={hideAuthor || bleed ? undefined : "p-4"}>
          <div
            data-testid="network-card-frame"
            data-frame="short"
            // 9:16 at most 20rem wide, and short enough to sit whole in a laptop's preview pane (the composer's chrome is ~290px).
            // A list's card caps it lower still (`CardMediaCap`). The feed itself (`bleed`): the Short is the card, edge to edge.
            style={bleed ? undefined : { width: `min(100%, 20rem, max(11rem, calc((100svh - 290px) * 9 / 16))${shortCap ? `, ${shortCap}` : ""})` }}
            className={cn("group/frame @container/short relative mx-auto aspect-[9/16] overflow-hidden bg-black", bleed ? "w-full" : "rounded-xl")}
          >
            {/* The Shorts player's own chrome sits on the video: no length over it; a square or 4:5 Short whole on black. Once it plays, the player's controls take the chrome's place. */}
            <MediaTile item={video} poster={coverUrl} fit="contain" backdrop={false} player badges={false} className="absolute inset-0 size-full" />
            <div className="pointer-events-none absolute inset-0 group-has-[video[controls]]/frame:hidden">
              <div aria-hidden className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-black/75 via-black/30 to-transparent" />
              {(paid || privacy) && (
                <div className="absolute left-2 top-2 flex flex-col items-start gap-1.5">
                  {paid && <span data-testid="network-card-yt-paid" className="rounded-[4px] bg-black/60 px-2 py-1 text-[12px] font-medium text-white">{t.paid}</span>}
                  {privacyMark(true)}
                </div>
              )}
              {!hideEngagement && <div aria-hidden className="absolute bottom-4 right-2 flex flex-col items-center gap-3">
                <ShortsStat icon={ThumbsUp} label={compact(intl, stats?.likes)} />
                <ShortsStat icon={ThumbsDown} label={t.dislike} />
                <ShortsStat icon={MessageSquareText} label={compact(intl, stats?.replies || undefined)} />
                <ShortsStat icon={Forward} label={t.share} />
              </div>}
              <div className="absolute bottom-4 left-3 right-14 text-white [text-shadow:0_1px_2px_rgba(0,0,0,0.5)]">
                <p className="flex min-w-0 items-center gap-2 text-[14px] font-medium">
                  <CardAvatar author={author} size={32} />
                  {/* The handle wins: Subscribe sits beside it only where the whole handle fits, else it wraps to a clipped second line. */}
                  <span className="flex h-[30px] min-w-0 flex-1 flex-wrap content-start items-center gap-x-2 overflow-hidden">
                    <span className="ltr-run max-w-full truncate leading-[30px]">@{author.handle || author.name}</span>
                    <span aria-hidden className="shrink-0 rounded-full bg-white px-3 py-1.5 text-[12px] leading-[18px] font-medium text-[#0f0f0f] [text-shadow:none]">{t.subscribe}</span>
                  </span>
                </p>
                {titleShown && (
                  <p data-testid="network-card-yt-title" className={cn("mt-2 line-clamp-2 break-words text-[14px] leading-[1.35]", !title && "text-white/70")}>
                    {titleShown}
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      </CardRoot>
    )
  }

  const player = firstMedia !== undefined ? firstMedia : (
    <div
      data-testid="network-card-frame"
      data-frame="landscape"
      // The shared player owns Play/Pause; the length goes only when playback actually starts.
      onPlayCapture={() => setStarted(true)}
      className="group/yt relative aspect-video w-full overflow-hidden rounded-xl bg-black"
    >
      {video ? (
        // The cover photo stands over the video until it plays, as YouTube's thumbnail does; a vertical video sits whole on black.
        <>
          <MediaTile item={video} poster={coverUrl} fit="contain" backdrop={false} player badges={false} onError={() => setBroken(true)} className="absolute inset-0 size-full" />
          {!started && !broken && (
            // Keep the network length chip without drawing a second central play button.
            <span aria-hidden className="pointer-events-none absolute inset-0">
              {video.durationSeconds ? (
                <span data-testid="network-card-yt-duration" className="absolute bottom-2 right-2 rounded-[4px] bg-black/80 px-1 py-px text-[12px] font-medium leading-[18px] text-white">
                  {formatDuration(video.durationSeconds)}
                </span>
              ) : null}
            </span>
          )}
        </>
      ) : legacyCover ? (
        <MediaTile item={legacyCover} fit="cover" badges={false} className="absolute inset-0 size-full" />
      ) : (
        emptyFrame
      )}
      {paidMark}
    </div>
  )
  const tags = descriptionTags(first.content, title)
  const views = stats?.views
  // The box is labelled "Description" and the title "Title" (a bare "now" over the text read as nothing).
  const metaLine = (views !== undefined || tags.length > 0) && (
    <p data-testid="network-card-yt-meta" className="flex flex-wrap gap-x-2 text-[14px] font-medium text-ink">
      {views !== undefined && (
        <span>
          {intl.formatMessage(
            { id: "network_card.yt.views", defaultMessage: "{count, plural, one {{shown} view} other {{shown} views}}" },
            { count: views, shown: compact(intl, views) },
          )}
        </span>
      )}
      {tags.map((tag) => (
        <span key={tag} className="text-[#065fd4] dark:text-[#3ea6ff]">{tag}</span>
      ))}
    </p>
  )
  const likes = compact(intl, stats?.likes)

  return (
    <CardRoot platform="youtube" postType="video" onOpen={onOpen} className={className}>
      <div className={hideAuthor ? undefined : "p-4"}>
        {player}
        {privacy && <div className="mt-3">{privacyMark(false)}</div>}
        {(titleShown || titleField !== undefined) && (
          <div className={privacy ? "mt-1.5" : "mt-3"}>
            {fieldLabel(t.title)}
            {titleField !== undefined ? (
              <div className="mt-0.5 text-[18px] font-bold leading-[1.35]">{titleField}</div>
            ) : (
              <p
                data-testid="network-card-yt-title"
                data-card-title=""
                className={cn("mt-0.5 break-words text-[18px] font-bold leading-[1.35]", title ? "text-ink" : "text-faint")}
              >
                {titleShown}
              </p>
            )}
          </div>
        )}
        {!hideAuthor && (
          <div className="mt-3 flex min-w-0 items-center gap-3">
            <CardAvatar author={author} size={40} />
            <div className="min-w-0">
              <p className="flex min-w-0 items-center gap-1 text-[16px] font-semibold leading-tight text-ink">
                <span className="truncate">{author.name}</span>
                {author.verified && <Verified type={author.verified} />}
              </p>
              {author.followers != null && (
                // ph-mask: YouTube's statistic stays out of session replay (privacy §14k).
                <p className="ph-mask text-[12px] text-faint">
                  {intl.formatMessage(
                    { id: "network_card.yt.subscribers", defaultMessage: "{count, plural, one {{shown} subscriber} other {{shown} subscribers}}" },
                    { count: author.followers, shown: compact(intl, author.followers) },
                  )}
                </p>
              )}
            </div>
            <span aria-hidden className="shrink-0 rounded-full bg-[#0f0f0f] px-4 py-2 text-[14px] font-medium text-white dark:bg-[#f1f1f1] dark:text-[#0f0f0f]">
              {t.subscribe}
            </span>
          </div>
        )}
        {/* The actions under the channel, from the left, as YouTube's app lays them out. */}
        {!hideEngagement && (
          <div aria-hidden className="mt-3 flex items-center gap-2 text-[14px] font-medium text-ink">
            <span className="flex h-9 items-center rounded-full bg-black/5 dark:bg-white/10">
              <span className="flex items-center gap-1.5 pl-3 pr-3">
                <ThumbsUp className="size-5" strokeWidth={1.75} />
                {likes && <span className="tabular-nums">{likes}</span>}
              </span>
              <span className="h-6 w-px bg-black/10 dark:bg-white/20" />
              <span className="px-3">
                <ThumbsDown className="size-5" strokeWidth={1.75} />
              </span>
            </span>
            <span className="flex h-9 items-center gap-1.5 rounded-full bg-black/5 px-3 dark:bg-white/10">
              <Forward className="size-5" strokeWidth={1.75} />
              {t.share}
            </span>
          </div>
        )}
        {firstText !== undefined ? (
          <div className="mt-3">
            {fieldLabel(t.description)}
            <div className="mt-1">{firstText}</div>
          </div>
        ) : (
          (metaLine || first.content.trim()) && (
            <div data-testid="network-card-yt-description" className="mt-3 rounded-xl bg-black/5 p-3 dark:bg-white/10">
              {fieldLabel(t.description)}
              {metaLine && <div className="mt-1">{metaLine}</div>}
              <CardText platform="youtube" text={first.content} className="mt-1 text-[14px] leading-[1.45]" />
            </div>
          )
        )}
      </div>
    </CardRoot>
  )
}
