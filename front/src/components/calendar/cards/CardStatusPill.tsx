"use client";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { partsOutLabel } from "@/lib/nextPart";
import type { NextPart } from "@/types/scheduled-post";
import { STATUS_ICON, cardStatusWord, type CardStatusKind } from "./cardStatus";

/**
 * A card's status as a word in a pill — Draft, Scheduled, Failed, Published —
 * in `PostStatusBadge`'s look (a hairline pill, the status's dot) with a
 * draft dashed as `CalendarDraftBadge` draws it; why on hover (`title`). The
 * posts list's preview card leads with it (a word a phone
 * reads, not an icon whose word only a hover shows).
 */
export function CardStatusPill({
  kind,
  title,
  failureCode,
  nextPart,
  className,
}: {
  kind: CardStatusKind;
  /** The status in full (`cardStatusTitle`): the hint and the label. */
  title: string;
  failureCode?: string | null;
  /** A publishing thread waiting for its next part: the pill says how far it got, its dot pulsing. */
  nextPart?: NextPart | null;
  className?: string;
}) {
  const intl = useIntl();
  const waiting = kind === "publishing" ? nextPart : null;
  const word = waiting ? partsOutLabel(waiting, intl) : cardStatusWord(kind, intl, failureCode);
  const sending = kind === "publishing" && !waiting;
  return (
    <Hint content={title === word ? null : title} tapToOpen={false}>
      <span
        data-testid="card-status-pill"
        data-status={kind}
        aria-label={title}
        className={cn(
          "inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-2 text-[12px] font-medium leading-none",
          kind === "draft" ? "border-dashed border-line2 text-dim" : "border-line2 text-foreground",
          kind === "failed" && "border-block-text/40 text-block-text",
          className,
        )}
      >
        {/* A scheduled post's dot pulses, as the calendar's scheduled icon does: it is on its way. */}
        <span
          aria-hidden
          // The box is its mark's size: a spinner larger than its box spills onto the word.
          className={cn("relative inline-grid shrink-0 place-items-center", sending ? "size-3" : "size-1.5")}
        >
          {(kind === "scheduled" || waiting) && (
            <span
              className="absolute inset-0 animate-ping rounded-full opacity-60 [animation-duration:2.4s] motion-reduce:hidden"
              style={{ backgroundColor: STATUS_ICON[kind].color }}
            />
          )}
          {sending ? (
            // Going out: a turning mark in place of the dot.
            <Loader2 className="size-3 animate-spin motion-reduce:animate-none" style={{ color: STATUS_ICON[kind].color }} />
          ) : (
            <i className="relative inline-block size-1.5 rounded-full" style={{ backgroundColor: STATUS_ICON[kind].color }} />
          )}
        </span>
        {word}
      </span>
    </Hint>
  );
}
