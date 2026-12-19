"use client"

import { Ellipsis, Forward, Heart, MessageCircle, ThumbsUp, X } from "lucide-react"
import { useIntl } from "react-intl"
import { PreviewMediaItem } from "@/components/post/NetworkPreviewBits"
import { BarAction, Reactions, commentsLabel, useBarWords } from "./feedBits"
import { CardAvatar, CardMedia, CardRoot, CardText, LinkImage, PartTag, useLinkPicture, TimeGlobe, usePartTimes, useLinkCard } from "./parts"
import type { CardAuthor, CardLink, CardPart, NetworkCardProps } from "./types"
import { cappedFrameWidth, useCardMediaCap } from "./mediaCap"

/** Facebook's link card: the picture, then the domain in capitals and the title on a quiet strip. */
function FacebookLinkCard({ link, bleed }: { link: CardLink; bleed: boolean }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className={bleed ? "border-y border-line2/80" : "mt-3 overflow-hidden rounded-[8px] border border-line2/80"}>
      {picture && <LinkImage src={picture} onError={pictureFailed} />}
      <div className="bg-panel/70 px-4 py-2.5">
        <p className="text-[12px] uppercase tracking-wide text-faint">{link.domain}</p>
        {link.title && <p className="line-clamp-2 text-[15px] font-semibold leading-snug text-ink">{link.title}</p>}
      </div>
    </div>
  )
}

/** A comment as Facebook draws it: the name and text in a grey bubble, "now · Like · Reply" under it. */
function FacebookComment({ author, part, time }: { author: CardAuthor; part: CardPart; time: string | null }) {
  const words = useBarWords()
  return (
    <div className="flex gap-2" data-testid="network-card-comment" data-part-kind={part.kind ?? "thread"}>
      <CardAvatar author={author} size={32} />
      <div className="min-w-0 flex-1">
        <div className="inline-block max-w-full rounded-[18px] bg-panel px-3 py-2">
          <p className="text-[13px] font-semibold text-ink">{author.name}</p>
          <CardText platform="facebook" text={part.content} className="text-[14px] leading-snug" />
        </div>
        <p className="mt-0.5 flex items-center gap-3 px-3 text-[12px] text-faint">
          {time && <span>{time}</span>}
          <span className="font-semibold">{words.like}</span>
          <span className="font-semibold">{words.reply}</span>
          <PartTag kind={part.kind} />
        </p>
      </div>
    </div>
  )
}

/**
 * Facebook: the Page's name, "20h · 🌐", "···" and ✕; the text cut at "See more";
 * the photo grid edge to edge (one video in a 9:16 frame for a reel or story)
 * or the link card; reactions and counts (gallery only); Like · Comment · Share;
 * then later parts and the first comment as comments (catalog `thread_mode` comment).
 */
export function FacebookCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, onOpen, className }: NetworkCardProps) {
  const intl = useIntl()
  const words = useBarWords()
  const times = usePartTimes(post)
  const link = useLinkCard(post)
  const { author, stats, postType } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const vertical = postType?.frame === "vertical"
  const reelMaxWidth = cappedFrameWidth(useCardMediaCap(), 9 / 16)
  const comments = postType?.comments === false ? [] : post.parts.slice(1).filter((part) => part.content.trim())
  const bleed = !hideAuthor
  const media = firstMedia !== undefined ? firstMedia : first.media.length === 0 ? null : vertical ? (
    <div className="mt-3 flex justify-center" data-testid="network-card-media">
      <PreviewMediaItem item={first.media[0]} fit="contain" player style={reelMaxWidth ? { maxWidth: reelMaxWidth } : undefined} className="aspect-[9/16] w-full max-w-72 rounded-xl" />
    </div>
  ) : (
    <CardMedia preset="facebook" media={first.media} bleed={bleed} className={bleed ? undefined : "mt-3"} />
  )
  return (
    <CardRoot platform="facebook" postType={postType?.id} onOpen={onOpen} className={className}>
      <div className={hideAuthor ? undefined : "px-4 pb-3 pt-3.5"}>
        {!hideAuthor && (
          <div className="mb-2.5 flex items-center gap-2.5">
            <CardAvatar author={author} size={40} />
            <div className="min-w-0 flex-1 leading-tight">
              <p className="line-clamp-2 text-[15px] font-semibold text-ink">{author.name}</p>
              <p className="mt-0.5 text-[13px] text-faint">
                <TimeGlobe time={times[0]} />
              </p>
            </div>
            <span aria-hidden className="flex shrink-0 items-center gap-3 text-faint">
              <Ellipsis className="size-5" />
              {/* Hide: only on someone else's post. */}
              {post.follow && <X className="size-5" />}
            </span>
          </div>
        )}
        {firstText !== undefined ? firstText : <CardText platform="facebook" text={first.content} />}
      </div>
      {media}
      {first.media.length === 0 && link && <FacebookLinkCard link={link} bleed={bleed} />}
      {stats && !hideEngagement && (
        <div className="flex items-center gap-1.5 px-4 pb-2 pt-2.5 text-[13px] text-faint">
          <Reactions
            items={[
              [ThumbsUp, "bg-gradient-to-b from-[#18aeff] to-[#0866ff]"],
              [Heart, "bg-gradient-to-b from-[#ff6680] to-[#e61739]"],
            ]}
          />
          {stats.likes !== undefined && <span className="tabular-nums">{intl.formatNumber(stats.likes)}</span>}
          <span className="ml-auto truncate">
            {stats.replies !== undefined && commentsLabel(intl, stats.replies)}
            {stats.reposts !== undefined &&
              ` · ${intl.formatMessage(
                { id: "start.gallery.fb.shares", defaultMessage: "{count, plural, one {# share} other {# shares}}" },
                { count: stats.reposts },
              )}`}
          </span>
        </div>
      )}
      {!hideEngagement && (
        <div aria-hidden className={hideAuthor ? "mt-3 flex border-t border-line2/80 pt-2 text-[13.5px] font-semibold text-faint" : "mx-4 mt-1 flex border-t border-line2/80 py-2 text-[13.5px] font-semibold text-faint"}>
          <BarAction icon={ThumbsUp} label={words.like} />
          <BarAction icon={MessageCircle} label={words.comment} />
          <BarAction icon={Forward} label={words.share} />
        </div>
      )}
      {comments.length > 0 && (
        <div className={hideAuthor ? "mt-2 flex flex-col gap-2.5" : "flex flex-col gap-2.5 border-t border-line2/80 px-4 pb-3.5 pt-3"}>
          {comments.map((part) => {
            const at = post.parts.indexOf(part)
            return <FacebookComment key={at} author={author} part={part} time={times[at]} />
          })}
        </div>
      )}
    </CardRoot>
  )
}
