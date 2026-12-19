"use client"

import type { ReactNode } from "react"
import type { MediaPresetId } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"
import { CardAvatar, CardMedia, CardRoot, CardText, usePartTimes, useLinkCard } from "./parts"
import type { CardAuthor, CardLink, CardPart, CardStats, NetworkCardProps } from "./types"

/** What makes a thread-shaped network's card its own (X, Threads, Bluesky). */
export interface RailLook {
  platform: "x" | "threads" | "bluesky" | "mastodon"
  /** The avatar column's width, px. */
  avatar: number
  /** The avatar's own shape where it is no circle (Mastodon's rounded square). */
  avatarClassName?: string
  preset: MediaPresetId
  /** A hairline around the media (X). */
  borderedMedia?: boolean
  nameLine: (author: CardAuthor, time: string | null, kind: CardPart["kind"]) => ReactNode
  actions: (stats: CardStats | null) => ReactNode
  linkCard: (link: CardLink) => ReactNode
  /** Holds a part's text, media and link card (Mastodon's content warning folds them). */
  wrap?: (content: ReactNode, index: number) => ReactNode
}

/** The host card's avatar (36px) and its gap: a thread's rail starts under it. */
const HOST_AVATAR = 36

function PartLink({ props, index, look }: { props: NetworkCardProps; index: number; look: RailLook }) {
  const link = useLinkCard(props.post, index)
  return link ? <>{look.linkCard(link)}</> : null
}

/**
 * A post and its thread the way X, Threads and Bluesky show them: an avatar
 * column joined part to part by the rail, the name line, the text, the media or
 * the link card, the action row under each part; the finisher and the first
 * comment are replies in the same chain with a quiet tag.
 */
export function RailThread({ props, look }: { props: NetworkCardProps; look: RailLook }) {
  const { post, hideAuthor = false, firstText, firstMedia, onOpen, className } = props
  const times = usePartTimes(post)
  const parts = post.parts
  const single = parts.length === 1
  // In a host card, its header avatar heads the rail: the column lines up under it.
  const avatar = hideAuthor ? HOST_AVATAR : look.avatar

  const body = (part: CardPart, index: number) => {
    const bare = hideAuthor && index === 0
    const media = index === 0 && firstMedia !== undefined ? firstMedia : (
      <CardMedia preset={look.preset} media={part.media} bordered={look.borderedMedia} className="mt-3" />
    )
    const content = (
      <>
        {index === 0 && firstText !== undefined ? firstText : <CardText platform={look.platform} text={part.content} className={bare ? undefined : "mt-0.5"} />}
        {media}
        {part.media.length === 0 && <PartLink props={props} index={index} look={look} />}
      </>
    )
    return (
      <>
        {!bare && look.nameLine(post.author, times[index], part.kind)}
        {look.wrap ? look.wrap(content, index) : content}
        {!props.hideEngagement && <div className="mt-3">{look.actions(index === 0 ? post.stats ?? null : null)}</div>}
      </>
    )
  }

  if (hideAuthor && single) {
    return (
      <CardRoot platform={look.platform} onOpen={onOpen} className={className}>
        <div className="@container/post">{body(parts[0], 0)}</div>
      </CardRoot>
    )
  }

  return (
    <CardRoot
      platform={look.platform}
      onOpen={onOpen}
      className={cn(hideAuthor ? "-ml-12" : "px-4 pb-1 pt-3.5", className)}
    >
      {parts.map((part, index) => {
        const last = index === parts.length - 1
        const bare = hideAuthor && index === 0
        return (
          <div key={index} className="flex gap-3" data-part-kind={part.kind ?? "thread"} data-testid="network-card-part">
            <div className="flex shrink-0 flex-col items-center" style={{ width: avatar }}>
              {!bare && <CardAvatar author={post.author} size={avatar} className={look.avatarClassName} />}
              {!last && <span aria-hidden data-testid="network-card-rail" className={cn("w-0.5 flex-1 rounded-full bg-line2", !bare && "mt-1")} />}
            </div>
            <div className={cn("@container/post min-w-0 flex-1", last ? "pb-2" : "pb-4")}>{body(part, index)}</div>
          </div>
        )
      })}
    </CardRoot>
  )
}
