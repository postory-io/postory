"use client"

import { CalendarClock, ExternalLink, Send } from "lucide-react"
import { useIntl } from "react-intl"

import { PostSourceBadge } from "@/components/calendar/cards/PostSourceBadge"
import { AutoPlugChip } from "@/components/post/AutoPlugChip"
import { platformLabel } from "@/components/post/scheduleRowInsight"
import { stoppedPartwayMessage } from "@/components/post/publishFailureMessage"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { atHandle } from "@/lib/platformNames"
import { isAgentWrite } from "@/lib/provenance"
import { resolvePostStatus } from "@/lib/postStatusStyle"
import { cn } from "@/lib/utils"
import type { AutoPlugRun, PublishedDelivery } from "@/types/post"
import { Hint } from "@/components/ui/tooltip"

/** The Publish now writers a person drives: the web composer, a Studio chat or session. */
const PUBLISH_NOW_SOURCES = new Set(["web", "chat", "session", "duplicate"])

/**
 * How a copy went out, or null when the row cannot say: an AI app or an API key
 * (`created_via` mcp / api, whichever table), else a scheduled row (a repeating
 * post's copy too), else a Publish now a person sent. A direct row written before
 * provenance was stamped (`created_via` null) gets no badge: it may have been an
 * AI app's, and no badge is better than a wrong one.
 */
export function publishedVia(d: Pick<PublishedDelivery, "kind" | "createdVia">): "agent" | "scheduled" | "publish_now" | null {
  if (isAgentWrite(d.createdVia)) return "agent"
  if (d.kind === "scheduled") return "scheduled"
  return d.createdVia && PUBLISH_NOW_SOURCES.has(d.createdVia) ? "publish_now" : null
}

/**
 * The Published card's strip: one line per copy that went out — the account,
 * when it went out (the viewer's time zone), how (Scheduled, Published now, the
 * AI app or API), a link to it on its platform when there is a live one, and
 * its Auto-plug (`AutoPlugChip`) when it has one, and that a thread stopped
 * part-way (the copy's own `failureCode`, either table).
 * Styled like the Scheduled tab's row chips (`ScheduleRowChip`) under the card.
 */
export function PublishedDeliveries({
  deliveries,
  plugRuns,
}: {
  deliveries: PublishedDelivery[]
  plugRuns?: AutoPlugRun[]
}) {
  const intl = useIntl()
  if (deliveries.length === 0) return null
  const st = resolvePostStatus("published")
  const StatusIcon = st.Icon

  return (
    <div
      data-testid="published-deliveries"
      className="rounded-b-xl border border-t-0 border-border bg-muted/30 px-3 py-2.5 -mt-[1px]"
    >
      <ul className="flex flex-col gap-2">
        {deliveries.map((d) => {
          const via = publishedVia(d)
          const plugRun = plugRuns?.find((run) => run.deliveryKind === d.kind && run.deliveryId === d.id)
          const stopped = stoppedPartwayMessage({ status: "published", ...d }, intl.formatMessage)
          const platform = platformLabel(d.platform)
          const when = intl.formatDate(new Date(d.publishedAt), {
            month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
          })
          return (
            <li
              key={`${d.kind}-${d.id}`}
              data-testid="published-delivery"
              className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] tabular-nums"
            >
              <Hint content={d.username || d.displayName ? atHandle(d.username, d.platform, d.displayName) : platform}>
                <span
                  data-testid={d.platformDeleted ? "published-delivery-deleted" : undefined}
                  className={cn(
                    "inline-flex max-w-full items-center gap-1.5 rounded-xl border pl-1 pr-2.5 py-1",
                    d.platformDeleted ? "border-line2 text-foreground-tertiary" : [st.badgeClass, st.borderClass],
                  )}
                >
                  <PlatformAvatar
                    platform={d.platform}
                    avatarUrl={d.avatarUrl}
                    username={d.username ?? ""}
                    displayName={d.displayName}
                    size={18}
                  />
                  {d.platformDeleted ? (
                    // Gone from its platform (Postory deleted it there): said, as the calendar's card says it.
                    <>
                      <i aria-hidden className="inline-block size-1.5 shrink-0 rounded-full bg-idle" />
                      <span>
                        {intl.formatMessage(
                          { id: "calendar.post_card.deleted_from_platform", defaultMessage: "Deleted from {platform}" },
                          { platform },
                        )}
                      </span>
                    </>
                  ) : (
                    <>
                      <StatusIcon className={cn("size-3 shrink-0", st.iconClass)} />
                      <time dateTime={d.publishedAt} className="text-ink">
                        {d.tiktokInbox
                          ? intl.formatMessage({ id: "published_card.tiktok_inbox_at", defaultMessage: "Sent to your TikTok inbox {date}" }, { date: when })
                          : intl.formatMessage({ id: "published_card.published_at", defaultMessage: "Published {date}" }, { date: when })}
                      </time>
                    </>
                  )}
                </span>
              </Hint>

              {via === "agent" && (
                <span data-testid="published-delivery-via" data-via={d.createdVia ?? undefined}>
                  <PostSourceBadge item={d} />
                </span>
              )}
              {via === "scheduled" && (
                <span data-testid="published-delivery-via" data-via="scheduled" className="inline-flex items-center gap-1 text-foreground-tertiary">
                  <CalendarClock className="size-3 shrink-0" aria-hidden />
                  {intl.formatMessage({ id: "published_card.via_scheduled", defaultMessage: "On schedule" })}
                </span>
              )}
              {via === "publish_now" && (
                <span data-testid="published-delivery-via" data-via="publish_now" className="inline-flex items-center gap-1 text-foreground-tertiary">
                  <Send className="size-3 shrink-0" aria-hidden />
                  {intl.formatMessage({ id: "published_card.via_publish_now", defaultMessage: "Published now" })}
                </span>
              )}

              {d.platformPostUrl && (
                <a
                  href={d.platformPostUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="published-delivery-link"
                  className="inline-flex min-h-8 items-center gap-1 text-foreground-tertiary underline-offset-2 hover:text-foreground hover:underline pointer-coarse:min-h-11"
                >
                  {intl.formatMessage({ id: "schedule_row.view_on", defaultMessage: "View on {platform}" }, { platform })}
                  <ExternalLink className="size-3 shrink-0" aria-hidden />
                </a>
              )}
              {plugRun && <AutoPlugChip run={plugRun} />}
              {stopped && (
                <span data-testid="published-delivery-stopped" className="basis-full text-block-text">
                  {stopped}
                </span>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
