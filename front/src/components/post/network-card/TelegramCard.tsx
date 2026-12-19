"use client"

import { Eye } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { CardAvatar, CardMedia, CardRoot, CardText, LinkImage, PartTag, compact, useLinkCard, useLinkPicture, usePartTimes } from "./parts"
import type { CardAuthor, CardLink, CardPart, NetworkCardProps, NetworkPost } from "./types"

/** Telegram's accent: the chat's name, a reply's bar, a link preview's bar. */
const ACCENT = "text-[#3390ec] dark:text-[#6ab2f2]"
const ACCENT_BAR = "border-[#3390ec] bg-[#3390ec]/10 dark:border-[#6ab2f2] dark:bg-[#6ab2f2]/10"

/** Telegram's link preview: an accent bar, the site, the title, the picture under them. */
function TelegramLinkPreview({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className={cn("mx-3 mt-1.5 overflow-hidden rounded-[6px] border-l-[3px] px-2 py-1.5", ACCENT_BAR)}>
      <p className={cn("truncate text-[13px] font-semibold", ACCENT)}>{link.domain}</p>
      {link.title && <p className="line-clamp-2 text-[14px] font-semibold leading-snug text-ink">{link.title}</p>}
      {picture && <LinkImage src={picture} onError={pictureFailed} className="mt-1.5 rounded-[6px]" />}
    </div>
  )
}

/** The part a reply answers: its author and its first line, behind an accent bar. */
function ReplyQuote({ author, part }: { author: CardAuthor; part: CardPart }) {
  const intl = useIntl()
  const line = part.content.trim().split("\n")[0]
  const media = intl.formatMessage({ id: "network_card.tg.media", defaultMessage: "Media" })
  return (
    <div data-testid="network-card-reply-quote" className={cn("mx-2 mt-2 rounded-[6px] border-l-[3px] px-2 py-1 text-[13px] leading-snug", ACCENT_BAR)}>
      <p className={cn("truncate font-semibold", ACCENT)}>{author.name}</p>
      <p className="truncate text-ink">{line || media}</p>
    </div>
  )
}

/**
 * One message bubble: the chat's name in its accent, a reply's quote, the album
 * edge to edge, the text, the link preview, then the views and time at its foot.
 */
function TelegramBubble({
  post,
  index,
  time,
  hideAuthor,
  firstText,
  firstMedia,
}: {
  post: NetworkPost
  index: number
  time: string | null
  hideAuthor: boolean
  firstText?: NetworkCardProps["firstText"]
  firstMedia?: NetworkCardProps["firstMedia"]
}) {
  const intl = useIntl()
  const part = post.parts[index]
  const link = useLinkCard(post, index)
  const noPreview = post.settings?.disable_link_preview === true
  const hostText = index === 0 && firstText !== undefined
  const hostMedia = index === 0 && firstMedia !== undefined
  const hasMedia = hostMedia ? firstMedia !== null : part.media.length > 0
  const showLink = !hasMedia && !noPreview && !!link
  const views = index === 0 ? post.stats?.views : undefined
  const named = !hideAuthor || index > 0
  const wide = hasMedia || showLink
  return (
    <div
      data-testid="network-card-part"
      data-part-kind={part.kind ?? "thread"}
      className={cn("min-w-0 max-w-[min(30rem,100%)] overflow-hidden rounded-[14px] bg-panel", wide ? "w-full" : "w-fit")}
    >
      {named && <p className={cn("truncate px-3 pt-2 text-[14px] font-semibold", ACCENT)}>{post.author.name}</p>}
      {index > 0 && <ReplyQuote author={post.author} part={post.parts[index - 1]} />}
      {hostMedia ? firstMedia : <CardMedia preset="telegram" media={part.media} bleed className={named || index > 0 ? "mt-2" : undefined} />}
      {hostText ? <div className="px-3 pt-1.5">{firstText}</div> : <CardText platform="telegram" text={part.content} className="px-3 pt-1.5" />}
      {showLink && <TelegramLinkPreview link={link} />}
      <div className="flex items-center justify-end gap-2 px-3 pb-1.5 pt-1 text-[12px] text-faint">
        <PartTag kind={part.kind} />
        {views !== undefined && (
          <span className="flex items-center gap-1" aria-hidden>
            <Eye className="size-3.5" strokeWidth={1.75} />
            <span className="tabular-nums">{compact(intl, views)}</span>
          </span>
        )}
        {time && <span>{time}</span>}
      </div>
    </div>
  )
}

/**
 * Telegram: the channel's (or group's) messages as bubbles — the chat's avatar
 * beside them and its name in Telegram's blue on top, the album edge to edge
 * above the caption, the link preview behind its bar (none when the post turns
 * it off), the views and time at each bubble's foot; later parts and the first
 * comment as replies quoting the part before.
 */
export function TelegramCard({ post, hideAuthor = false, firstText, firstMedia, onOpen, className }: NetworkCardProps) {
  const times = usePartTimes(post)
  return (
    <CardRoot platform="telegram" onOpen={onOpen} className={className}>
      <div className={cn("flex items-end gap-2", !hideAuthor && "px-4 pb-4 pt-3.5")}>
        {!hideAuthor && <CardAvatar author={post.author} size={36} />}
        <div className="flex min-w-0 flex-1 flex-col gap-1.5">
          {post.parts.map((_, index) => (
            <TelegramBubble
              key={index}
              post={post}
              index={index}
              time={times[index]}
              hideAuthor={hideAuthor}
              firstText={firstText}
              firstMedia={firstMedia}
            />
          ))}
        </div>
      </div>
    </CardRoot>
  )
}
