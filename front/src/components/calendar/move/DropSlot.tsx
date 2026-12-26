"use client";
import type { HTMLAttributes, ReactNode } from "react";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import { PastSlotTooltip } from "../PastSlotTooltip";
import { moveLabel } from "./moveLabel";
import { refused, slotKey, useAnyMoving, useSlotTarget, type MoveTarget } from "./moveStore";

/** A diagonal stripe: the one place the calendar draws a texture, a refused drop. */
const STRIPES =
  "bg-[repeating-linear-gradient(135deg,color-mix(in_srgb,var(--foreground)_9%,transparent)_0_6px,transparent_6px_12px)]";

/**
 * A calendar cell a card can be moved to: a Week/Day hour (`hour` set) or a
 * Month day. While a card is over it, it shows where the card would land — a
 * ghost with the new time at that minute — or, in the past, a striped "Past".
 */
export function DropSlot({
  date,
  hour,
  past,
  className,
  children,
  ...rest
}: {
  date: string;
  hour: number | null;
  past: boolean;
  children: ReactNode;
} & Omit<HTMLAttributes<HTMLDivElement>, "children">) {
  const target = useSlotTarget(slotKey({ date, hour }));
  const accepting = !!target && !refused(target);
  // While a card is held the cells answer with the ghost or "Past" instead.
  const moving = useAnyMoving();
  return (
    <PastSlotTooltip active={past && !moving}>
      <div
        data-testid="calendar-slot"
        data-date={date}
        data-hour={hour ?? undefined}
        data-past={past}
        data-dragover={accepting}
        data-refused={(target && refused(target)) || undefined}
        {...rest}
        className={cn(
          className,
          accepting && "ring-1 ring-inset ring-spot-text bg-spot/[0.06]",
          // The cell's "+ post" would sit under the ghost.
          target && "[&_[data-testid=calendar-cell-add]]:hidden",
        )}
      >
        {children}
        {target && <SlotGhost target={target} byHour={hour !== null} />}
      </div>
    </PastSlotTooltip>
  );
}

function SlotGhost({ target, byHour }: { target: MoveTarget; byHour: boolean }) {
  const intl = useIntl();
  if (refused(target)) {
    return (
      <div
        data-testid="calendar-drop-past"
        data-gap={target.gap || undefined}
        className={cn("pointer-events-none absolute inset-0 z-20 grid place-items-center", STRIPES)}
      >
        <span className="rounded-md border border-line2 bg-background px-1.5 py-0.5 text-[11px] font-medium text-dim">
          {target.gap
            ? intl.formatMessage({ id: "calendar.move.gap", defaultMessage: "Clocks skip this time" })
            : intl.formatMessage({ id: "calendar.move.past", defaultMessage: "Past" })}
        </span>
      </div>
    );
  }
  // An hour cell places the ghost at its minute; a Month day at the cell's foot.
  const top = byHour ? `min(${(target.at.getMinutes() / 60) * 100}%, 100% - 1.625rem)` : undefined;
  return (
    <div
      data-testid="calendar-drop-ghost"
      style={top === undefined ? undefined : { top }}
      className={cn(
        "pointer-events-none absolute inset-x-1 z-20 flex h-6 items-center rounded-md border border-dashed border-spot-text bg-background/90 px-1.5 font-mono text-[11px] font-medium tabular-nums text-spot-text shadow-card",
        // A tablet's narrow column takes the day and the hour in two lines.
        "pointer-coarse:h-auto pointer-coarse:min-h-6 pointer-coarse:leading-tight",
        byHour ? "-translate-y-px" : "bottom-1",
      )}
    >
      {moveLabel(target.at, intl)}
    </div>
  );
}
