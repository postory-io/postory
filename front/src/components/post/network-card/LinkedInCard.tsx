"use client"

import { HandHeart, Lightbulb, MessageSquareText, PartyPopper, Plus, Repeat2, Send, ThumbsUp } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { BarAction, Reactions, commentsLabel, useBarWords } from "./feedBits"
import { CardAvatar, CardMedia, CardRoot, CardText, LinkImage, PartTag, useLinkPicture, TimeGlobe, usePartTimes, useLinkCard } from "./parts"
import type { CardAuthor, CardLink, CardPart, NetworkCardProps } from "./types"

/** LinkedIn sets its feed in the system's own face, the body at 14px on 20px lines. */
const LINKEDIN_FACE = "font-[-apple-system,system-ui,BlinkMacSystemFont,'Segoe_UI',Roboto,'Helvetica_Neue',Arial,sans-serif]"
const LINKEDIN_BODY = "text-[14px] leading-5"

/** LinkedIn's article card: the picture, then the title and domain on a quiet strip. */
function LinkedInLinkCard({ link, bleed }: { link: CardLink; bleed: boolean }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className={bleed ? "mt-1 border-y border-line2/80" : "mt-3 overflow-hidden rounded-[8px] border border-line2/80"}>
      {picture && <LinkImage src={picture} onError={pictureFailed} />}
      <div className="bg-panel/70 px-4 py-2.5">
        {link.title && <p className="line-clamp-2 text-[14px] font-semibold leading-snug text-ink">{link.title}</p>}
        <p className="mt-0.5 text-[12px] text-faint">{link.domain}</p>
      </div>
    </div>
  )
}

/** A comment under a LinkedIn post: avatar, name and headline, the text, then "Like · Reply". */
function LinkedInComment({ author, part, time }: { author: CardAuthor; part: CardPart; time: string | null }) {
  const words = useBarWords()
  return (
    <div className="flex gap-2" data-testid="network-card-comment" data-part-kind={part.kind ?? "thread"}>
      <CardAvatar author={author} size={32} square={author.brand} />
      <div className="min-w-0 flex-1">
        <div className="rounded-[8px] bg-panel/70 px-3 py-2">
          <p className="flex items-center gap-1.5 text-[13px]">
            <span className="truncate font-semibold text-ink">{author.name}</span>
            <PartTag kind={part.kind} />
            {time && <span className="ml-auto shrink-0 text-[12px] text-faint">{time}</span>}
          </p>
          {author.headline && <p className="truncate text-[12px] text-faint">{author.headline}</p>}
          <CardText platform="linkedin" text={part.content} className={`mt-1.5 ${LINKEDIN_BODY}`} />
        </div>
        <p className="mt-1 flex gap-3 px-3 text-[12px] font-semibold text-faint">
          <span>{words.like}</span>
          <span>{words.reply}</span>
        </p>
      </div>
    </div>
  )
}

/**
 * LinkedIn: the name, "2,871 followers" (else the headline, else no line), "now • 🌐",
 * "+ Follow" only on someone else's post; the text cut at "…more"; the picture
 * edge to edge or the article card; the reactions and "4 comments · 8 reposts";
 * Like · Comment · Repost · Send. LinkedIn posts one part, no thread (catalog
 * `thread_mode` none): a comment part shows as a comment.
 */
export function LinkedInCard({ post, hideAuthor = false, hideEngagement = false, firstText, firstMedia, onOpen, className }: NetworkCardProps) {
  const intl = useIntl()
  const words = useBarWords()
  const times = usePartTimes(post)
  const link = useLinkCard(post)
  const { author, stats } = post
  const first = post.parts[0] ?? { content: "", media: [] }
  const comments = post.parts.slice(1).filter((part) => part.kind === "comment" || part.kind === "finisher")
  const bleed = !hideAuthor
  const subline =
    typeof author.followers === "number"
      ? intl.formatMessage(
          { id: "network_card.li.followers", defaultMessage: "{count, plural, one {# follower} other {# followers}}" },
          { count: author.followers },
        )
      : author.headline
  return (
    <CardRoot platform="linkedin" onOpen={onOpen} className={cn(LINKEDIN_FACE, className)}>
      <div className={hideAuthor ? undefined : "px-4 pb-2.5 pt-3.5"}>
        {!hideAuthor && (
          <div className="mb-2.5 flex items-start gap-2.5">
            <CardAvatar author={author} size={48} square={author.brand} />
            <div className="min-w-0 flex-1 leading-tight">
              <p className="truncate text-[14px] font-semibold text-ink">{author.name}</p>
              {subline && <p className="mt-0.5 truncate text-[12px] text-faint">{subline}</p>}
              <p className="mt-0.5 text-[12px] text-faint">
                <TimeGlobe time={times[0]} separator="•" />
              </p>
            </div>
            {post.follow && (
              <span aria-hidden className="flex shrink-0 items-center gap-0.5 text-[14px] font-semibold text-[#0a66c2] dark:text-[#71b7fb]">
                <Plus className="size-4" strokeWidth={2.5} />
                {intl.formatMessage({ id: "start.gallery.li.follow", defaultMessage: "Follow" })}
              </span>
            )}
          </div>
        )}
        {/* In a host card its header names the author; LinkedIn's time line stays under it. */}
        {hideAuthor && firstText === undefined && times[0] && (
          <p className="mb-2 text-[12px] text-faint">
            <TimeGlobe time={times[0]} separator="•" />
          </p>
        )}
        {firstText !== undefined ? firstText : <CardText platform="linkedin" text={first.content} className={LINKEDIN_BODY} />}
      </div>
      {firstMedia !== undefined ? firstMedia : <CardMedia preset="linkedin" media={first.media} bleed={bleed} className={bleed ? undefined : "mt-3"} />}
      {first.media.length === 0 && link && <LinkedInLinkCard link={link} bleed={bleed} />}
      {stats && !hideEngagement && (
        <div className={hideAuthor ? "flex items-center gap-1.5 pt-2.5 text-[12px] text-faint" : "flex items-center gap-1.5 px-4 pb-2 pt-2.5 text-[12px] text-faint"}>
          <Reactions
            large
            items={[
              [ThumbsUp, "bg-[#378fe9]"],
              [PartyPopper, "bg-[#6dae4f]"],
              [HandHeart, "bg-[#df704d]"],
              [Lightbulb, "bg-[#f5bb5c]"],
            ]}
          />
          {stats.likes !== undefined && <span className="tabular-nums">{intl.formatNumber(stats.likes)}</span>}
          <span className="ml-auto truncate">
            {stats.replies !== undefined && commentsLabel(intl, stats.replies)}
            {stats.reposts !== undefined &&
              ` · ${intl.formatMessage(
                { id: "start.gallery.li.reposts", defaultMessage: "{count, plural, one {# repost} other {# reposts}}" },
                { count: stats.reposts },
              )}`}
          </span>
        </div>
      )}
      {!hideEngagement && (
        <div aria-hidden className={hideAuthor ? "mt-3 flex border-t border-line2/80 pt-2 font-semibold text-faint" : "mx-3 mt-1 flex border-t border-line2/80 py-2 font-semibold text-faint"}>
          <BarAction stacked icon={ThumbsUp} label={words.like} />
          <BarAction stacked icon={MessageSquareText} label={words.comment} />
          <BarAction stacked icon={Repeat2} label={words.repost} />
          <BarAction stacked icon={Send} label={words.send} />
        </div>
      )}
      {comments.length > 0 && (
        <div className={hideAuthor ? "mt-2 flex flex-col gap-3" : "flex flex-col gap-3 px-4 pb-3.5 pt-1"}>
          {comments.map((part) => (
            <LinkedInComment key={post.parts.indexOf(part)} author={author} part={part} time={times[post.parts.indexOf(part)]} />
          ))}
        </div>
      )}
    </CardRoot>
  )
}
