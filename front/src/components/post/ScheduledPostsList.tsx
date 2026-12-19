"use client"

import { useMemo } from "react"
import { useIntl } from "react-intl"

import { directFailureRows } from "@/components/post/directFailureRows"
import { PostCard, type PostCardVocabulary } from "@/components/post/PostCard"
import { PostDateGroup } from "@/components/post/PostsByDateList"
import { PostsEmptyState, PostsNoSearchResults } from "@/components/post/PostsEmptyState"
import { groupingInstantMs } from "@/components/post/scheduleRowInsight"
import {
  dateToStr,
  dateLabel,
  dateSubLabel,
  todayDateStr,
} from "@/components/calendar/upcomingHelpers"
import { cn } from "@/lib/utils"
import type { Post } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"

interface ScheduledPostsListProps {
  /** The Scheduled tab (deliveries still to go out) or the Failed one: its empty states. */
  variant?: "scheduled" | "failed"
  posts: Post[]
  /** All scheduled rows keyed by postId (built once by the page). */
  scheduledPostsMap: Map<string, ScheduledPost[]>
  connectors: ConnectorResponse[]
  onPostChange: () => void
  /** Opens the composer (in schedule mode) for the empty-state CTA. */
  onCreatePost?: () => void
  /** The Compact density: each post's one-line row instead of its card (the page's `PostListRow`). */
  renderCompactRow?: (post: Post) => React.ReactNode
  /** Deep-linked post — pulses so the user can tell which card the alert meant. */
  focusedPostId?: string | null
  /** True when a text / date / account filter is narrowing the list. */
  hasActiveFilter?: boolean
  /** Active text query, for the no-results copy. */
  query?: string
  /** "@handle" when an account filter is what can hide the posts. */
  filteredAccountLabel?: string | null
  onClearFilters?: () => void
  /** The calendar card's vocabulary for a post's card (the posts list's). */
  vocabularyOf?: (post: Post) => PostCardVocabulary
}

interface DateGroup {
  key: string
  label: string
  sub: string | null
  /** Sort weight: ascending by day. */
  sortAt: number
  posts: Post[]
}

/**
 * The Scheduled and Failed tabs: ordinary PostCards (or the Compact rows) grouped by
 * the day they go out (Today → Tomorrow → weekday+date), always. Past-due posts sit in their own day's
 * group rather than a pinned "Overdue" bucket. Scheduling itself lives in the
 * calendar now; this view just lists what's queued, with the usual schedule /
 * reminder badges on each card.
 */
export function ScheduledPostsList({
  variant = "scheduled",
  posts,
  scheduledPostsMap,
  connectors,
  onPostChange,
  onCreatePost,
  renderCompactRow,
  focusedPostId,
  hasActiveFilter = false,
  query,
  filteredAccountLabel,
  onClearFilters,
  vocabularyOf,
}: ScheduledPostsListProps) {
  const intl = useIntl()
  const renderItem = (post: Post) => (
    <div
      key={post.id}
      id={`post-${post.id}`}
      className={cn(renderCompactRow && "*:rounded-[inherit]", focusedPostId === post.id && "animate-glow-focus")}
    >
      {renderCompactRow ? renderCompactRow(post) : (
        <PostCard
          post={post}
          // Failed lists a failed Publish now's draft or sent post too: its own status.
          currentStatus={post.status === "draft" || post.status === "archived" ? post.status : "scheduled"}
          onPostChange={onPostChange}
          connectors={connectors}
          scheduledPosts={scheduledPostsMap.get(post.id)}
          vocabulary={vocabularyOf?.(post)}
        />
      )}
    </div>
  )

  const groups = useMemo<DateGroup[]>(() => {
    const today = todayDateStr()
    const byKey = new Map<string, DateGroup>()

    // A post sits under its next LIVE delivery: active rows first, then a
    // failure to fix, then settled history. Falls back to today so a card never
    // silently vanishes.
    const earliestMs = (post: Post): number =>
      groupingInstantMs([...(scheduledPostsMap.get(post.id) ?? []), ...directFailureRows(post)])

    for (const post of posts) {
      const ms = earliestMs(post)
      const at = Number.isNaN(ms) ? new Date(`${today}T00:00:00`) : new Date(ms)
      const dayStr = dateToStr(at)
      let group = byKey.get(dayStr)
      if (!group) {
        group = {
          key: dayStr,
          label: dateLabel(dayStr, intl),
          sub: dateSubLabel(dayStr, intl),
          sortAt: at.getTime(),
          posts: [],
        }
        byKey.set(dayStr, group)
      }
      group.posts.push(post)
    }

    const result = Array.from(byKey.values())
    // Cards within a group go earliest-time first.
    for (const group of result) {
      group.posts.sort((a, b) => {
        const am = earliestMs(a)
        const bm = earliestMs(b)
        return (Number.isNaN(am) ? 0 : am) - (Number.isNaN(bm) ? 0 : bm)
      })
    }
    // Read top-to-bottom as Today → older past days, then any future days at the
    // bottom (soonest first). Keeps today anchored at the top rather than being
    // pushed below tomorrow.
    return result.sort((a, b) => {
      const aFuture = a.key > today
      const bFuture = b.key > today
      if (aFuture !== bFuture) return aFuture ? 1 : -1
      if (aFuture) return a.sortAt - b.sortAt // future: soonest first
      return b.sortAt - a.sortAt // today + past: newest first
    })
  }, [posts, scheduledPostsMap, intl])

  if (posts.length === 0) {
    // A filter — text, date, or the account dropdown that stays selected across
    // sessions — must never read as "you have nothing scheduled".
    if (hasActiveFilter && onClearFilters) {
      return (
        <PostsNoSearchResults
          query={query || undefined}
          title={
            !filteredAccountLabel
              ? undefined
              : variant === "failed"
                ? intl.formatMessage(
                    { id: "posts.no_results.failed_for_account", defaultMessage: "No failed posts for {account}" },
                    { account: filteredAccountLabel },
                  )
                : intl.formatMessage(
                    { id: "posts.no_results.scheduled_for_account", defaultMessage: "No scheduled posts for {account}" },
                    { account: filteredAccountLabel },
                  )
          }
          onClear={onClearFilters}
        />
      )
    }
    return <PostsEmptyState variant={variant} onCreatePost={onCreatePost} />
  }

  return (
    <div className={renderCompactRow ? "space-y-6" : "space-y-8"}>
      {groups.map((group) => (
        <PostDateGroup
          key={group.key}
          label={group.label}
          sub={group.sub}
          items={group.posts}
          renderItem={renderItem}
          compact={!!renderCompactRow}
        />
      ))}
    </div>
  )
}
