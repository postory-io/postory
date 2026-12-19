"use client"

import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react"
import { Check, Loader2, MessageSquareText, PenLine } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { Logo } from "@/components/Logo"
import { Button } from "@/components/ui/button"
import { PlatformBadge } from "@/components/ui/platform-badge"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { networkName } from "@/lib/capabilities"
import { atHandle } from "@/lib/platformNames"
import { enterPrivateRoute, recorderRunning } from "@/lib/analyticsPrivateRoutes"
import { cn } from "@/lib/utils"
import {
  PublicReviewError,
  postPublicReviewComment,
  postPublicReviewDecision,
  type PublicReview,
  type PublicReviewAccount,
  type PublicReviewComment,
  type PublicReviewDecision,
  type PublicReviewFailure,
} from "@/services/publicReview"
import { AccountTabs, AccountVersion } from "@/app/[lang]/p/[token]/SharedPostView"
import { ReviewInactive } from "./ReviewInactive"

/** The server's caps (`services/post_review`): the box counts against them. */
const COMMENT_MAX = 2000
const NAME_MAX = 80
/** The count shows from here, so a short note reads with no number beside it. */
const COUNT_FROM = 1800
/** The name a client typed, kept for their next comment (this browser only). */
const NAME_KEY = "postory_review_name"
const WHOLE_POST = "post"

function readName(): string {
  try {
    return window.localStorage.getItem(NAME_KEY) ?? ""
  } catch {
    return ""
  }
}

function keepName(name: string): void {
  try {
    if (name) window.localStorage.setItem(NAME_KEY, name)
    else window.localStorage.removeItem(NAME_KEY)
  } catch {
    // Storage off (private mode): the name is typed again next time.
  }
}

function accountLabel(account: PublicReviewAccount | undefined, intl: IntlShape): string {
  if (!account) return intl.formatMessage({ id: "client_review.whole_post", defaultMessage: "Whole post" })
  const who = atHandle(account.handle, account.platform, account.display_name)
  const network = account.platform ? networkName(account.platform) : ""
  return [who, network].filter(Boolean).join(" · ")
}

function failureText(reason: PublicReviewFailure, intl: IntlShape): string {
  switch (reason) {
    case "rate_limited":
      return intl.formatMessage({ id: "client_review.rate_limited", defaultMessage: "Too many messages, try again in a minute" })
    case "comment_limit":
      return intl.formatMessage({ id: "client_review.comment_limit", defaultMessage: "This review can't take more comments" })
    default:
      return intl.formatMessage({ id: "client_review.failed", defaultMessage: "That didn't go through. Try again." })
  }
}

function When({ iso }: { iso: string }) {
  const intl = useIntl()
  // The viewer's own clock: the server renders its zone, the browser its own.
  return (
    <time dateTime={iso} suppressHydrationWarning>
      {intl.formatDate(iso, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
    </time>
  )
}

/** How many files of this version were deleted since it was sent: said, never swapped for another. */
function missingMedia(account: PublicReviewAccount): number {
  return account.parts.reduce((n, part) => n + part.media.filter((m) => m.available === false || !m.url).length, 0)
}

function CommentItem({ comment, accounts }: { comment: PublicReviewComment; accounts: PublicReviewAccount[] }) {
  const intl = useIntl()
  const account = comment.account_key ? accounts.find((a) => a.key === comment.account_key) : undefined
  return (
    <li data-testid="client-review-comment" className="rounded-xl border border-line2 bg-card p-3 sm:p-4">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-muted-foreground">
        <span className="min-w-0 font-medium text-foreground [overflow-wrap:anywhere]">
          {comment.author_name || intl.formatMessage({ id: "client_review.anonymous", defaultMessage: "Reviewer" })}
        </span>
        {account && (
          <span className="inline-flex min-w-0 items-center gap-1">
            <PlatformBadge platform={account.platform ?? ""} size={13} />
            <span className="truncate">{atHandle(account.handle, account.platform, account.display_name)}</span>
          </span>
        )}
        {/* The time keeps to the right edge, and to a line of its own when the meta wraps. */}
        <span className="ml-auto whitespace-nowrap"><When iso={comment.created_at} /></span>
      </div>
      {/* Plain text as written: React sets it as text, never as markup. */}
      <p className="mt-1.5 whitespace-pre-wrap text-base text-foreground [overflow-wrap:anywhere] sm:text-[15px]">
        {comment.body}
      </p>
    </li>
  )
}

/**
 * The client's decision and when: one line on a phone ("You approved this ·
 * Nov 27, 1:34 AM"); on a wider bar, beside the buttons, the time goes under
 * the words, so neither breaks mid-way.
 */
function DecidedStatus({ icon, label, iso }: { icon: ReactNode; label: string; iso: string }) {
  return (
    <span className="inline-flex items-start gap-1.5 text-foreground">
      {icon}
      <span>
        {label}
        <span className="whitespace-nowrap sm:block sm:text-xs sm:text-muted-foreground">
          <span aria-hidden className="sm:hidden"> · </span>
          <When iso={iso} />
        </span>
      </span>
    </span>
  )
}

/**
 * A client review at `/r/<token>`: the draft as it was sent,
 * one tab per account, the comments with a box to add one (on the whole post
 * or one account's version), and Approve / Request changes in a bar that stays
 * in reach on a phone. The decision can change while the link is live.
 */
export function ClientReviewView({ token, initial }: { token: string; initial: PublicReview }) {
  const intl = useIntl()
  const formId = useId()
  // A signed-in owner who reached this page by a client-side hop may have the
  // recorder running: the draft is drawn only once it has stopped. On a fresh
  // load product analytics never starts here, so this is true on the server and client.
  const [ready, setReady] = useState(() => !recorderRunning())
  useEffect(() => {
    enterPrivateRoute()
    // The stop above is synchronous; only then does the draft render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!ready) setReady(true)
  }, [ready])

  const [review, setReview] = useState(initial)
  const [inactive, setInactive] = useState(false)
  const [active, setActive] = useState(0)

  const [body, setBody] = useState("")
  const [name, setName] = useState("")
  const [target, setTarget] = useState(WHOLE_POST)
  const [sending, setSending] = useState(false)
  const [commentError, setCommentError] = useState<string | null>(null)
  const [deciding, setDeciding] = useState<PublicReviewDecision | null>(null)
  const [decisionError, setDecisionError] = useState<string | null>(null)
  const boxRef = useRef<HTMLTextAreaElement | null>(null)
  const nameLoaded = useRef(false)
  useEffect(() => {
    if (nameLoaded.current) return
    nameLoaded.current = true
    const kept = readName()
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (kept) setName(kept)
  }, [])

  if (inactive) return <ReviewInactive />

  const accounts = review.accounts
  const current = accounts[Math.min(active, accounts.length - 1)]
  const missing = current ? missingMedia(current) : 0
  const trimmed = body.trim()
  const over = body.length > COMMENT_MAX
  const canSend = !!trimmed && !over && !sending

  const fail = (error: unknown, show: (text: string) => void) => {
    if (error instanceof PublicReviewError && error.reason === "inactive") {
      setInactive(true)
      return
    }
    show(failureText(error instanceof PublicReviewError ? error.reason : "failed", intl))
  }

  const send = async (event: FormEvent) => {
    event.preventDefault()
    if (!canSend) return
    setSending(true)
    setCommentError(null)
    try {
      const author = name.trim().slice(0, NAME_MAX)
      const next = await postPublicReviewComment(token, {
        body: trimmed,
        author_name: author || null,
        account_key: target === WHOLE_POST ? null : target,
      })
      keepName(author)
      setReview(next)
      setBody("")
    } catch (error) {
      fail(error, setCommentError)
    } finally {
      setSending(false)
    }
  }

  const decide = async (decision: PublicReviewDecision) => {
    if (deciding) return
    setDeciding(decision)
    setDecisionError(null)
    try {
      const next = await postPublicReviewDecision(token, decision)
      setReview(next)
      // Changes with nothing said yet: the box is where they say what.
      if (decision === "request_changes" && next.comments.length === 0) {
        boxRef.current?.focus()
      }
    } catch (error) {
      fail(error, setDecisionError)
    } finally {
      setDeciding(null)
    }
  }

  const approved = review.status === "approved"
  const changes = review.status === "changes_requested"

  return (
    <main data-testid="client-review" className="flex min-h-dvh flex-col bg-background">
      <div className="mx-auto w-full max-w-xl flex-1 px-4 pb-10 pt-6 sm:pt-12">
        <header>
          <Logo />
        </header>
        <h1 className="mt-8 font-display text-2xl font-title leading-tight tracking-[-.03em] text-foreground sm:mt-10 sm:text-3xl">
          {intl.formatMessage({ id: "client_review.title", defaultMessage: "Review this post" })}
        </h1>
        <p className="mt-2 text-base text-muted-foreground">
          {intl.formatMessage({ id: "client_review.subtitle", defaultMessage: "Approve it, or say what to change." })}
        </p>

        {!ready ? (
          <div className="flex justify-center py-16" role="status">
            <Loader2 className="size-5 animate-spin text-muted-foreground" />
          </div>
        ) : (
          <>
            <AccountTabs accounts={accounts} active={active} onSelect={setActive} className="mt-6" tabClassName="max-sm:min-h-11" />
            <div
              role={accounts.length > 1 ? "tabpanel" : undefined}
              className="mt-4 rounded-2xl border border-line2 bg-panel p-4 sm:p-6"
            >
              {current && <AccountVersion key={active} account={current} />}
              {missing > 0 && (
                <p data-testid="client-review-media-missing" className="mt-4 text-sm text-foreground-tertiary">
                  {intl.formatMessage(
                    {
                      id: "client_review.media_missing",
                      defaultMessage: "{count, plural, one {A media file is} other {# media files are}} no longer available",
                    },
                    { count: missing },
                  )}
                </p>
              )}
            </div>

            <section aria-labelledby={`${formId}-comments`} className="mt-10">
              <h2 id={`${formId}-comments`} className="font-display text-lg font-title text-foreground">
                {intl.formatMessage(
                  { id: "client_review.comments_title", defaultMessage: "Comments{count, plural, =0 {} other { (#)}}" },
                  { count: review.comments.length },
                )}
              </h2>
              {review.comments.length > 0 && (
                <ul className="mt-3 space-y-2">
                  {review.comments.map((comment, index) => (
                    <CommentItem key={index} comment={comment} accounts={accounts} />
                  ))}
                </ul>
              )}

              <form onSubmit={(e) => { void send(e) }} className="mt-3 space-y-2" noValidate>
                <label htmlFor={`${formId}-body`} className="sr-only">
                  {intl.formatMessage({ id: "client_review.comment_label", defaultMessage: "Comment" })}
                </label>
                <Textarea
                  id={`${formId}-body`}
                  ref={boxRef}
                  data-testid="client-review-comment-box"
                  value={body}
                  onChange={(e) => { setBody(e.target.value); setCommentError(null) }}
                  placeholder={intl.formatMessage({ id: "client_review.comment_placeholder", defaultMessage: "Write a comment" })}
                  rows={3}
                  aria-invalid={over || undefined}
                  aria-describedby={over || body.length >= COUNT_FROM ? `${formId}-count` : undefined}
                />
                <div className="grid gap-2 sm:grid-cols-2">
                  <Select value={target} onValueChange={setTarget}>
                    <SelectTrigger
                      data-testid="client-review-comment-target"
                      aria-label={intl.formatMessage({ id: "client_review.comment_on", defaultMessage: "Comment on" })}
                      className="h-11 px-3 data-[size=default]:h-11 sm:data-[size=default]:h-10"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={WHOLE_POST}>{accountLabel(undefined, intl)}</SelectItem>
                      {accounts.map((account) => (
                        <SelectItem key={account.key} value={account.key}>{accountLabel(account, intl)}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <label className="block">
                    <span className="sr-only">
                      {intl.formatMessage({ id: "client_review.name_label", defaultMessage: "Your name" })}
                    </span>
                    <Input
                      data-testid="client-review-name"
                      value={name}
                      maxLength={NAME_MAX}
                      autoComplete="name"
                      onChange={(e) => setName(e.target.value)}
                      placeholder={intl.formatMessage({ id: "client_review.name_placeholder", defaultMessage: "Your name (optional)" })}
                      className="h-11 px-3 sm:h-10"
                    />
                  </label>
                </div>
                <div className="flex items-center gap-3">
                  <div className="min-w-0 flex-1 text-sm" aria-live="polite">
                    {commentError ? (
                      <span role="alert" className="text-block-text">{commentError}</span>
                    ) : (over || body.length >= COUNT_FROM) ? (
                      <span id={`${formId}-count`} className={cn(over ? "text-block-text" : "text-muted-foreground")}>
                        {intl.formatMessage(
                          { id: "client_review.count", defaultMessage: "{count, number} / {max, number}" },
                          { count: body.length, max: COMMENT_MAX },
                        )}
                      </span>
                    ) : null}
                  </div>
                  <Button type="submit" variant="outline" disabled={!canSend} className="h-11 sm:h-10">
                    {sending ? <Loader2 className="size-4 animate-spin" /> : <MessageSquareText className="size-4" />}
                    {intl.formatMessage({ id: "client_review.send", defaultMessage: "Send" })}
                  </Button>
                </div>
              </form>
            </section>
          </>
        )}
      </div>

      {/* The decision stays in reach on a phone, under the thumb. */}
      <div
        data-testid="client-review-decision"
        className="sticky bottom-0 z-10 border-t border-line2 bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur"
      >
        <div className="mx-auto flex max-w-xl flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:gap-3">
          <p className="min-w-0 flex-1 text-sm text-muted-foreground" aria-live="polite">
            {decisionError ? (
              <span role="alert" className="text-block-text">{decisionError}</span>
            ) : approved && review.decided_at ? (
              <DecidedStatus
                icon={<Check className="mt-0.5 size-4 shrink-0 text-spot-text" aria-hidden />}
                label={intl.formatMessage({ id: "client_review.status_approved", defaultMessage: "You approved this" })}
                iso={review.decided_at}
              />
            ) : changes && review.decided_at ? (
              <DecidedStatus
                icon={<PenLine className="mt-0.5 size-4 shrink-0 text-wait-text" aria-hidden />}
                label={intl.formatMessage({ id: "client_review.status_changes", defaultMessage: "You asked for changes" })}
                iso={review.decided_at}
              />
            ) : (
              intl.formatMessage({ id: "client_review.status_waiting", defaultMessage: "Not decided yet" })
            )}
          </p>
          <div className="grid grid-cols-2 gap-2 sm:flex">
            <Button
              type="button"
              variant="outline"
              data-testid="client-review-request-changes"
              aria-pressed={changes}
              disabled={!ready || !!deciding}
              onClick={() => { if (!changes) void decide("request_changes") }}
              className={cn("h-11 sm:h-10", changes && "border-foreground")}
            >
              {deciding === "request_changes" && <Loader2 className="size-4 animate-spin" />}
              {changes
                ? intl.formatMessage({ id: "client_review.changes_requested", defaultMessage: "Changes requested" })
                : intl.formatMessage({ id: "client_review.request_changes", defaultMessage: "Request changes" })}
            </Button>
            <Button
              type="button"
              variant="accent"
              data-testid="client-review-approve"
              aria-pressed={approved}
              disabled={!ready || !!deciding}
              onClick={() => { if (!approved) void decide("approve") }}
              className="h-11 sm:h-10"
            >
              {deciding === "approve" ? <Loader2 className="size-4 animate-spin" /> : approved && <Check className="size-4" />}
              {approved
                ? intl.formatMessage({ id: "client_review.approved", defaultMessage: "Approved" })
                : intl.formatMessage({ id: "client_review.approve", defaultMessage: "Approve" })}
            </Button>
          </div>
        </div>
      </div>
    </main>
  )
}
