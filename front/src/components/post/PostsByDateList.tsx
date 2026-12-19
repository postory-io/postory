"use client"

import { useMemo } from "react"
import { useIntl, type IntlShape } from "react-intl"

import { PostMasonry } from "@/components/post/PostMasonry"
import {
  dateToStr,
  dateSubLabel,
  todayDateStr,
  shiftDateStr,
  parseDateStr,
} from "@/components/calendar/upcomingHelpers"
import type { Post } from "@/types/post"

interface PostsByDateListProps {
  posts: Post[]
  /** Per-post renderer: a card, or a compact row. */
  renderItem: (post: Post) => React.ReactNode
  /** The instant a post is grouped and sorted by: when it was added, unless given
   *  (Published: when it went out; All: its event date). */
  dateOf?: (post: Post) => string
  /** One line per post (the Compact density) instead of the cards' masonry. */
  compact?: boolean
}

interface PostDateSectionProps {
  label: React.ReactNode
  sub: string | null
  /** How many posts; none named without it. */
  count?: number
  children?: React.ReactNode
}

/** A day's heading over what it holds: the posts list's days and the Studio Plan's. */
export function PostDateSection({ label, sub, count, children, ...rest }: PostDateSectionProps & Omit<React.ComponentProps<"section">, "children">) {
  return (
    <section data-testid="posts-date-group" {...rest}>
      <div className="mb-3 flex items-baseline gap-3 border-b border-line2 pb-2">
        <h2 className="font-display text-base font-title tracking-[-0.03em] text-ink">{label}</h2>
        {sub && <span className="text-[11px] text-faint">{sub}</span>}
        {count !== undefined && (
          <span className="ml-auto text-[11px] tabular-nums text-faint">{String(count).padStart(2, "0")}</span>
        )}
      </div>
      {children}
    </section>
  )
}

/**
 * The compact rows stacked in one bordered box, a hairline between. The end rows
 * take the box's inner corners, so a row's inset outline (highlight, focus) follows
 * them instead of being cut off.
 */
export function PostRowBox({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex flex-col divide-y divide-line2 overflow-hidden rounded-lg border border-line2 *:first:rounded-t-[9px] [&>div:last-of-type]:rounded-b-[9px]">
      {children}
    </div>
  )
}

/**
 * One day of the posts list, the same in every tab: its label ("Today",
 * "3 Jul"), the weekday and date, how many posts, then the posts — the cards'
 * masonry, or the compact rows stacked in one bordered box.
 */
export function PostDateGroup<T extends { id: string }>({
  label,
  sub,
  items,
  renderItem,
  compact = false,
}: Omit<PostDateSectionProps, "count" | "children"> & {
  items: T[]
  renderItem: (item: T) => React.ReactNode
  compact?: boolean
}) {
  return (
    <PostDateSection label={label} sub={sub} count={items.length}>
      {compact ? (
        <PostRowBox>{items.map(renderItem)}</PostRowBox>
      ) : (
        <PostMasonry items={items} renderItem={renderItem} />
      )}
    </PostDateSection>
  )
}

const ADDED_AT = (post: Post) => post.createdAt

interface DateGroup {
  key: string
  label: string
  /** Weekday + full date, e.g. "Thursday, July 3". */
  sub: string
  /** Sort weight: milliseconds at start of the day. */
  sortAt: number
  posts: Post[]
}

/**
 * "Today" / "Yesterday", else a day-month label like "3 Jul", or "3 Jul, 2025"
 * when the date is not in the current year — in the app locale. Local to this
 * view; the calendar / Scheduled tab use the shared weekday `dateLabel`.
 */
export function postsDateLabel(s: string, intl: IntlShape): string {
  const today = todayDateStr()
  if (s === today) return intl.formatMessage({ id: "calendar.period.today", defaultMessage: "Today" })
  if (s === shiftDateStr(today, -1)) {
    return intl.formatMessage({ id: "calendar.period.yesterday", defaultMessage: "Yesterday" })
  }
  return dayMonthLabel(s, intl)
}

/** The day itself, never "Today": "3 Jul" ("3 Jul, 2025" outside this year). */
export function dayMonthLabel(s: string, intl: IntlShape): string {
  const d = parseDateStr(s)
  const thisYear = d.getFullYear() === new Date().getFullYear()
  if (intl.locale === "en") {
    // This view reads day-first ("3 Jul"), with en-US's short month ("Sep", never
    // en-GB's "Sept"); en's own Intl order is "Jul 3".
    const month = new Intl.DateTimeFormat("en-US", { month: "short" }).format(d)
    return thisYear ? `${d.getDate()} ${month}` : `${d.getDate()} ${month}, ${d.getFullYear()}`
  }
  return new Intl.DateTimeFormat(intl.locale, {
    day: "numeric",
    month: "short",
    ...(thisYear ? {} : { year: "numeric" }),
  }).format(d)
}

/**
 * The posts list, always grouped by day (`PostDateGroup`): by the day a post
 * was added (`createdAt`, or `dateOf`). Newest day first; within a day, newest
 * post first.
 */
export function PostsByDateList({ posts, renderItem, dateOf = ADDED_AT, compact = false }: PostsByDateListProps) {
  const intl = useIntl()
  const groups = useMemo<DateGroup[]>(() => {
    const byKey = new Map<string, DateGroup>()

    for (const post of posts) {
      const at = new Date(dateOf(post))
      const dayStr = dateToStr(at)
      let group = byKey.get(dayStr)
      if (!group) {
        group = {
          key: dayStr,
          label: postsDateLabel(dayStr, intl),
          sub: dateSubLabel(dayStr, intl),
          sortAt: parseDateStr(dayStr).getTime(),
          posts: [],
        }
        byKey.set(dayStr, group)
      }
      group.posts.push(post)
    }

    const result = Array.from(byKey.values())
    // Within a day, newest post first.
    for (const group of result) {
      group.posts.sort(
        (a, b) => new Date(dateOf(b)).getTime() - new Date(dateOf(a)).getTime(),
      )
    }
    // Newest day first.
    return result.sort((a, b) => b.sortAt - a.sortAt)
  }, [posts, intl, dateOf])

  return (
    <div className={compact ? "space-y-6" : "space-y-8"}>
      {groups.map((group) => (
        <PostDateGroup
          key={group.key}
          label={group.label}
          sub={group.sub}
          items={group.posts}
          renderItem={renderItem}
          compact={compact}
        />
      ))}
    </div>
  )
}
