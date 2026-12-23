"use client"

import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { useEffect, useRef, useState, type MouseEvent } from "react"
import { Check, Copy, ExternalLink, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { PlatformBadge } from "@/components/ui/platform-badge"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { apiErrorText } from "@/lib/apiErrorText"
import { announceClientReview } from "@/lib/calendarFeedEvents"
import { atHandle } from "@/lib/platformNames"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import {
  createReviewRequest,
  getReviewRequest,
  revokeReviewRequest,
  type ClientReviewSummary,
  type ReviewOwnerComment,
  type ReviewRequest,
} from "@/services/postReview"
import { ReviewStatusIcon } from "./ReviewStatusIcon"
import { REVIEW_DOT, REVIEW_ICON_TONE, reviewLive, reviewStatusLabel, reviewTone } from "./clientReviewStatus"

interface Props {
  postId: string
  /** The post's `client_review` as last read: the trigger's state before the panel opens. */
  summary?: ClientReviewSummary | null
  /** The trigger's classes (the composer's outline button, the calendar menu's 24px control). */
  className?: string
  /** The words beside the icon (the composer's header); else the icon alone, named by its tooltip. */
  withLabel?: boolean
  /** The composer has edits not saved yet: the client gets the saved version. */
  unsaved?: boolean
  /** The request changed here (made, revoked, read again): its new summary, for the host's own marks. */
  onChange?: (summary: ClientReviewSummary | null) => void
}

function toSummary(request: ReviewRequest | null): ClientReviewSummary | null {
  return request
    ? { status: request.status, changed_since: request.changed_since, decided_at: request.decided_at ?? null }
    : null
}

function When({ iso }: { iso: string }) {
  const intl = useIntl()
  return (
    <time dateTime={iso}>
      {intl.formatDate(iso, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
    </time>
  )
}

function OwnerComment({ comment }: { comment: ReviewOwnerComment }) {
  const intl = useIntl()
  return (
    <li className="rounded-lg bg-muted/60 px-2.5 py-2">
      <div className="flex flex-wrap items-center gap-x-1.5 text-[11.5px] text-muted-foreground max-sm:text-sm">
        <span className="min-w-0 font-medium text-foreground [overflow-wrap:anywhere]">
          {comment.author_name || intl.formatMessage({ id: "client_review.anonymous", defaultMessage: "Reviewer" })}
        </span>
        {comment.account_key && (
          <span className="inline-flex min-w-0 items-center gap-1">
            <PlatformBadge platform={comment.account_platform ?? ""} size={12} />
            <span className="truncate">
              {atHandle(comment.account_handle, comment.account_platform, comment.account_display_name)}
            </span>
          </span>
        )}
        {/* The time keeps to the right edge, and to a line of its own when the meta wraps. */}
        <span className="ml-auto whitespace-nowrap"><When iso={comment.created_at} /></span>
      </div>
      {/* The client's words as plain text, never markup. */}
      <p className="mt-0.5 whitespace-pre-wrap text-[13px] text-foreground max-sm:text-base [overflow-wrap:anywhere]">{comment.body}</p>
    </li>
  )
}

/**
 * "Request approval": a link the owner sends a client, who
 * reads the saved draft per account, comments and approves or asks for
 * changes at `/r/<token>` with no login. The panel makes the link, copies it,
 * shows the client's answer, their comments and whether the draft changed
 * since, and revokes it or sends a new one. Once a request exists the trigger
 * says its status.
 */
export function ClientReviewButton({ postId, summary, className, withLabel = false, unsaved = false, onChange }: Props) {
  const intl = useIntl()
  const { openUpgrade } = usePlanGate()
  const [open, setOpen] = useState(false)
  const [request, setRequest] = useState<ReviewRequest | null>(null)
  // The state the trigger shows: the post's summary until the panel reads the request.
  const [shown, setShown] = useState<ClientReviewSummary | null>(summary ?? null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)

  // A new read of the post (the calendar's refetch) brings a newer summary.
  const lastSummary = useRef(summary)
  useEffect(() => {
    if (summary === lastSummary.current) return
    lastSummary.current = summary
    setShown(summary ?? null)
  }, [summary])

  const adopt = (next: ReviewRequest | null) => {
    setRequest(next)
    const nextSummary = toSummary(next)
    setShown(nextSummary)
    onChange?.(nextSummary)
    // Every calendar card of the post repaints its badge and menu row.
    announceClientReview(postId, nextSummary)
  }

  // A save in the composer may change the draft against the sent version: the
  // trigger reads the request again once the edits are saved.
  const wasUnsaved = useRef(unsaved)
  useEffect(() => {
    const saved = wasUnsaved.current && !unsaved
    wasUnsaved.current = unsaved
    if (!saved || !reviewLive(shown?.status)) return
    let live = true
    getReviewRequest(postId)
      .then((next) => { if (live) adopt(next) })
      .catch(() => { /* the next open reads it again */ })
    return () => { live = false }
  // `adopt` and `shown` are read at the save, not tracked.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [unsaved, postId])

  const label = intl.formatMessage({ id: "client_review.owner.button", defaultMessage: "Request approval" })
  const failed = intl.formatMessage({ id: "client_review.owner.failed", defaultMessage: "Couldn't update the approval link" })
  const live = reviewLive(shown?.status)
  const status = live && shown ? reviewStatusLabel(intl, shown.status, shown.changed_since) : null
  const tone = live && shown ? reviewTone(shown.status, shown.changed_since) : null
  const triggerName = status ?? label

  const onOpenChange = async (next: boolean) => {
    // A request sent before stays readable; a first one takes a plan with client approval.
    if (next && !shown && openUpgrade("client_approval")) return
    setOpen(next)
    setCopied(false)
    if (!next) return
    setLoading(true)
    try {
      adopt(await getReviewRequest(postId))
    } catch (error) {
      toast.error(failed, { description: apiErrorText(error, intl) })
      setOpen(false)
      reportClientError("Read approval link", error)
    } finally {
      setLoading(false)
    }
  }

  const run = async (action: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    try {
      await action()
    } catch (error) {
      toast.error(failed, { description: apiErrorText(error, intl) })
      reportClientError("Update approval link", error)
    } finally {
      setBusy(false)
    }
  }

  const create = (replacing: boolean) => run(async () => {
    adopt(await createReviewRequest(postId))
    setCopied(false)
    if (replacing) {
      toast.success(intl.formatMessage({
        id: "client_review.owner.resent",
        defaultMessage: "New link ready. The old one no longer opens.",
      }))
    }
  })

  const revoke = () => run(async () => {
    await revokeReviewRequest(postId)
    adopt(await getReviewRequest(postId))
    toast.success(intl.formatMessage({ id: "client_review.owner.revoked_toast", defaultMessage: "Link revoked. It no longer opens." }))
  })

  const copy = async () => {
    if (!request?.url) return
    try {
      await navigator.clipboard.writeText(request.url)
    } catch {
      // The browser refused the clipboard: the link stays selectable in its field.
      setCopied(false)
      toast.error(intl.formatMessage({
        id: "share_preview.copy_failed",
        defaultMessage: "Couldn't copy the link. Select it in the field and copy it.",
      }))
      return
    }
    setCopied(true)
    toast.success(intl.formatMessage({ id: "share_preview.copied", defaultMessage: "Link copied" }))
  }

  const stop = (e: MouseEvent) => e.stopPropagation()
  const requestLive = !!request && reviewLive(request.status)
  const comments = request?.comments ?? []

  return (
    <Popover open={open} onOpenChange={(next) => { void onOpenChange(next) }}>
      {/* As Share preview's: words in sight need no hint, which would take the next Escape. */}
      <Tooltip canOpen={() => !withLabel}>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild>
            <button
              type="button"
              aria-label={triggerName}
              data-testid="client-review-trigger"
              data-review-status={live ? shown?.status : undefined}
              onClick={stop}
              className={className}
            >
              {/* The status's own icon: a phone's icon-only trigger says it by shape too. */}
              <ReviewStatusIcon
                status={live ? shown?.status : null}
                changedSince={!!shown?.changed_since}
                className={cn(withLabel ? "size-4" : "size-3", tone && tone !== "idle" && REVIEW_ICON_TONE[tone])}
                strokeWidth={withLabel ? 2 : 2.5}
              />
              {/* The words stay for a screen reader on a phone, where only the icon shows. */}
              {withLabel && <span className="max-sm:sr-only">{status ?? label}</span>}
            </button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent side="top">{triggerName}</TooltipContent>
      </Tooltip>
      <PopoverContent
        align="end"
        data-testid="client-review-panel"
        collisionPadding={12}
        className="w-[22rem] max-w-[calc(100vw-1.5rem)] space-y-3 p-3"
        onClick={stop}
      >
        <div>
          <p className="text-sm font-semibold text-foreground max-sm:text-base">
            {request
              ? intl.formatMessage({ id: "client_review.owner.title", defaultMessage: "Client approval" })
              : label}
          </p>
          {!requestLive && (
            <p className="mt-1 text-xs text-muted-foreground max-sm:text-sm">
              {intl.formatMessage({
                id: "client_review.owner.hint",
                defaultMessage: "Your client reads this draft, comments and approves it, with no login.",
              })}
            </p>
          )}
          {unsaved && (
            <p data-testid="client-review-unsaved" className="mt-2 rounded-lg bg-wait/10 px-2 py-1.5 text-xs text-wait-text max-sm:text-base">
              {intl.formatMessage({
                id: "client_review.owner.unsaved",
                defaultMessage: "The client sees the last saved version. Save your changes first.",
              })}
            </p>
          )}
        </div>

        {loading ? (
          <div className="flex justify-center py-2" role="status">
            <Loader2 className="size-4 animate-spin text-muted-foreground" />
          </div>
        ) : (
          <>
            {request && (
              <div data-testid="client-review-status" className="space-y-1.5">
                <p className="flex items-center gap-1.5 text-sm text-foreground max-sm:text-base">
                  <i
                    aria-hidden
                    className="inline-block size-2 shrink-0 rounded-full"
                    style={{ backgroundColor: REVIEW_DOT[reviewTone(request.status, request.changed_since)] }}
                  />
                  {/* The change since is the note below, in words; the row keeps the client's answer. */}
                  <span className="font-medium">{reviewStatusLabel(intl, request.status, false)}</span>
                  {request.decided_at && reviewLive(request.status) && (
                    <span className="whitespace-nowrap text-xs text-muted-foreground max-sm:text-sm">
                      · <When iso={request.decided_at} />
                    </span>
                  )}
                </p>
                {requestLive && request.changed_since && (
                  <p data-testid="client-review-changed" className="rounded-lg bg-wait/10 px-2 py-1.5 text-xs text-wait-text max-sm:text-base">
                    {intl.formatMessage({
                      id: "client_review.owner.changed_note",
                      defaultMessage: "You edited the draft after sending it. The client still sees the earlier version.",
                    })}
                  </p>
                )}
              </div>
            )}

            {requestLive && request?.url && (
              <div className="space-y-2">
                <div className="flex items-center gap-1.5">
                  <input
                    readOnly
                    value={request.url}
                    aria-label={intl.formatMessage({ id: "client_review.owner.url_label", defaultMessage: "Approval link" })}
                    onFocus={(e) => e.currentTarget.select()}
                    className="ph-no-capture min-w-0 flex-1 rounded-xl border border-line2 bg-background px-2 py-1.5 font-mono text-xs text-foreground max-sm:text-base"
                  />
                  <Button type="button" size="sm" variant="outline" className="max-sm:h-11" onClick={() => { void copy() }}>
                    {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                    {intl.formatMessage({ id: "share_preview.copy", defaultMessage: "Copy" })}
                  </Button>
                </div>
                <a
                  href={request.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-spot-text max-sm:text-sm hover:underline max-sm:min-h-11"
                >
                  <ExternalLink className="size-3" />
                  {intl.formatMessage({ id: "client_review.owner.open", defaultMessage: "Open client view" })}
                </a>
              </div>
            )}

            {comments.length > 0 && (
              <div>
                <p className="text-xs font-medium text-muted-foreground max-sm:text-sm">
                  {intl.formatMessage(
                    { id: "client_review.owner.comments", defaultMessage: "{count, plural, one {# comment} other {# comments}}" },
                    { count: comments.length },
                  )}
                </p>
                <ul data-testid="client-review-comments" className="mt-1.5 max-h-60 space-y-1.5 overflow-y-auto pr-0.5">
                  {comments.map((comment, index) => <OwnerComment key={index} comment={comment} />)}
                </ul>
              </div>
            )}

            {requestLive ? (
              <div className="flex items-center justify-between gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => { void revoke() }}
                  className="-ml-3 text-xs text-block-text max-sm:text-sm hover:bg-destructive/10 max-sm:h-11"
                >
                  {intl.formatMessage({ id: "share_preview.revoke", defaultMessage: "Revoke link" })}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={request?.changed_since ? "default" : "outline"}
                  className="max-sm:h-11"
                  disabled={busy}
                  onClick={() => { void create(true) }}
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  {intl.formatMessage({ id: "client_review.owner.send_new", defaultMessage: "Send new request" })}
                </Button>
              </div>
            ) : (
              <Button
                type="button"
                size="sm"
                className="w-full max-sm:h-11"
                disabled={busy}
                data-testid="client-review-create"
                onClick={() => { void create(false) }}
              >
                {busy && <Loader2 className="size-3.5 animate-spin" />}
                {request
                  ? intl.formatMessage({ id: "client_review.owner.send_new", defaultMessage: "Send new request" })
                  : intl.formatMessage({ id: "client_review.owner.create", defaultMessage: "Create approval link" })}
              </Button>
            )}
          </>
        )}
      </PopoverContent>
    </Popover>
  )
}
