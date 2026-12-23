"use client"

import { Earth, Ellipsis, Heart, MessageSquare, Repeat2 } from "lucide-react"
import { useIntl } from "react-intl"
import { LinkImage, useLinkPicture, PartTag, Stat, Verified, compact } from "./parts"
import { RailThread, type RailLook } from "./RailThread"
import type { CardAuthor, CardLink, CardPart, CardStats, NetworkCardProps } from "./types"

/** Display name, @handle · time on one line; the handle gives way first. */
function BlueskyNameLine({ author, time, kind }: { author: CardAuthor; time: string | null; kind: CardPart["kind"] }) {
  return (
    <div className="flex min-w-0 items-center gap-1 text-[15px] leading-5">
      <span className="min-w-[2.5rem] max-w-[70%] truncate font-bold text-ink">{author.name}</span>
      <Verified type={author.verified} />
      {author.handle && <span className="ltr-run min-w-0 shrink-[100] truncate text-faint">@{author.handle}</span>}
      {time && (
        <>
          <span aria-hidden className="shrink-0 text-faint">·</span>
          <span className="shrink-0 text-faint">{time}</span>
        </>
      )}
      <PartTag kind={kind} />
    </div>
  )
}

/** Reply · repost · like · "···". */
function BlueskyActions({ stats }: { stats: CardStats | null }) {
  const intl = useIntl()
  return (
    <div aria-hidden className="-ml-0.5 flex items-center justify-between pr-6 text-[13px] text-faint">
      <Stat icon={MessageSquare} value={compact(intl, stats?.replies)} />
      <Stat icon={Repeat2} value={compact(intl, stats?.reposts)} />
      <Stat icon={Heart} value={compact(intl, stats?.likes)} />
      <Stat icon={Ellipsis} />
    </div>
  )
}

/** Bluesky's link embed: the picture, the title, then the domain with its globe under a hairline. */
function BlueskyLinkCard({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className="mt-3 overflow-hidden rounded-[12px] border border-line2/80">
      {picture && <LinkImage src={picture} onError={pictureFailed} />}
      {link.title && <p className="line-clamp-2 px-3 pt-2.5 text-[14px] font-semibold leading-snug text-ink">{link.title}</p>}
      <p className="mx-3 mt-2 flex items-center gap-1 border-t border-line2/70 py-2 text-[12px] text-faint">
        <Earth aria-hidden className="size-3" />
        {link.domain}
      </p>
    </div>
  )
}

const BLUESKY_LOOK: RailLook = {
  platform: "bluesky",
  avatar: 40,
  preset: "bluesky",
  nameLine: (author, time, kind) => <BlueskyNameLine author={author} time={time} kind={kind} />,
  actions: (stats) => <BlueskyActions stats={stats} />,
  linkCard: (link) => <BlueskyLinkCard link={link} />,
}

/** Bluesky: avatar column, display name and @handle, the text, media or the link embed, the action row; a thread joined by its line. */
export function BlueskyCard(props: NetworkCardProps) {
  return <RailThread props={props} look={BLUESKY_LOOK} />
}
