"use client"

import { Ellipsis, Heart, MessageCircle, Repeat2, Send } from "lucide-react"
import { useIntl } from "react-intl"
import { LinkImage, useLinkPicture, PartTag, Stat, Verified, compact } from "./parts"
import { RailThread, type RailLook } from "./RailThread"
import type { CardAuthor, CardLink, CardPart, CardStats, NetworkCardProps } from "./types"

/** The username (no @), badge, time and "···". */
function ThreadsNameLine({ author, time, kind }: { author: CardAuthor; time: string | null; kind: CardPart["kind"] }) {
  return (
    <div className="flex min-w-0 items-center gap-1.5 text-[15px] leading-5">
      <span className="min-w-[3.5rem] truncate font-semibold text-ink">{author.handle || author.name}</span>
      <Verified type={author.verified} />
      {time && <span className="shrink-0 text-faint">{time}</span>}
      <PartTag kind={kind} />
      <Ellipsis aria-hidden className="ml-auto size-[18px] shrink-0 text-ink" />
    </div>
  )
}

/** Like · reply · repost · share, each with its count where there is one. */
function ThreadsActions({ stats }: { stats: CardStats | null }) {
  const intl = useIntl()
  return (
    <div aria-hidden className="-ml-0.5 flex items-center gap-4 text-[13px] text-ink/80">
      <Stat icon={Heart} value={compact(intl, stats?.likes)} />
      <Stat icon={MessageCircle} value={compact(intl, stats?.replies)} />
      <Stat icon={Repeat2} value={compact(intl, stats?.reposts)} />
      <Stat icon={Send} value={compact(intl, stats?.shares)} />
    </div>
  )
}

/** Threads' link preview: the picture, then the domain and the title in one bordered box. */
function ThreadsLinkCard({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className="mt-3 overflow-hidden rounded-[12px] border border-line2/80">
      {picture && <LinkImage src={picture} onError={pictureFailed} />}
      <div className="px-3 py-2.5">
        <p className="text-[12px] text-faint">{link.domain}</p>
        {link.title && <p className="line-clamp-2 text-[14px] font-semibold leading-snug text-ink">{link.title}</p>}
      </div>
    </div>
  )
}

const THREADS_LOOK: RailLook = {
  platform: "threads",
  avatar: 36,
  preset: "threads",
  nameLine: (author, time, kind) => <ThreadsNameLine author={author} time={time} kind={kind} />,
  actions: (stats) => <ThreadsActions stats={stats} />,
  linkCard: (link) => <ThreadsLinkCard link={link} />,
}

/** Threads: avatar column, username and time, the text, a strip of media or a link preview, the action row; a thread joined by its line. */
export function ThreadsCard(props: NetworkCardProps) {
  return <RailThread props={props} look={THREADS_LOOK} />
}
