"use client"

import { ArrowUpRight } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { StatusDot, type StatusTone } from "@/components/studio/chassis"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { atHandle } from "@/lib/platformNames"
import type { SharedChatAction } from "@/services/chatShareLinks"
import { actionRows, type ActionLabel } from "./sharedChatMessages"

const TONE: Record<ActionLabel, StatusTone> = {
  draft_saved: "idle", scheduled: "wait", queued: "wait", moved: "wait", cancelled: "idle", archived: "idle",
  restored: "idle", publishing: "wait", published: "run", failed: "block", sent: "run", scheduled_cancelled: "idle",
}

function labelText(label: ActionLabel, { formatMessage }: IntlShape): string {
  switch (label) {
    case "draft_saved": return formatMessage({ id: "studio.receipt.draft_saved", defaultMessage: "Saved to drafts" })
    case "scheduled": return formatMessage({ id: "studio.receipt.scheduled", defaultMessage: "Scheduled" })
    case "queued": return formatMessage({ id: "studio.receipt.queued", defaultMessage: "Queued" })
    case "moved": return formatMessage({ id: "studio.receipt.moved", defaultMessage: "Moved" })
    case "cancelled": return formatMessage({ id: "studio.receipt.cancelled", defaultMessage: "Cancelled" })
    case "archived": return formatMessage({ id: "shared_chat.action_archived", defaultMessage: "Archived" })
    case "restored": return formatMessage({ id: "shared_chat.action_restored", defaultMessage: "Restored" })
    case "publishing": return formatMessage({ id: "studio.receipt.publishing", defaultMessage: "Publishing" })
    case "published": return formatMessage({ id: "studio.receipt.published", defaultMessage: "Published" })
    case "failed": return formatMessage({ id: "studio.receipt.failed", defaultMessage: "Didn't publish" })
    case "sent": return formatMessage({ id: "shared_chat.action_sent", defaultMessage: "Sent to publish" })
    case "scheduled_cancelled":
      return formatMessage({ id: "shared_chat.action_scheduled_cancelled", defaultMessage: "Scheduled, then cancelled" })
  }
}

/** What a reply did with the chat's posts: one row each, its live post a link away. */
export function SharedChatActions({ actions, onOpenPost }: {
  actions: SharedChatAction[]
  /** Shows the post a row is about, beside the chat or in the Posts tab. */
  onOpenPost: (number: number) => void
}) {
  const intl = useIntl()
  const rows = actionRows(actions)
  if (rows.length === 0) return null
  return (
    <ul data-testid="shared-chat-actions" className="my-3 w-full max-w-xl divide-y divide-line rounded-xl border border-line2 bg-card text-sm">
      {rows.map((row) => (
        <li key={row.key} className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-0.5 px-3.5 py-1.5">
          <span className="flex items-center gap-2 font-medium text-ink">
            <StatusDot tone={TONE[row.label]} />
            {labelText(row.label, intl)}
            {row.count > 1 && (
              <span className="font-normal text-dim">
                {intl.formatMessage({ id: "shared_chat.action_posts", defaultMessage: "{count, plural, one {# post} other {# posts}}" }, { count: row.count })}
              </span>
            )}
          </span>
          {row.at && (
            <time suppressHydrationWarning dateTime={row.at} className="text-dim tabular-nums">
              {intl.formatDate(row.at, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
            </time>
          )}
          {row.accounts.map((account, index) => (
            <span key={index} className="flex min-w-0 items-center gap-1.5 text-dim">
              <PlatformAvatar platform={account.platform ?? null} avatarUrl={account.avatar_url ?? null} username={account.handle ?? null} displayName={account.display_name ?? null} size={20} className="size-5" />
              <span className="truncate">{atHandle(account.handle, account.platform, account.display_name, account.handle_prefix)}</span>
            </span>
          ))}
          <span className="ml-auto flex items-center gap-3">
            {row.post !== null && (
              <button
                type="button"
                onClick={() => onOpenPost(row.post!)}
                className="rounded-sm py-1 text-ink underline decoration-line2 underline-offset-4 outline-none hover:decoration-ink focus-visible:ring-2 focus-visible:ring-ring [@media(hover:none)]:min-h-11"
              >
                {intl.formatMessage({ id: "shared_chat.post_n", defaultMessage: "Post {number}" }, { number: row.post })}
              </button>
            )}
            {row.url && (
              <a
                href={row.url}
                target="_blank"
                rel="noopener noreferrer nofollow"
                className="inline-flex items-center gap-1 rounded-sm py-1 font-medium text-spot-text underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring [@media(hover:none)]:min-h-11"
              >
                {intl.formatMessage({ id: "shared_chat.live_post", defaultMessage: "View live" })}
                <ArrowUpRight className="size-3.5" aria-hidden />
              </a>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}
