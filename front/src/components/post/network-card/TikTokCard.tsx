"use client"

import { Music } from "lucide-react"
import { useIntl } from "react-intl"
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits"
import { TikTokFeedOverlay } from "@/components/post/TikTokFeedOverlay"
import { CardAvatar, CardRoot, Verified, compact, usePartTimes } from "./parts"
import type { NetworkCardProps } from "./types"
import { MediaAsk } from "./MediaAsk"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"

/**
 * TikTok: a 9:16 frame with the video, playing in place (or the photo); the right rail
 * (avatar, with its follow + on someone else's video; like, comment, save, share, the sound's disc); name,
 * caption and sound bottom-left. No video yet: the empty frame asks for one.
 * In a host card's editable body: the caption, the host's media, the sound line.
 */
export function TikTokCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, onOpen, bleed = false, className }: NetworkCardProps) {
  const intl = useIntl()
  const times = usePartTimes(post)
  // A list's card: the 9:16 frame no taller than its cap, the width follows.
  const frameMaxWidth = cappedFrameWidth(useCardMediaCap(), 9 / 16)
  const { stats, author } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const cover = first.media.find((item) => item.status !== "removed")
  const sound =
    post.sound ??
    intl.formatMessage(
      { id: "start.gallery.tiktok.original_sound", defaultMessage: "original sound - {handle}" },
      { handle: author.handle || author.name },
    )
  const soundLine = (
    <p className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[12.5px]">
      <Music aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">{sound}</span>
    </p>
  )
  // In a host card that edits the post in place, the caption and the media
  // editor cannot sit on the video: the caption, the media, then the sound.
  if (firstText !== undefined || firstMedia !== undefined) {
    return (
      <CardRoot platform="tiktok" onOpen={onOpen} className={className}>
        {firstText}
        {firstMedia}
        <div className="text-faint">{soundLine}</div>
      </CardRoot>
    )
  }
  return (
    <CardRoot platform="tiktok" onOpen={onOpen} className={className}>
      {/* Inset and rounded in the card, as the other networks' media. */}
      {/* The feed itself (`bleed`): the video is the card, edge to edge, as TikTok shows it. */}
      <div className={hideAuthor || bleed ? undefined : "p-4"}>
        <div data-testid="network-card-frame" data-frame="vertical" style={frameMaxWidth && !bleed ? { maxWidth: frameMaxWidth } : undefined} className={bleed ? "group/frame relative aspect-[9/16] w-full overflow-hidden bg-black" : "group/frame relative mx-auto aspect-[9/16] w-full max-w-80 overflow-hidden rounded-lg bg-black"}>
          {cover ? (
            // TikTok's own chrome sits on the video: no length over it. Once it plays, the player's controls take the chrome's place.
            <PreviewMediaItem item={cover} className="absolute inset-0 size-full" fit="cover" player badges={false} />
          ) : (
            // TikTok's overlay needs its 9:16 frame: the same ask as every network, inside it.
            <div className="absolute inset-0 flex items-center px-3">
              <MediaAsk className="bg-white/10 text-white/70" />
            </div>
          )}
          <TikTokFeedOverlay
            className="group-has-[video[controls]]/frame:hidden"
            avatar={(size) => <CardAvatar author={author} size={size} />}
            name={
              <>
                <span className="truncate">{bleed ? author.handle || author.name : author.name}</span>
                {author.verified && <Verified type={author.verified} tone="tiktok" />}
              </>
            }
            meta={times[0] ? `· ${times[0]}` : undefined}
            caption={first.content.trim() ? first.content : undefined}
            sound={sound}
            follow={!!post.follow}
            liked={bleed}
            hideActions={hideEngagement}
            stats={{
              likes: compact(intl, stats?.likes),
              replies: compact(intl, stats?.replies),
              saves: compact(intl, stats?.saves),
              shares: compact(intl, stats?.shares),
            }}
          />
        </div>
      </div>
    </CardRoot>
  )
}
