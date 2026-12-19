"use client"

import { Reply } from "lucide-react"
import { useIntl } from "react-intl"

import { cn } from "@/lib/utils"
import type { ReplyTarget } from "@/types/post"

/**
 * How much of the answered reply is shown inline. The clamp is CSS (two lines),
 * this is the belt: a 10k-character reply would still be 10k characters in the
 * DOM, and the full text is one click away on X.
 */
const TEXT_CAP = 140

/** A handle is 15 chars on X; the cap is defensive, not a validation. */
const AUTHOR_CAP = 40

/**
 * "This draft answers someone else's reply on X" — the one thing a post card,
 * a scheduled row and the browser-approval screen must say before a user
 * approves or publishes, because the copy alone ("Thanks! The scheduler does the
 * heavy lifting") reads as a stand-alone post.
 *
 * `author` and `text` are the TARGET's — third-party content snapshotted when
 * the reply was attached. So they are rendered as plain text through React and
 * nothing is ever linkified out of them: the only href on this line is `url`,
 * the permalink the backend stored, and it is dropped unless it is http(s) so a
 * `javascript:` value in a snapshot cannot become a clickable link.
 *
 * Renders nothing at all when the post has no reply target, so every existing
 * surface is byte-identical for an ordinary post.
 *
 * `compact` is the calendar's form: one truncating line, no quoted text and no
 * link. A mini post card is two lines tall inside a month cell and its whole
 * body is a click target, so the box, the second line and a nested anchor all
 * fight it — the marker there only has to say the card is an answer.
 */
export function ReplyTargetLine({
  replyTo,
  compact = false,
  className,
}: {
  replyTo?: ReplyTarget | null
  compact?: boolean
  className?: string
}) {
  const intl = useIntl()
  if (!replyTo) return null

  const author = replyTo.author?.trim().slice(0, AUTHOR_CAP)
  const quoted = replyTo.text?.trim()
  const text = quoted && quoted.length > TEXT_CAP ? `${quoted.slice(0, TEXT_CAP)}…` : quoted
  const linkable = /^https?:\/\//i.test(replyTo.url || "")
  const label = author
    ? intl.formatMessage(
        { id: "post_card.replying_to", defaultMessage: "Replying to @{author}" },
        { author },
      )
    : intl.formatMessage({
        id: "post_card.replying_to_unknown",
        defaultMessage: "Replying to a reply on X",
      })

  if (compact) {
    return (
      <div
        data-testid="reply-target-line"
        className={cn(
          "flex min-w-0 items-center gap-1 text-[11px] font-medium text-spot-text",
          className,
        )}
      >
        <Reply className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span className="min-w-0 truncate">{label}</span>
      </div>
    )
  }

  return (
    <div
      data-testid="reply-target-line"
      className={cn(
        "min-w-0 rounded-md border border-spot-text/20 bg-accent/5 px-2.5 py-1.5",
        className,
      )}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] font-medium text-spot-text">
        <Reply className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span className="min-w-0 break-words">{label}</span>
        {linkable && (
          <a
            href={replyTo.url}
            target="_blank"
            rel="noopener noreferrer"
            className="shrink-0 underline underline-offset-2 hover:text-spot-text"
            onClick={(event) => event.stopPropagation()}
          >
            {intl.formatMessage({
              id: "post_card.reply_view_on_x",
              defaultMessage: "View on X",
            })}
          </a>
        )}
      </div>
      {text && (
        <p className="mt-0.5 line-clamp-2 break-words text-[11px] leading-snug text-muted-foreground">
          {text}
        </p>
      )}
    </div>
  )
}
