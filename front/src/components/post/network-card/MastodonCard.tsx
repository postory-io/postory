"use client"

import { useState, type ReactNode } from "react"
import { Bookmark, Ellipsis, Globe, Lock, LockOpen, Repeat2, Reply, Star, type LucideIcon } from "lucide-react"
import { useIntl } from "react-intl"
import { LinkImage, PartTag, Stat, compact, useLinkPicture } from "./parts"
import { RailThread, type RailLook } from "./RailThread"
import type { CardAuthor, CardLink, CardPart, CardStats, NetworkCardProps } from "./types"

/** Who sees a toot (`MastodonSettings.visibility`): its mark beside the time. */
const VISIBILITY: Record<string, LucideIcon> = { public: Globe, unlisted: LockOpen, private: Lock }

/** Display name with the time and who sees it at the right; @user@server under it. */
function MastodonNameLine({ author, time, kind, visibility: Mark }: { author: CardAuthor; time: string | null; kind: CardPart["kind"]; visibility: LucideIcon }) {
  return (
    <div className="mb-1 min-w-0 leading-5">
      <div className="flex min-w-0 items-center gap-1.5 text-[15px]">
        <span className="min-w-0 truncate font-bold text-ink">{author.name}</span>
        <PartTag kind={kind} />
        <span className="ml-auto flex shrink-0 items-center gap-1 text-[14px] text-faint">
          <Mark aria-hidden className="size-3.5" strokeWidth={1.75} />
          {time}
        </span>
      </div>
      {author.handle && <p className="ltr-run truncate text-[14px] text-faint">@{author.handle}</p>}
    </div>
  )
}

/** Reply · boost · favourite with their counts, bookmark, "···". */
function MastodonActions({ stats }: { stats: CardStats | null }) {
  const intl = useIntl()
  return (
    <div aria-hidden className="-ml-0.5 flex items-center justify-between pr-2 text-[13px] text-faint">
      <Stat icon={Reply} value={compact(intl, stats?.replies)} />
      <Stat icon={Repeat2} value={compact(intl, stats?.reposts)} />
      <Stat icon={Star} value={compact(intl, stats?.likes)} />
      <Stat icon={Bookmark} />
      <Stat icon={Ellipsis} />
    </div>
  )
}

/** Mastodon's link card: the picture, then the domain, the title, in a bordered box. */
function MastodonLinkCard({ link }: { link: CardLink }) {
  const [picture, pictureFailed] = useLinkPicture(link)
  return (
    <div data-testid="network-card-link" className="mt-3 overflow-hidden rounded-[8px] border border-line2/80">
      {picture && <LinkImage src={picture} onError={pictureFailed} />}
      <div className="px-3 py-2.5">
        <p className="truncate text-[13px] text-faint">{link.domain}</p>
        {link.title && <p className="line-clamp-2 text-[15px] font-semibold leading-snug text-ink">{link.title}</p>}
      </div>
    </div>
  )
}

/**
 * The content warning over a part (`spoiler_text`, on every part): its words in a
 * box with "Show more"; the text and media stay folded until it opens.
 */
function ContentWarning({ text, children }: { text: string; children: ReactNode }) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  return (
    <>
      <div data-testid="network-card-content-warning" className="mt-0.5 flex items-start gap-3 rounded-[8px] border border-line2/80 px-3 py-2">
        <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[15px] leading-[1.4] text-ink">{text}</p>
        <button
          type="button"
          aria-expanded={open}
          onClick={(e) => {
            e.stopPropagation()
            setOpen((was) => !was)
          }}
          className="shrink-0 cursor-pointer rounded-[4px] border-none bg-transparent px-1 text-[13px] font-semibold text-[#6364ff] hover:underline dark:text-[#8c8dff]"
        >
          {open
            ? intl.formatMessage({ id: "network_card.cw.show_less", defaultMessage: "Show less" })
            : intl.formatMessage({ id: "network_card.cw.show_more", defaultMessage: "Show more" })}
        </button>
      </div>
      {open && <div className="mt-2">{children}</div>}
    </>
  )
}

/**
 * Mastodon: a rounded-square avatar, the display name with who sees it and the
 * time, @user@server under it; the text (or its content warning, folded), the
 * media in a 16:9 box or the link card; reply, boost and favourite with their
 * counts. A thread is a reply chain joined by its line.
 */
export function MastodonCard(props: NetworkCardProps) {
  const settings = props.post.settings ?? {}
  const warning = typeof settings.spoiler_text === "string" ? settings.spoiler_text.trim() : ""
  const visibility = VISIBILITY[String(settings.visibility ?? "public")] ?? Globe
  const look: RailLook = {
    platform: "mastodon",
    avatar: 46,
    avatarClassName: "rounded-[8px]",
    preset: "mastodon",
    nameLine: (author, time, kind) => <MastodonNameLine author={author} time={time} kind={kind} visibility={visibility} />,
    actions: (stats) => <MastodonActions stats={stats} />,
    linkCard: (link) => <MastodonLinkCard link={link} />,
    wrap: warning ? (content) => <ContentWarning text={warning}>{content}</ContentWarning> : undefined,
  }
  return <RailThread props={props} look={look} />
}
