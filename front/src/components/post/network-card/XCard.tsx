"use client"

import { BarChart3, Bookmark, Ellipsis, Heart, MessageCircle, Repeat2, Share } from "lucide-react"
import { useIntl } from "react-intl"
import { LinkImage, useLinkPicture, PartTag, Stat, Verified, compact } from "./parts"
import { RailThread, type RailLook } from "./RailThread"
import type { CardAuthor, CardLink, CardPart, CardStats, NetworkCardProps } from "./types"

/** Name, badge, @handle · time and "···" on one line; the handle gives way first. */
function XNameLine({ author, time, kind }: { author: CardAuthor; time: string | null; kind: CardPart["kind"] }) {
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
      <Ellipsis aria-hidden className="ml-auto size-[18px] shrink-0 text-faint" />
    </div>
  )
}

/** Reply · repost · like · views, then bookmark and share where the column has room. */
function XActions({ stats }: { stats: CardStats | null }) {
  const intl = useIntl()
  return (
    <div aria-hidden className="-ml-0.5 flex items-center justify-between text-[13px] text-faint">
      <Stat icon={MessageCircle} value={compact(intl, stats?.replies)} />
      <Stat icon={Repeat2} value={compact(intl, stats?.reposts)} />
      <Stat icon={Heart} value={compact(intl, stats?.likes)} />
      <Stat icon={BarChart3} value={compact(intl, stats?.views)} />
      <span className="hidden items-center gap-2.5 @[17rem]/post:flex">
        <Stat icon={Bookmark} />
        <Stat icon={Share} />
      </span>
    </div>
  )
}

/** X's link card: the page's picture with its title on a dark label, "From <domain>" under it; no picture, a bordered row. */
function XLinkCard({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  const intl = useIntl()
  const from = intl.formatMessage({ id: "network_card.x.from", defaultMessage: "From {domain}" }, { domain: link.domain })
  if (!picture) {
    return (
      <div data-testid="network-card-link" className="mt-3 overflow-hidden rounded-[16px] border border-line2/80 px-3 py-2.5">
        <p className="text-[13px] text-faint">{link.domain}</p>
        {link.title && <p className="line-clamp-2 text-[14px] leading-snug text-ink">{link.title}</p>}
      </div>
    )
  }
  return (
    <div data-testid="network-card-link" className="mt-3">
      <div className="relative overflow-hidden rounded-[16px] border border-line2/70">
        <LinkImage src={picture} onError={pictureFailed} />
        {link.title && (
          <span className="absolute bottom-2.5 left-2.5 max-w-[calc(100%-1.25rem)] truncate rounded-[4px] bg-black/70 px-1.5 py-0.5 text-[12.5px] text-white">
            {link.title}
          </span>
        )}
      </div>
      <p className="mt-1 text-[13px] text-faint">{from}</p>
    </div>
  )
}

const X_LOOK: RailLook = {
  platform: "x",
  avatar: 40,
  preset: "x",
  borderedMedia: true,
  nameLine: (author, time, kind) => <XNameLine author={author} time={time} kind={kind} />,
  actions: (stats) => <XActions stats={stats} />,
  linkCard: (link) => <XLinkCard link={link} />,
}

/** X: avatar column, name line, text with blue entities cut at "Show more", media or link card, the action row; a thread joined by its line. */
export function XCard(props: NetworkCardProps) {
  return <RailThread props={props} look={X_LOOK} />
}
