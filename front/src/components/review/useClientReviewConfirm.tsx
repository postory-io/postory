"use client"

import { useRef, useState, type ReactNode } from "react"
import { useIntl } from "react-intl"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { getReviewRequest, type ClientReviewSummary } from "@/services/postReview"
import { reviewConfirmReason } from "./clientReviewStatus"

type Action = () => unknown

/**
 * What the host's save before the read did: `false` failed (the host said
 * why); else whether the edit was written and whether the post still goes
 * out at a time already set.
 */
export type SaveFirstResult = false | { saved: boolean; scheduled: boolean; planPending: boolean }

/**
 * The web composer's one confirm before it schedules or publishes a post its
 * client has not approved, or approved in an earlier version:
 * it names the reason, and Continue goes ahead as before. Nothing is
 * blocked — a review is the owner's mark, never a gate (no delivery path
 * reads it).
 *
 * `guard(action)` reads the post's request fresh whenever the post exists —
 * the composer's own state may be stale or unknown (a list opens it with the
 * post as listed), so "unknown" never skips the check — and asks first when
 * there is a reason. A failed read goes by the last known state; `onRead`
 * hands the read state back to the host. One check at a time: a second click
 * or ⌘+Enter while it runs, or while the confirm is open, is ignored.
 *
 * `saveFirst` saves the host's edit with no schedule write (the composer's
 * normal save) and says whether it went through. An approval the read finds
 * unchanged is read again after it: the server's `changed_since` is the one
 * answer to "did the copy change" — text, first comment, every account's own
 * version and comment, media, accounts. A save that fails stops
 * the send, the host saying why. Other live states ask anyway and save
 * nothing first; no live request, nothing is saved. A confirm after a save
 * says the edit is saved (and, on a scheduled post, that it goes out at its
 * time; with a new time or channels picked, that those are not saved yet):
 * "Not now" keeps the save.
 */
export function useClientReviewConfirm(
  postId: string | null,
  known: ClientReviewSummary | null | undefined,
  onRead?: (review: ClientReviewSummary | null) => void,
  saveFirst?: () => Promise<SaveFirstResult>,
) {
  const intl = useIntl()
  const [reason, setReason] = useState<string | null>(null)
  const [saved, setSaved] = useState<{ scheduled: boolean; planPending: boolean } | null>(null)
  // A check is reading or its confirm is open: a host may hold its own UI meanwhile.
  const [active, setActive] = useState(false)
  const pending = useRef<Action | null>(null)
  const inFlight = useRef(false)

  const guard = (action: Action) => async () => {
    if (!postId) return action()
    if (inFlight.current || pending.current) return
    inFlight.current = true
    setActive(true)
    try {
      let review: ClientReviewSummary | null = known ?? null
      const read = async () => {
        try {
          const fresh = await getReviewRequest(postId)
          review = fresh ? { status: fresh.status, changed_since: fresh.changed_since, decided_at: fresh.decided_at ?? null } : null
          onRead?.(review)
        } catch {
          // Unread: the state last known decides.
        }
      }
      await read()
      let wrote: { scheduled: boolean; planPending: boolean } | null = null
      if (saveFirst && review?.status === "approved" && !review.changed_since) {
        const result = await saveFirst()
        if (!result) {
          setActive(false)
          return
        }
        if (result.saved) wrote = { scheduled: result.scheduled, planPending: result.planPending }
        await read()
      }
      const why = reviewConfirmReason(intl, review)
      if (!why) {
        setActive(false)
        return await action()
      }
      pending.current = action
      setSaved(wrote)
      setReason(why)
    } finally {
      inFlight.current = false
    }
  }

  const close = () => {
    pending.current = null
    setReason(null)
    setActive(false)
  }

  const proceed = () => {
    const action = pending.current
    close()
    void action?.()
  }

  const savedNote = saved ? [
    intl.formatMessage({ id: "client_review.confirm.saved", defaultMessage: "Your edit is saved." }),
    ...(saved.planPending
      ? [intl.formatMessage({ id: "client_review.confirm.time_unsaved", defaultMessage: "The new time isn't saved yet." })]
      : saved.scheduled
        ? [intl.formatMessage({ id: "client_review.confirm.saved_scheduled", defaultMessage: "It goes out at the scheduled time." })]
        : []),
    "",
  ].join(" ") : null

  const dialog: ReactNode = (
    <AlertDialog open={!!reason} onOpenChange={(open) => { if (!open) close() }}>
      <AlertDialogContent data-testid="client-review-confirm">
        <AlertDialogHeader>
          <AlertDialogTitle>{reason}</AlertDialogTitle>
          <AlertDialogDescription>
            {savedNote}
            {intl.formatMessage({
              id: "client_review.confirm.body",
              defaultMessage: "Continue anyway, or send the client a new request first.",
            })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>
            {intl.formatMessage({ id: "client_review.confirm.cancel", defaultMessage: "Not now" })}
          </AlertDialogCancel>
          <AlertDialogAction data-testid="client-review-confirm-continue" onClick={proceed}>
            {intl.formatMessage({ id: "client_review.confirm.continue", defaultMessage: "Continue" })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )

  return { guard, dialog, active }
}
