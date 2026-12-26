"use client"

import { useState } from "react"
import Link from "next/link"
import { AlertTriangle, Loader2, Repeat, RotateCw, X } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { toast } from "sonner"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { DateField } from "@/components/ui/date-time-field"
import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { apiErrorText } from "@/lib/apiErrorText"
import { postsListPostUrl } from "@/lib/postsListUrl"
import { ApiError } from "@/services/apiError"
import { cn } from "@/lib/utils"
import { formatSlotTime } from "@/components/post/composerPaceWarnings"
import {
  REPEAT_INTERVALS,
  X_DUPLICATE_CONTENT,
  clearPostRepeat,
  firstRepeatCopyAt,
  setPostRepeat,
  type RepeatChoice,
  type RepeatInterval,
} from "@/services/postRepeat"
import type { SavedRepeat } from "@/components/post/useComposerSavedRepeat"
import { Hint } from "@/components/ui/tooltip"

/** "Every week" — the interval as the menu and the trigger say it. */
export function repeatIntervalLabel(interval: RepeatInterval, intl: IntlShape): string {
  switch (interval) {
    case "1d": return intl.formatMessage({ id: "composer.repeat.every_day", defaultMessage: "Every day" })
    case "3d": return intl.formatMessage({ id: "composer.repeat.every_3_days", defaultMessage: "Every 3 days" })
    case "1w": return intl.formatMessage({ id: "composer.repeat.every_week", defaultMessage: "Every week" })
    case "2w": return intl.formatMessage({ id: "composer.repeat.every_2_weeks", defaultMessage: "Every 2 weeks" })
    case "1m": return intl.formatMessage({ id: "composer.repeat.every_month", defaultMessage: "Every month" })
  }
}

/** The server's refusal of an end before the first copy (code
 *  `repeat_until_before_first`), with the first copy's date; null for any
 *  other error. */
export function repeatUntilTooEarlyText(err: unknown, intl: IntlShape): string | null {
  if (!(err instanceof ApiError) || err.code !== "repeat_until_before_first") return null
  const first = typeof err.body?.first_occurrence_at === "string" ? new Date(err.body.first_occurrence_at) : null
  const date = first && !Number.isNaN(first.getTime())
    ? first.toLocaleDateString(intl.locale, { month: "short", day: "numeric" })
    : null
  return date
    ? intl.formatMessage(
        { id: "composer.repeat.until_before_first", defaultMessage: "The first copy goes out on {date}, after this end date. Choose a later end date." },
        { date },
      )
    : intl.formatMessage({ id: "composer.repeat.until_before_first_nodate", defaultMessage: "The repeat would end before its first copy. Choose a later end date." })
}

/** The last moment of a local calendar day, as the API's `until`. */
function endOfDayIso(day: string): string | null {
  const [y, m, d] = day.split("-").map(Number)
  if (!y || !m || !d) return null
  return new Date(y, m - 1, d, 23, 59, 59).toISOString()
}

/** `until` back as the date field's local `YYYY-MM-DD`. */
function dayOf(iso: string | null): string {
  if (!iso) return ""
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ""
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

interface ComposerRepeatControlProps {
  /** The saved post, when there is one. */
  postId: string | null
  /** It already has a delivery time: a change applies at once. Otherwise the
   *  choice waits and is set once the schedule is saved. */
  scheduled: boolean
  /** The repeat the server holds for the post; one on an unscheduled post starts
   *  again with its next schedule. */
  saved: SavedRepeat
  /** An X account is among the deliveries (the duplicate-content note). */
  hasXTarget: boolean
  pending: RepeatChoice | null
  onPendingChange: (choice: RepeatChoice | null) => void
  /** The earliest delivery time picked, before it is saved: a pending end may not come before its first copy. */
  anchorAt?: string | null
  /** Why a post with these accounts cannot repeat (a network's rule); a repeat it has can only be turned off. */
  refused?: string | null
  /** In the composer's footer: one line, its notes on the button's tooltip. */
  inline?: boolean
  /**
   * A save or delivery is in flight: the choice it was started with is the one
   * it sets, so the control is shut (and its picker closed) until it settles.
   */
  disabled?: boolean
}

/**
 * "Repeat" in the Schedule pane: every day … every
 * month, with an optional last day. A copy in a series cannot repeat itself:
 * the original owns the series.
 */
export function ComposerRepeatControl({
  postId, scheduled, saved, hasXTarget, pending, onPendingChange, anchorAt = null, refused = null, inline = false, disabled = false,
}: ComposerRepeatControlProps) {
  const intl = useIntl()
  const live = scheduled && !!postId
  // The saved repeat is unknown until its read answers: loading and a failed
  // read never show as "no repeat", and nothing can change it meanwhile.
  const { state, load } = saved
  const unknown = load !== "ready"
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const stored: RepeatChoice | null = state?.interval ? { interval: state.interval, until: state.until } : null
  const current = live ? stored : pending ?? stored
  const isCopy = !!state?.source_post_id
  const xWarning = live
    ? !!state?.warnings.some((w) => w.code === X_DUPLICATE_CONTENT)
    : hasXTarget && !!current

  const apply = async (next: RepeatChoice | null) => {
    setOpen(false)
    setError(null)
    if (!live && next?.interval === current?.interval && next?.until === current?.until) return
    if (!postId || (!live && !stored)) {
      onPendingChange(next)
      return
    }
    setBusy(true)
    try {
      if (live) {
        saved.store(next ? await setPostRepeat(postId, next) : await clearPostRepeat(postId))
        return
      }
      // The stored repeat goes first: a new one is set only once the post has a
      // time again, and one the user replaced must not start in its place.
      saved.store(await clearPostRepeat(postId))
      onPendingChange(next)
    } catch (err) {
      const tooEarly = repeatUntilTooEarlyText(err, intl)
      if (tooEarly) {
        setError(tooEarly)
        return
      }
      toast.error(intl.formatMessage({ id: "composer.repeat.failed", defaultMessage: "Couldn't change the repeat" }), {
        description: apiErrorText(err, intl),
      })
    } finally {
      setBusy(false)
    }
  }

  const summary = load === "error"
    ? intl.formatMessage({ id: "composer.repeat.load_failed", defaultMessage: "Couldn't load the repeat" })
    : current
    ? current.until
      ? intl.formatMessage(
          { id: "composer.repeat.summary_until", defaultMessage: "Repeats {interval} · until {date}" },
          {
            interval: repeatIntervalLabel(current.interval, intl).toLowerCase(),
            date: new Date(current.until).toLocaleDateString(intl.locale, { month: "short", day: "numeric" }),
          },
        )
      : intl.formatMessage(
          { id: "composer.repeat.summary", defaultMessage: "Repeats {interval}" },
          { interval: repeatIntervalLabel(current.interval, intl).toLowerCase() },
        )
    : intl.formatMessage({ id: "composer.repeat.add", defaultMessage: "Repeat" })

  // A copy that got no delivery holds the series: no date until it is dealt with.
  const pausedBy = live && !isCopy ? state?.paused_by_post_id ?? null : null

  // Copies are made a day before they go out (the server's SPAWN_HORIZON), so
  // a later week of the calendar shows none yet: say when the next one comes.
  const nextCopyAt = live && !isCopy ? state?.next_occurrence_at ?? null : null
  const nextCopyNote = !current || isCopy
    ? null
    : pausedBy
      ? intl.formatMessage({ id: "composer.repeat.paused", defaultMessage: "Paused: the latest copy is an unscheduled draft. Schedule or delete it to continue." })
      : nextCopyAt
        ? intl.formatMessage(
            { id: "composer.repeat.next_copy", defaultMessage: "Next copy goes out {date}; it shows on the calendar a day before." },
            { date: formatSlotTime(nextCopyAt, intl) },
          )
        : intl.formatMessage({ id: "composer.repeat.copies_appear", defaultMessage: "Each copy shows on the calendar a day before it goes out." })

  // What happens to a repeat while the post has no delivery time.
  const waitingNote = !current || live || isCopy
    ? null
    : pending
      ? intl.formatMessage({ id: "composer.repeat.pending_kept", defaultMessage: "Set when you schedule or add to queue. Save draft and Publish now don't keep it." })
      : intl.formatMessage({ id: "composer.repeat.stored_draft", defaultMessage: "Starts again when you schedule this post." })

  const notes = [
    refused,
    waitingNote,
    nextCopyNote,
    isCopy ? intl.formatMessage({ id: "composer.repeat.copy_note", defaultMessage: "This post is one copy of a repeating series. Change the repeat on the original post." }) : null,
    current && xWarning ? intl.formatMessage({ id: "composer.repeat.x_duplicate", defaultMessage: "X may refuse a copy that repeats a recent post word for word." }) : null,
  ].filter((note): note is string => !!note)

  // The plan has no repeats (Growth has): the button says so; one already set can be turned off.
  const { openUpgrade } = usePlanGate()

  const dead = busy || isCopy || unknown || disabled || (!!refused && !current)

  return (
    <div className={inline ? "flex items-center gap-1" : "mt-3 flex flex-col gap-1.5"} data-testid="composer-repeat">
      <Popover open={open && !disabled} onOpenChange={(next) => setOpen(next && !disabled && (!!current || !openUpgrade("repeat_posts")))}>
        <div className="flex items-center gap-1">
        {/* Inline, the notes are the trigger's hint. It sits on a span: the
            trigger is the popover's, and a dead one gets no pointer events. */}
        <Hint content={inline ? notes.join(" ") : null} tapToOpen={dead}>
          <span className="inline-flex" tabIndex={dead && inline && notes.length > 0 ? 0 : undefined}>
            <PopoverTrigger asChild>
              <button
                type="button"
                disabled={dead}
                data-testid="composer-repeat-trigger"
                className={cn(
                  "tap-target inline-flex h-7 w-fit items-center gap-1.5 rounded-md px-2 text-xs transition-colors cursor-pointer disabled:pointer-events-none disabled:opacity-60",
                  current ? "bg-spot/10 text-spot-text hover:bg-spot/15" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                {busy || load === "loading"
                  ? <Loader2 className="size-3.5 animate-spin" />
                  : load === "error"
                    ? <AlertTriangle className="size-3.5 text-block-text" />
                    : pausedBy
                      ? <AlertTriangle className="size-3.5 text-wait-text" />
                      : <Repeat className="size-3.5" />}
                {summary}
              </button>
            </PopoverTrigger>
          </span>
        </Hint>
        {load === "error" && (
          <button
            type="button"
            onClick={saved.retry}
            data-testid="composer-repeat-retry"
            className="tap-target inline-flex h-7 w-fit items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground cursor-pointer"
          >
            <RotateCw className="size-3" />
            {intl.formatMessage({ id: "composer.repeat.retry", defaultMessage: "Retry" })}
          </button>
        )}
        </div>
        <PopoverContent align="start" className="w-60 p-2" data-testid="composer-repeat-menu">
          <div className="grid gap-0.5" role="radiogroup" aria-label={intl.formatMessage({ id: "composer.repeat.add", defaultMessage: "Repeat" })}>
            {REPEAT_INTERVALS.map((interval) => (
              <button
                key={interval}
                type="button"
                role="radio"
                aria-checked={current?.interval === interval}
                disabled={!!refused}
                onClick={() => void apply({ interval, until: current?.until ?? null })}
                className={cn(
                  "h-7 rounded-md px-2 text-left text-xs pointer-coarse:h-11 transition-colors cursor-pointer disabled:pointer-events-none disabled:opacity-60",
                  current?.interval === interval ? "bg-spot/10 text-spot-text" : "hover:bg-muted",
                )}
              >
                {repeatIntervalLabel(interval, intl)}
              </button>
            ))}
          </div>
          {refused && (
            <p className="mt-2 px-2 text-[11px] text-muted-foreground" data-testid="composer-repeat-refused">{refused}</p>
          )}
          {current && (
            <>
              {waitingNote && (
                <p className="mt-2 px-2 text-[11px] text-muted-foreground" data-testid="composer-repeat-waiting">
                  {waitingNote}
                </p>
              )}
              {!refused && nextCopyNote && (
                <p className="mt-2 px-2 text-[11px] text-muted-foreground" data-testid="composer-repeat-next-copy">
                  {nextCopyNote}
                  {pausedBy && (
                    <>
                      {" "}
                      {/* A new tab: this composer may hold unsaved changes. */}
                      <Link
                        href={postsListPostUrl(pausedBy, "drafts")}
                        target="_blank"
                        data-testid="composer-repeat-paused-link"
                        className="text-foreground underline underline-offset-2"
                      >
                        {intl.formatMessage({ id: "composer.repeat.open_draft", defaultMessage: "Open the draft" })}
                      </Link>
                    </>
                  )}
                </p>
              )}
              {!refused && <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
                {intl.formatMessage({ id: "composer.repeat.until_label", defaultMessage: "Until" })}
                <DateField
                  value={dayOf(current.until)}
                  min={dayOf(live && state?.next_occurrence_at
                    ? state.next_occurrence_at
                    : (!live ? firstRepeatCopyAt(anchorAt, current.interval)?.toISOString() : null) ?? new Date().toISOString())}
                  onValueChange={(date) => void apply({ interval: current.interval, until: endOfDayIso(date) })}
                  data-testid="composer-repeat-until"
                  className="flex-1"
                />
              </label>}
              <button
                type="button"
                onClick={() => void apply(null)}
                data-testid="composer-repeat-clear"
                className="mt-2 inline-flex w-full items-center gap-1 rounded-md px-1.5 py-1 text-xs pointer-coarse:min-h-11 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground cursor-pointer"
              >
                <X className="size-3" />
                {intl.formatMessage({ id: "composer.repeat.off", defaultMessage: "Don't repeat" })}
              </button>
            </>
          )}
        </PopoverContent>
      </Popover>
      {error && (
        <p className="flex items-start gap-1.5 text-xs text-block-text" role="alert" data-testid="composer-repeat-error">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          {error}
        </p>
      )}
      {!inline && refused && <p className="text-xs text-muted-foreground">{refused}</p>}
      {!inline && isCopy && (
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({ id: "composer.repeat.copy_note", defaultMessage: "This post is one copy of a repeating series. Change the repeat on the original post." })}
        </p>
      )}
      {!inline && nextCopyNote && (
        <p className="text-xs text-muted-foreground">{nextCopyNote}</p>
      )}
      {!inline && waitingNote && (
        <p className="text-xs text-muted-foreground">{waitingNote}</p>
      )}
      {!inline && current && xWarning && (
        <p className="flex items-start gap-1.5 text-xs text-wait-text" data-testid="composer-repeat-x-warning">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          {intl.formatMessage({ id: "composer.repeat.x_duplicate", defaultMessage: "X may refuse a copy that repeats a recent post word for word." })}
        </p>
      )}
    </div>
  )
}
