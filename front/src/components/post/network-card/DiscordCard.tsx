"use client"

import { useIntl } from "react-intl"
import { LogoMark } from "@/components/Logo"
import { cn } from "@/lib/utils"
import { CardMedia, CardRoot, CardText, LinkImage, PartTag, useLinkCard, useLinkPicture, usePartTimes } from "./parts"
import type { CardLink, CardPart, NetworkCardProps, NetworkPost } from "./types"

const LINK = "text-[#006ce7] dark:text-[#00a8fc]"
/** The bot that posts on every server (the Discord application's own name). */
const BOT = "Postory"

/** Discord's embed of a link: the site, its title in link blue, the picture under them. */
function DiscordEmbed({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className="mt-1.5 w-full max-w-[27rem] rounded-[4px] border-l-4 border-line2 bg-panel px-3 py-2.5">
      <p className="truncate text-[12px] text-dim">{link.domain}</p>
      {link.title && <p className={cn("mt-1 line-clamp-2 text-[14px] font-semibold leading-snug", LINK)}>{link.title}</p>}
      {picture && <LinkImage src={picture} onError={pictureFailed} className="mt-2 rounded-[4px]" />}
    </div>
  )
}

/** The message a reply answers: the line that bends down to it, its author and its first line. */
function ReplyLine({ part }: { part: CardPart }) {
  const intl = useIntl()
  const line = part.content.trim().split("\n")[0]
  return (
    <div data-testid="network-card-reply-quote" className="mb-1 flex min-w-0 items-center gap-1.5 pl-[18px] text-[13px] leading-none text-dim">
      <span aria-hidden className="h-2 w-6 shrink-0 translate-y-1 rounded-tl-[6px] border-l-2 border-t-2 border-line2" />
      <span className="shrink-0 font-medium">{BOT}</span>
      <span className="truncate py-0.5">{line || intl.formatMessage({ id: "network_card.tg.media", defaultMessage: "Media" })}</span>
    </div>
  )
}

function DiscordMessage({ post, index, time, hideAuthor, firstText, firstMedia }: {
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
  const hostText = index === 0 && firstText !== undefined
  const hostMedia = index === 0 && firstMedia !== undefined
  const hasMedia = hostMedia ? firstMedia !== null : part.media.length > 0
  const named = !hideAuthor || index > 0
  return (
    <div data-testid="network-card-part" data-part-kind={part.kind ?? "thread"} className="min-w-0">
      {index > 0 && <ReplyLine part={post.parts[index - 1]} />}
      <div className="flex min-w-0 gap-3">
        {named && (
          <span aria-hidden className="mt-0.5 grid size-10 shrink-0 place-items-center rounded-full bg-spot">
            <LogoMark className="h-5 w-3.5 bg-spot-ink" />
          </span>
        )}
        <div className="min-w-0 flex-1">
          {named && (
            <p className="flex min-w-0 items-center gap-1.5 text-[15px] leading-snug">
              <span className="truncate font-semibold">{BOT}</span>
              <span className="shrink-0 rounded-[4px] bg-[#5865F2] px-1 py-px text-[10px] font-semibold uppercase leading-[1.35] text-white">
                {intl.formatMessage({ id: "network_card.discord.app", defaultMessage: "App" })}
              </span>
              {time && <span className="shrink-0 text-[12px] text-faint">{time}</span>}
              <PartTag kind={part.kind} />
            </p>
          )}
          {hostText ? firstText : <CardText platform="discord" text={part.content} />}
          {hostMedia ? firstMedia : <CardMedia preset="discord" media={part.media} className="mt-1.5" />}
          {!hasMedia && post.settings?.disable_link_preview !== true && link && <DiscordEmbed link={link} />}
        </div>
      </div>
    </div>
  )
}

/**
 * Discord: messages of Postory's bot in the server's channel (its name on top once
 * picked), as every member sees them: the bot's mark, its "App" tag, the text, the
 * files, the link's embed (none when the post turns it off); a thread's later parts
 * and the first comment as replies to the message before.
 */
export function DiscordCard({ post, hideAuthor = false, firstText, firstMedia, onOpen, className }: NetworkCardProps) {
  const times = usePartTimes(post)
  return (
    <CardRoot platform="discord" onOpen={onOpen} className={className}>
      <div className={cn("flex flex-col gap-4", !hideAuthor && "px-4 pb-4 pt-3.5")}>
        {!hideAuthor && (
          <p className="truncate text-[13px] font-medium text-dim">
            {post.author.name}
            {post.choiceLabel && <span data-testid="network-card-channel"> · {post.choiceLabel}</span>}
          </p>
        )}
        {post.parts.map((_, index) => (
          <DiscordMessage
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
    </CardRoot>
  )
}
