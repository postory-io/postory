"use client";
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Clock3, Plus } from "lucide-react";
import { useCalendarGate } from "@/contexts/CalendarGateContext";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { formatClock } from "./timeFormat";
import { clearActiveCell, isRevealTapClick, useCellTapReveal } from "./useCellTapReveal";

interface CellAddButtonsProps {
  onAddPost: (time?: string) => void;
  /** Only hourly cells offer minute choices; day/month cells stay unchanged. */
  slot?: { date: string; hour: number; now: Date | null };
  /**
   * Whether the cell already holds cards. Empty cells center the buttons;
   * filled cells tuck them into a slim bottom strip so the cards above stay
   * visible and clickable.
   */
  hasItems?: boolean;
  /** Layout density. "compact" for week/month cells, "regular" for day. */
  size?: "compact" | "regular";
  /** Extra classes for the positioning container. */
  className?: string;
}

/** Below this cell width the minute chevron goes (hovering the button still
 *  opens the minute picker) and the button closes its own border. */
const NARROW_HIDDEN = "@max-[9rem]:hidden";
const NARROW_WHOLE = "@max-[9rem]:rounded-r-md @max-[9rem]:border-r";

/** Hover-out grace before the picker closes (a diagonal path, a shaky hand). */
const CLOSE_DELAY_MS = 300;
/** The picker's gap to its button (sideOffset), and an invisible strip that
 *  fills it on whichever side Radix placed the picker (above, or below when a
 *  top row flips it), so the pointer never leaves both on its way across;
 *  its 7px is the gap plus the picker's 1px border. */
const PICKER_GAP = 6;
const HOVER_BRIDGE =
  "relative before:absolute before:inset-x-0 before:h-[7px] data-[side=top]:before:top-full data-[side=bottom]:before:bottom-full";

/**
 * Hover-revealed "+ Post" affordance over a timeline cell. Shown on
 * every cell (empty or filled) so adding is always one hover away. On touch,
 * where there is no hover, a tap on the cell's empty area reveals it
 * (`useCellTapReveal`: one active cell at a time).
 *
 * Layout:
 * - empty cell: buttons centered in the cell.
 * - filled cell: buttons sit in the reserved bottom gutter (the views pad the
 *   cell bottom when it has items), so the cards above stay fully visible. They
 *   never sit ON TOP of a card's body.
 *
 * The container is `pointer-events-none` — only the controls capture clicks —
 * so hovering a filled cell never blocks clicking a card to edit it.
 *
 * Uses `invisible`→`visible` (not just opacity) so the controls stay out
 * of the keyboard tab order until the cell is hovered or tapped — otherwise a
 * week grid would add hundreds of phantom tab stops. Keyboard users add via the
 * header "+" menu or the floating FAB instead.
 *
 * The parent cell must carry `group/slot relative`.
 */
export function CellAddButtons(props: CellAddButtonsProps) {
  // Locked (calendar not on the plan): hide the hover
  // add-affordances entirely. They only appear on hover over an empty slot, so
  // a disabled version is just an invisible dead zone — the FAB and the header
  // "+" carry the gated path and explain why.
  const { locked } = useCalendarGate();
  if (locked) return null;
  return <CellAddButtonsShown {...props} />;
}

function CellAddButtonsShown({
  onAddPost,
  hasItems = false,
  size = "compact",
  className,
  slot,
}: CellAddButtonsProps) {
  const intl = useIntl();
  const ref = useRef<HTMLDivElement>(null);
  const tapped = useCellTapReveal(ref);
  const [open, setOpen] = useState(false);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pinned = useRef(false);
  const contentRef = useRef<HTMLDivElement>(null);
  const lastTrigger = useRef<HTMLButtonElement | null>(null);
  // The picker is anchored to the button pair that opened it, not to the whole
  // cell: anchored to the cell it sat a cell-half above the button, and the
  // pointer, crossing that empty strip, outran the close delay.
  const anchorEl = useRef<HTMLElement | null>(null);
  const cancelClose = () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
    closeTimer.current = null;
  };
  useEffect(() => () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
  }, []);
  const leavePicker = () => {
    if (pinned.current) return;
    cancelClose();
    closeTimer.current = setTimeout(() => setOpen(false), CLOSE_DELAY_MS);
  };
  const showPicker = (anchor: HTMLElement | null, focus = false) => {
    if (!slot) return;
    cancelClose();
    if (anchor) anchorEl.current = anchor;
    pinned.current = focus;
    setOpen(true);
    if (focus) requestAnimationFrame(() => contentRef.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus());
  };
  const choose = (time?: string) => {
    cancelClose();
    setOpen(false);
    pinned.current = false;
    clearActiveCell();
    onAddPost(time);
  };
  const postLabel = intl.formatMessage({ id: "calendar.cell.add_post", defaultMessage: "Add post" });
  const isRegular = size === "regular";
  const btn = cn(
    "pointer-events-auto inline-flex items-center gap-1 rounded-md border border-border/60 bg-card font-medium text-foreground-tertiary hover:text-foreground hover:bg-background-secondary transition-colors",
    // Under a finger the button is drawn larger, in the gutter a filled cell keeps for it.
    "tap-target pointer-coarse:px-2.5 pointer-coarse:py-1 pointer-coarse:text-xs",
    isRegular ? "px-2 py-1 text-[11px]" : "px-1.5 py-0.5 text-[10px]"
  );
  const iconCls = isRegular ? "size-3.5" : "size-3";
  return (
    <Popover open={open} onOpenChange={(next) => { if (!next) { cancelClose(); setOpen(false); pinned.current = false; } }}>
    <PopoverAnchor virtualRef={anchorEl} />
    <div
      ref={ref}
      data-testid="calendar-cell-add"
      data-active={tapped || open || undefined}
      className={cn(
        // A size container that wraps: in a narrow cell (a 1280px week's
        // Sunday) the minute chevron goes rather than the button running past
        // the cell's edge (NARROW below).
        "@container pointer-events-none absolute z-10 flex flex-wrap content-center items-center gap-1.5",
        "opacity-0 invisible transition-opacity",
        "group-hover/slot:opacity-100 group-hover/slot:visible",
        "data-[active=true]:opacity-100 data-[active=true]:visible",
        // Filled cells reserve a bottom gutter (see the views) so the buttons sit
        // in free space below the cards — no overlap, nothing masked.
        hasItems ? "inset-x-0 bottom-0 pb-1" : "inset-0",
        "justify-center px-1",
        className
      )}
    >
      <div
          className="pointer-events-auto inline-flex"
          onPointerEnter={(e) => { if (e.pointerType === "mouse") showPicker(e.currentTarget); }}
          onPointerLeave={leavePicker}
        >
          <button
            type="button"
            aria-label={postLabel}
            onKeyDown={(e) => {
              if (slot && e.key === "ArrowDown") {
                e.preventDefault();
                lastTrigger.current = e.currentTarget;
                showPicker(e.currentTarget.parentElement, true);
              }
            }}
            onClick={(e) => {
              e.stopPropagation();
              if (isRevealTapClick()) return;
              choose();
            }}
            className={cn(btn, slot && "rounded-r-none border-r-0", slot && NARROW_WHOLE, open && "bg-background-secondary text-foreground")}
          >
            <Plus className={cn(iconCls, "shrink-0")} />
            {intl.formatMessage({ id: "calendar.cell.post", defaultMessage: "Post" })}
          </button>
          {slot && (
            <button
              type="button"
              aria-label={intl.formatMessage({ id: "calendar.cell.post_time", defaultMessage: "Choose time for post" })}
              aria-expanded={open}
              aria-haspopup="dialog"
              onClick={(e) => {
                e.stopPropagation();
                if (isRevealTapClick()) return;
                lastTrigger.current = e.currentTarget;
                showPicker(e.currentTarget.parentElement, true);
              }}
              className={cn(btn, "rounded-l-none px-1", NARROW_HIDDEN, open && "bg-background-secondary text-foreground")}
            >
              <ChevronDown className="size-3" />
            </button>
          )}
      </div>
    </div>
    {slot && (
      <PopoverContent
        ref={contentRef}
        side="top"
        align="center"
        sideOffset={PICKER_GAP}
        collisionPadding={12}
        aria-label={postLabel}
        className={cn("w-[252px] max-w-[calc(100vw-24px)] p-3", HOVER_BRIDGE)}
        onOpenAutoFocus={(e) => e.preventDefault()}
        onCloseAutoFocus={(e) => e.preventDefault()}
        onEscapeKeyDown={() => lastTrigger.current?.focus()}
        onPointerEnter={cancelClose}
        onPointerLeave={leavePicker}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-2.5 flex items-center gap-2 text-xs font-medium text-foreground-secondary">
          <Clock3 className="size-3.5 text-foreground-tertiary" />
          {postLabel}
          <span className="ml-auto font-mono text-[10px] text-foreground-tertiary">
            {intl.formatMessage({ id: "calendar.cell.minute_step", defaultMessage: "10 min" })}
          </span>
        </div>
        <div className="grid grid-cols-3 gap-1.5">
          {[0, 10, 20, 30, 40, 50].map((minute) => {
            const time = `${String(slot.hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
            const elapsed = !!slot.now && new Date(`${slot.date}T${time}:00`) <= slot.now;
            return (
              <button
                key={time}
                type="button"
                disabled={elapsed}
                data-time={time}
                onClick={() => choose(time)}
                className={cn(
                  "min-h-9 pointer-coarse:min-h-11 rounded-lg border bg-background px-1 py-2 font-mono text-[11px] tabular-nums text-foreground transition-colors hover:border-foreground hover:bg-foreground hover:text-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground disabled:pointer-events-none disabled:opacity-30",
                  minute === 0 ? "border-foreground" : "border-border/60"
                )}
              >
                {formatClock(time, intl.locale)}
              </button>
            );
          })}
        </div>
      </PopoverContent>
    )}
    </Popover>
  );
}
