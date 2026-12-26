"use client"

import type { ReactNode } from "react"
import Link from "next/link"
import { useIntl } from "react-intl"
import { Hint } from "@/components/ui/tooltip"
import { LuGhost } from "@/components/ui/reactIconsSubset"
import { CardStatusPill } from "@/components/calendar/cards/CardStatusPill"
import { NextPartWhen } from "@/components/post/NextPartWhen"
import type { NextPart } from "@/types/scheduled-post"
import { cardStatusWord, type CardStatusKind } from "@/components/calendar/cards/cardStatus"

/**
 * A post card's status, above its account: the status as a
 * word (`CardStatusPill`, why on hover), its time, a ghost post's mark — then,
 * quiet at the right, what else the surface says about it (the list's source,
 * labels and client review). One strip on the chat card and the posts list's.
 * With `href` (the chat card's saved post) the status opens it in the calendar.
 */
export function PostCardStatusStrip({
  kind,
  at,
  title,
  failureCode,
  nextPart,
  ghost = false,
  extras,
  href,
  testId = "post-card-status-strip",
  timeTestId = "post-card-status-time",
}: {
  kind: CardStatusKind
  at: Date | null
  /** The status in full (`cardStatusTitle`); the word alone when none. */
  title?: string
  failureCode?: string | null
  /** A publishing thread waiting for its next part: how far it got, and when the next one goes in place of `at`.
   *  On a published post: the comment added to it, still to go. */
  nextPart?: NextPart | null
  ghost?: boolean
  extras?: ReactNode
  /** Where the status leads (`calendarPostUrl`): none, a plain word. */
  href?: string | null
  testId?: string
  timeTestId?: string
}) {
  const intl = useIntl()
  const when = at ? intl.formatDate(at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : null
  const waiting = kind === "publishing" || kind === "published" ? nextPart : null
  const ghostWord = intl.formatMessage({ id: "posts.card.ghost_mark", defaultMessage: "Ghost" })
  const pill = (
    <CardStatusPill
      kind={kind}
      failureCode={failureCode}
      nextPart={nextPart}
      title={title ?? cardStatusWord(kind, intl, failureCode)}
      className={href ? "transition-colors group-hover/status:border-spot-text/60 group-hover/status:text-foreground" : undefined}
    />
  )
  const openLabel = intl.formatMessage({ id: "posts.card.open_in_calendar", defaultMessage: "Open in calendar" })
  return (
    <div data-testid={testId} data-status={kind} className="flex min-w-0 items-center gap-2 px-4 pt-3">
      {href ? (
        <Hint content={openLabel} tapToOpen={false}>
          <Link
            href={href}
            data-testid="post-card-status-link"
            aria-label={openLabel}
            // The card's own click selects it: the link is a place of its own.
            onClick={(event) => event.stopPropagation()}
            className="group/status shrink-0 rounded-full outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {pill}
          </Link>
        </Hint>
      ) : pill}
      {waiting ? (
        <span data-testid={timeTestId} className="min-w-0 truncate text-[12px] font-medium tabular-nums text-dim">
          <NextPartWhen at={waiting.at} comment={kind === "published"} />
        </span>
      ) : when && (
        <span data-testid={timeTestId} className="shrink-0 font-mono text-[11px] font-medium tabular-nums text-dim" suppressHydrationWarning>
          {when}
        </span>
      )}
      {ghost && (
        <span data-testid="post-card-ghost-mark" className="inline-flex shrink-0 items-center gap-1 text-[12px] text-dim">
          <LuGhost className="size-3.5" aria-hidden />
          {ghostWord}
        </span>
      )}
      {extras && <span className="ml-auto inline-flex min-w-0 items-center gap-1.5">{extras}</span>}
    </div>
  )
}
