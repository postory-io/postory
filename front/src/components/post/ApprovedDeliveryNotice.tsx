"use client"

import { useIntl } from "react-intl"

import { AiClientLogo } from "@/components/mcp/AiClientLogo"
import { resolveClient } from "@/components/mcp/clientIdentity"
import { approvedByAgent, approvedSendAhead } from "@/lib/approvedDelivery"
import { cn } from "@/lib/utils"
import type { ScheduledPost } from "@/types/scheduled-post"

interface ApprovedDeliveryNoticeProps {
  row: Pick<ScheduledPost, "approvedDelivery" | "publishedPartCount" | "status">
  /** Also show the approved copy itself, for a surface that has room for it. */
  showCopy?: boolean
  className?: string
}

/**
 * Says a delivery is frozen: an AI app scheduled this exact copy (
 * one call, no preview — was: the copy the user approved in its preview), so
 * that is what goes out even if the AI app has edited the draft since. The
 * owner's own edit in Postory releases the freeze and goes out instead,
 * which is what the note says — except on a row with thread parts
 * already live: that snapshot is the record of the live prefix, an edit never
 * releases it (`delivery_rearm.holds_published_parts`), and the note says so.
 *
 * Renders nothing for a normal (web-created) row, where the draft IS the send,
 * or a TikTok row the user confirmed in Postory (`approvedByAgent`),
 * nor once the approved send is no longer ahead (`approvedSendAhead`: a
 * cancelled, skipped or published row) — so it can sit unconditionally in any
 * scheduled-row surface.
 *
 * The app is named only when its grant still resolves to a registered name;
 * otherwise it reads "an AI app" rather than inventing one. Only MCP rows carry a
 * snapshot (`parts_confirmed_at`), so a web-scheduled row never reads "Scheduled by". A known app gets
 * its product name and logo (`resolveAiClient`: "Claude Code (postory-local)"
 * reads "Claude Code"). The logo and accent chip are the same pair the calendar
 * marker and the post card's "via {app}" chip use, so those screens read as one
 * feature.
 */
export function ApprovedDeliveryNotice({
  row,
  showCopy = false,
  className,
}: ApprovedDeliveryNoticeProps) {
  const intl = useIntl()
  const approved = row.approvedDelivery
  if (!approved || !approvedByAgent(approved) || !approvedSendAhead(row.status)) return null

  const client = resolveClient({ kind: approved.clientKind, label: approved.clientLabel }, intl, "")
  const label = client.label
    ? intl.formatMessage(
        { id: "schedule_row.approved_via", defaultMessage: "Scheduled by {app}" },
        { app: client.label },
      )
    : intl.formatMessage({
        id: "schedule_row.approved_via_unknown",
        defaultMessage: "Scheduled by an AI agent",
      })

  const copy = approved.content ?? approved.parts[0]?.content ?? ""

  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <span className="inline-flex max-w-full items-center gap-1 self-start bg-accent/10 px-2 py-0.5 text-[11px] text-spot-text">
        <AiClientLogo brandKey={client.brandKey} size="xs" />
        <span className="truncate">{label}</span>
      </span>
      <span className="text-[11px] text-muted-foreground">
        {(row.publishedPartCount ?? 0) > 0
          ? intl.formatMessage({
              id: "schedule_row.approved_note_live",
              defaultMessage:
                "Part of this is already live. The rest goes out as approved, and editing the post won’t change it.",
            })
          : intl.formatMessage({
              id: "schedule_row.approved_note",
              defaultMessage:
                "Sends this copy as scheduled. Edit the post here in Postory and your edit goes out instead.",
            })}
      </span>
      {showCopy && copy && (
        <div className="min-w-0 rounded-md border border-border bg-muted/40 px-2 py-1.5">
          <span className="block text-[11px] font-medium text-muted-foreground">
            {intl.formatMessage({
              id: "schedule_row.approved_copy_label",
              defaultMessage: "Will send",
            })}
          </span>
          <p className="mt-0.5 whitespace-pre-wrap break-words text-xs text-foreground">
            {copy}
          </p>
          {approved.parts.length > 1 && (
            <span className="mt-1 block text-[10px] text-muted-foreground">
              {intl.formatMessage(
                {
                  id: "schedule_row.approved_part_count",
                  defaultMessage: "{count} parts to send",
                },
                { count: approved.parts.length },
              )}
            </span>
          )}
        </div>
      )}
    </div>
  )
}
