"use client";

import { useIntl } from "react-intl";

import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { resolveClient } from "@/components/mcp/clientIdentity";
import { approvedByAgent, approvedSendAhead } from "@/lib/approvedDelivery";
import { cn } from "@/lib/utils";
import type { CalendarApprovedDelivery, CalendarPostItem } from "@/types/calendar";
import { Hint } from "@/components/ui/tooltip";

interface ApprovedDeliveryMarkerProps {
  /** Absent/null on a normal row — the marker then renders nothing at all. */
  approved: CalendarApprovedDelivery | null | undefined;
  /**
   * The row's status. The marker shows only while the approved send is still
   * ahead (`approvedSendAhead`); a cancelled, skipped or published row's chip
   * says what happened instead.
   */
  status: CalendarPostItem["status"];
  /**
   * `chip` — the accent pill with the app's name (week / Today cards).
   * `glyph` — the icon alone, label on hover and for a screen reader (month
   * cards, where a pill would be most of the row's width).
   */
  variant?: "chip" | "glyph";
  /** Also show the "sends this copy; your edit in Postory goes out instead" line. Needs a full card. */
  withNote?: boolean;
  /**
   * The row's thread parts already live (`CalendarPostItem.publishedPartCount`).
   * Above 0 the snapshot is the record of the live prefix and an edit never
   * releases it (`delivery_rearm.holds_published_parts`), so the note says the
   * rest goes out as approved instead.
   */
  publishedPartCount?: number;
  className?: string;
}

/**
 * The calendar's marker for a FROZEN delivery.
 *
 * A row an AI app scheduled sends the snapshot that call validated (
 * was: the copy approved in its preview), so
 * `calendarTimelineItems` already puts the APPROVED copy in `contentPreview` —
 * and without this the card showed that copy as if it were the draft: the user
 * could edit the draft, see the edit everywhere else, and still get the approved
 * text posted.
 *
 * The copy and the app logo (`AiClientLogo`) + `bg-accent/10 text-spot-text` pair are
 * deliberately the same as `post/ApprovedDeliveryNotice` and the post card's
 * "via {app}" chip —
 * one feature, one look — but the shape is not: a calendar card is 60px tall at
 * most, so the note is opt-in and the month view gets the glyph alone.
 */
export function ApprovedDeliveryMarker({
  approved,
  variant = "chip",
  status,
  withNote = false,
  publishedPartCount = 0,
  className,
}: ApprovedDeliveryMarkerProps) {
  const intl = useIntl();
  if (!approved || !approvedByAgent(approved) || !approvedSendAhead(status)) return null;

  const client = resolveClient({ kind: approved.clientKind, label: approved.clientLabel }, intl, "");
  const label = client.label
    ? intl.formatMessage(
        { id: "schedule_row.approved_via", defaultMessage: "Scheduled by {app}" },
        { app: client.label },
      )
    : intl.formatMessage({
        id: "schedule_row.approved_via_unknown",
        defaultMessage: "Scheduled by an AI agent",
      });

  if (variant === "glyph") {
    return (
      <Hint content={label} tapToOpen={false}>
        <span className={cn("inline-flex shrink-0 text-spot-text", className)} aria-label={label}>
          <AiClientLogo brandKey={client.brandKey} size="xs" />
        </span>
      </Hint>
    );
  }

  return (
    <div className={cn("flex min-w-0 flex-col gap-0.5", className)}>
      <span className="inline-flex max-w-full items-center gap-1 self-start bg-accent/10 px-1.5 py-0.5 text-[11px] text-spot-text">
        <AiClientLogo brandKey={client.brandKey} size="xs" />
        <span className="truncate">{label}</span>
      </span>
      {withNote && (
        <span className="min-w-0 truncate text-foreground-tertiary">
          {publishedPartCount > 0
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
      )}
    </div>
  );
}
