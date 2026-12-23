"use client";
import { ExternalLink, Layers, PauseCircle, PenLine } from "lucide-react";
import { useIntl } from "react-intl";
import { LabelDot } from "@/components/labels/LabelChip";
import { scheduledFailureMessage, stoppedPartwayMessage } from "@/components/post/publishFailureMessage";
import { platformName } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";
import { heldLabel } from "../heldConnections";
import { ApprovedDeliveryMarker } from "./ApprovedDeliveryMarker";
import { RepeatNote } from "./RepeatNote";
import type { PostCardState } from "./usePostCardState";
import { Hint } from "@/components/ui/tooltip";

const GLYPH = "inline-flex shrink-0 items-center gap-0.5 text-faint";

/**
 * The card's small marks on one line — a thread's part count, an account with
 * its own copy, the post's tags as dots, a repeating series, copy approved in
 * an AI app, a held account. `words` spells the thread and variant marks out
 * where there is room (Week cards); a compact row keeps the glyphs. With
 * `notes` the card spells the rest out as lines (`CardNotes`, Day), so the
 * line keeps only the thread and variant marks.
 */
export function CardGlyphs({
  item,
  state,
  words = false,
  notes = false,
  labelDots = true,
  className,
}: {
  item: CalendarPostItem;
  state: PostCardState;
  words?: boolean;
  notes?: boolean;
  /** Off where the card's top strip already reads the labels. */
  labelDots?: boolean;
  className?: string;
}) {
  const intl = useIntl();
  const parts = item.partCount ?? 0;
  const partsLabel = intl.formatMessage(
    { id: "calendar.card.thread_parts", defaultMessage: "{count, plural, one {# part} other {# parts}}" },
    { count: parts },
  );
  const variantLabel = intl.formatMessage({ id: "calendar.card.variant", defaultMessage: "Edited per channel" });
  const labels = notes || !labelDots ? [] : (item.labels ?? []);
  const held = !notes && state.isHeld && state.heldReason ? heldLabel(state.heldReason, intl) : null;
  const glyphs = [
    parts > 1 && (
      <Hint key="thread" content={words ? null : partsLabel} tapToOpen={false}>
        <span data-testid="card-thread-chip" className={GLYPH} aria-label={partsLabel}>
          <Layers className="size-3" aria-hidden />
          <span className="font-mono text-[10px] font-semibold">{words ? partsLabel : parts}</span>
        </span>
      </Hint>
    ),
    state.variants && (
      <Hint key="variant" content={words ? null : variantLabel} tapToOpen={false}>
        <span data-testid="card-variant-marker" className={cn(GLYPH, "min-w-0 shrink")} aria-label={variantLabel}>
          <PenLine className="size-3 shrink-0" aria-hidden />
          {words && <span className="truncate text-[10px]">{variantLabel}</span>}
        </span>
      </Hint>
    ),
    labels.length > 0 && (
      <Hint key="labels" content={labels.map((l) => l.name).join(", ")} tapToOpen={false}>
        <span className="inline-flex shrink-0 items-center gap-0.5">
          {labels.slice(0, 3).map((l) => (
            <LabelDot key={l.id} label={l} />
          ))}
        </span>
      </Hint>
    ),
    !notes && item.repeatInterval && <RepeatNote key="repeat" interval={item.repeatInterval} until={item.repeatUntil} iconOnly />,
    !notes && item.approvedDelivery && (
      <ApprovedDeliveryMarker key="approved" approved={item.approvedDelivery} status={item.status} variant="glyph" />
    ),
    held && (
      <Hint key="held" content={held} tapToOpen={false}>
        <span className={GLYPH} aria-label={held}>
          <PauseCircle className="size-3" />
        </span>
      </Hint>
    ),
  ].filter(Boolean);
  if (glyphs.length === 0) return null;
  return <div className={cn("flex min-w-0 items-center gap-1.5 overflow-hidden", className)}>{glyphs}</div>;
}

/**
 * The lines a Day card has room for: why it failed, that the copy is the one
 * approved in an AI app (and what an edit does to it), a held account, a
 * repeating series and the live post's link (its tags are the top strip's).
 */
export function CardNotes({ item, state }: { item: CalendarPostItem; state: PostCardState }) {
  const intl = useIntl();
  const failure =
    !state.unscheduled && item.status === "failed"
      ? scheduledFailureMessage(item.failureCode, item.mediaReason, intl.formatMessage)
      : stoppedPartwayMessage(item, intl.formatMessage);
  return (
    <>
      {failure && (
        <Hint content={failure} clipped tapToOpen={false}>
          <div className="truncate text-[11px] text-block-text">{failure}</div>
        </Hint>
      )}
      <ApprovedDeliveryMarker
        approved={item.approvedDelivery}
        status={item.status}
        withNote
        publishedPartCount={item.publishedPartCount}
        className="text-[11px]"
      />
      {state.isHeld && state.heldReason && (
        <div className="inline-flex items-center gap-1 truncate text-[11px] text-foreground-tertiary">
          <PauseCircle className="size-3 shrink-0" />
          {heldLabel(state.heldReason, intl)}
        </div>
      )}
      <RepeatNote interval={item.repeatInterval} until={item.repeatUntil} className="flex text-[11px]" />
      {state.viewUrl && (
        <a
          href={state.viewUrl}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => e.stopPropagation()}
          className="inline-flex items-center gap-1 self-start text-[11px] text-foreground-tertiary hover:text-spot-text"
        >
          <ExternalLink className="size-3" aria-hidden />
          {intl.formatMessage(
            { id: "schedule_row.view_on", defaultMessage: "View on {platform}" },
            { platform: platformName(item.socialConnectionPlatform, "account") },
          )}
        </a>
      )}
    </>
  );
}
