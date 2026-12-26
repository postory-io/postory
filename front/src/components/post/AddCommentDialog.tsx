"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Textarea } from "@/components/ui/textarea"
import { NextPartWhen } from "@/components/post/NextPartWhen"
import { commentRefusalText } from "@/components/post/commentRefusal"
import { PartCounter } from "@/components/post/PartCard"
import { PartDelayControl } from "@/components/post/PartDelayControl"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { strictestTextLimit } from "@/components/post/sessionPostLimits"
import { apiErrorText } from "@/lib/apiErrorText"
import { atHandle } from "@/lib/platformNames"
import { ApiError, isLimitError, isXReauthError } from "@/services/api"
import { addCommentOnPlatform, isCommentable, stopCommentOnPlatform, type PlatformDelivery } from "@/services/platformDeletions"

/** A comment due this soon "goes out now". */
const NOW_MS = 30_000

export interface AddCommentDialogProps {
  postId: string
  /** The post's deliveries the comment may go under; null keeps the dialog shut. */
  deliveries: PlatformDelivery[] | null
  onOpenChange: (open: boolean) => void
  /** After a comment was taken for at least one account, or a waiting one was stopped. */
  onAdded?: () => void
}

/**
 * A comment under a post that is already live, or part-way out: one reply to
 * its part 1 on each ticked account, now or after a wait. An account that
 * cannot take one is listed with why; one that still waits can be stopped here.
 */
export function AddCommentDialog({ postId, deliveries, onOpenChange, onAdded }: AddCommentDialogProps) {
  const [busy, setBusy] = useState(false)
  const setOpen = (next: boolean) => {
    if (busy) return
    onOpenChange(next)
  }
  return (
    <Dialog open={!!deliveries} onOpenChange={setOpen}>
      <DialogContent className="grid-cols-1 sm:max-w-lg" onClick={(e) => e.stopPropagation()}>
        {deliveries && (
          <CommentForm postId={postId} deliveries={deliveries.filter((d) => d.status !== "deleted")} busy={busy} setBusy={setBusy}
            onClose={() => setOpen(false)} onStopped={onAdded} onAdded={() => { onAdded?.(); onOpenChange(false) }} />
        )}
      </DialogContent>
    </Dialog>
  )
}

interface CommentFormProps {
  postId: string
  deliveries: PlatformDelivery[]
  busy: boolean
  setBusy: (busy: boolean) => void
  onClose: () => void
  onAdded: () => void
  onStopped?: () => void
}

/** The account as its limits are counted: the comment's own, where the server gave it. */
const counted = (d: PlatformDelivery) => ({
  platform: d.platform,
  ...(d.comment_limit ? { text_limits: { limit: d.comment_limit, publish_limit: d.comment_limit } } : {}),
})

function CommentForm({ postId, deliveries: given, busy, setBusy, onClose, onAdded, onStopped }: CommentFormProps) {
  const intl = useIntl()
  // As a stop answered them: the dialog stays open after it.
  const [read, setRead] = useState<PlatformDelivery[] | null>(null)
  const deliveries = given.map((d) => read?.find((r) => r.delivery_id === d.delivery_id) ?? d)
  const [text, setText] = useState("")
  const [delay, setDelay] = useState<number | null>(null)
  const [unticked, setUnticked] = useState<ReadonlySet<string>>(new Set())

  const chosen = deliveries.filter((d) => isCommentable(d) && !unticked.has(d.delivery_id))
  const accounts = chosen.map(counted)
  const measure = strictestTextLimit(accounts, [text])
  const over = !!measure && measure.count > measure.limit
  const ready = !!text.trim() && chosen.length > 0 && !over

  const accountName = (d: PlatformDelivery) => (d.username || d.display_name
    ? intl.formatMessage(
        { id: "posts.platform_delete.account", defaultMessage: "{username} on {platform}" },
        { username: atHandle(d.username, d.platform, d.display_name), platform: platformLabel(d.platform) },
      )
    : platformLabel(d.platform))

  const toggle = (id: string, on: boolean) => setUnticked((prev) => {
    const next = new Set(prev)
    if (on) next.delete(id)
    else next.add(id)
    return next
  })

  /** "The comment goes out now", or at what time. */
  const whenLine = (goesOutAt: string) => {
    const at = new Date(goesOutAt)
    const now = new Date()
    if (at.getTime() - now.getTime() < NOW_MS) {
      return intl.formatMessage({ id: "posts.add_comment.goes_now", defaultMessage: "The comment goes out now" })
    }
    const time = at.toDateString() === now.toDateString()
      ? intl.formatTime(at, { hour: "numeric", minute: "2-digit" })
      : intl.formatDate(at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    return intl.formatMessage({ id: "posts.add_comment.goes_at", defaultMessage: "The comment goes out at {time}" }, { time })
  }

  /** None takes it any more (stopped, deleted or sending since the menu was read): the first account's reason. */
  const refusedWhy = (err: unknown) => {
    if (!(err instanceof ApiError) || err.code !== "comment_not_possible") return null
    const [first] = (err.body?.deliveries ?? []) as { delivery_id?: string; code?: string }[]
    const refused = deliveries.find((d) => d.delivery_id === first?.delivery_id)
    return refused ? commentRefusalText(intl, first.code, refused) : null
  }

  const submit = async () => {
    if (busy || !ready) return
    setBusy(true)
    try {
      const { added, skipped } = await addCommentOnPlatform(postId, {
        text: text.trim(), delaySeconds: delay ?? 0, deliveryIds: chosen.map((d) => d.delivery_id),
      })
      const missed = chosen.filter((d) => skipped.some((s) => s.delivery_id === d.delivery_id)).map(accountName)
      const description = missed.length > 0
        ? intl.formatMessage(
            { id: "posts.add_comment.skipped", defaultMessage: "Not added: {accounts}" },
            { accounts: intl.formatList(missed, { type: "conjunction" }) },
          )
        : undefined
      const [first] = added.map((a) => a.goes_out_at).sort((a, b) => Date.parse(a) - Date.parse(b))
      if (!first) {
        toast.error(intl.formatMessage({ id: "posts.add_comment.failed", defaultMessage: "Couldn't add the comment" }), { description })
        return
      }
      toast.success(whenLine(first), { description })
      onAdded()
    } catch (err) {
      // The plan's, credits' and X reconnect's own dialogs are already open.
      if (isLimitError(err) || isXReauthError(err)) return
      toast.error(
        intl.formatMessage({ id: "posts.add_comment.failed", defaultMessage: "Couldn't add the comment" }),
        { description: refusedWhy(err) ?? apiErrorText(err, intl) },
      )
      console.error("Add a comment failed", err)
    } finally {
      setBusy(false)
    }
  }

  const stop = async (d: PlatformDelivery) => {
    if (busy) return
    setBusy(true)
    try {
      setRead(await stopCommentOnPlatform(postId, d.delivery_id))
      onStopped?.()
    } catch (err) {
      toast.error(
        intl.formatMessage({ id: "posts.add_comment.stop_failed", defaultMessage: "Couldn't stop the comment" }),
        { description: apiErrorText(err, intl) },
      )
      console.error("Stop a comment failed", err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{intl.formatMessage({ id: "posts.add_comment.title", defaultMessage: "Add a comment" })}</DialogTitle>
        <DialogDescription>
          {intl.formatMessage({
            id: "posts.add_comment.hint",
            defaultMessage: "A reply under your live post. It goes out right away, or after the wait you set.",
          })}
        </DialogDescription>
      </DialogHeader>
      <div className="flex min-w-0 flex-col gap-1.5">
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={busy}
          rows={4}
          className="max-h-[40dvh]"
          aria-invalid={over || undefined}
          data-testid="add-comment-text"
          aria-label={intl.formatMessage({ id: "posts.add_comment.text_label", defaultMessage: "Comment" })}
        />
        <div className="flex items-center justify-between gap-2">
          <PartDelayControl
            value={delay}
            onChange={setDelay}
            disabled={busy}
            label={intl.formatMessage({ id: "posts.add_comment.delay_target", defaultMessage: "the comment" })}
            className="h-7 text-xs pointer-coarse:h-11"
          />
          {accounts.length > 0 && <PartCounter text={text} connectors={accounts} />}
        </div>
      </div>
      {(deliveries.length > 1 || chosen.length === 0 || deliveries.some((d) => d.comment_waits)) && (
        <ul className="flex max-h-[30dvh] flex-col gap-2 overflow-y-auto" aria-label={intl.formatMessage({ id: "posts.platform_delete.accounts", defaultMessage: "Channels" })}>
          {deliveries.map((d) => {
            const takes = isCommentable(d)
            const inputId = `add-comment-${d.delivery_id}`
            const reason = takes ? null : commentRefusalText(intl, d.comment_refusal, d)
            return (
              <li key={d.delivery_id} className="flex items-start gap-3 rounded-xl border border-line2 px-3 py-2">
                <Checkbox
                  id={inputId}
                  checked={takes && !unticked.has(d.delivery_id)}
                  disabled={!takes || busy}
                  onCheckedChange={(on) => toggle(d.delivery_id, on === true)}
                  className="mt-0.5"
                />
                <label htmlFor={inputId} className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="truncate text-sm font-medium">{accountName(d)}</span>
                  {reason && <span className="text-xs text-muted-foreground">{reason}</span>}
                  {takes && d.next_part_at && (
                    <span className="text-xs text-muted-foreground"><NextPartWhen at={d.next_part_at} comment={d.comment_waits} /></span>
                  )}
                </label>
                {d.comment_waits && d.next_part_at && (
                  <Button variant="ghost" size="sm" disabled={busy} onClick={() => void stop(d)} data-testid="add-comment-stop">
                    {intl.formatMessage({ id: "posts.add_comment.stop", defaultMessage: "Don't send" })}
                  </Button>
                )}
              </li>
            )
          })}
        </ul>
      )}
      <DialogFooter>
        <Button variant="outline" onClick={onClose} disabled={busy}>
          {intl.formatMessage({ id: "posts.platform_edit.cancel", defaultMessage: "Cancel" })}
        </Button>
        <Button onClick={() => void submit()} disabled={busy || !ready} data-testid="add-comment-submit">
          {busy && <Loader2 className="size-4 animate-spin" />}
          {intl.formatMessage({ id: "posts.add_comment.submit", defaultMessage: "Add comment" })}
        </Button>
      </DialogFooter>
    </>
  )
}
