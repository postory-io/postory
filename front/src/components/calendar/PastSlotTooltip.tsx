"use client";
import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";

type Pos = { x: number; y: number; fromTap?: boolean };

/**
 * Over a card or a control the slot is not what the pointer is on: no "can't add" there. Nor over
 * anything the cell does not hold in the DOM — a dialog or menu portaled to <body> from a card
 * still bubbles its React events to the cell.
 */
const onOwnTarget = (e: React.SyntheticEvent<HTMLElement>) =>
  !(e.target instanceof Node && e.currentTarget.contains(e.target)) ||
  (e.target instanceof Element &&
    !!e.target.closest('[data-testid="calendar-post-card"], [data-testid="post-peek"], button, a'));

interface Props {
  /** When true, show a cursor-following tooltip on hover; otherwise render the child as-is. */
  active: boolean;
  /** Tooltip text; defaults to "You can't add in the past". */
  label?: string;
  /** A single element (e.g. a calendar grid cell) used as the tooltip trigger. */
  children: React.ReactElement<React.HTMLAttributes<HTMLElement>>;
}

/**
 * Shows a small tooltip that follows the cursor while hovering a past calendar
 * slot that can't be added to, or lands at the tap point on touch. Renders the
 * child untouched when `active` is false so non-past cells keep their normal
 * behavior. The bubble is portaled to <body> so the grid's overflow clipping
 * doesn't hide it.
 */
export function PastSlotTooltip({ active, label, children }: Props) {
  const intl = useIntl();
  const [pos, setPos] = useState<Pos | null>(null);

  // A tap has no "leave" event, so the bubble it opened fades itself out.
  useEffect(() => {
    if (!pos?.fromTap) return;
    const t = setTimeout(() => setPos(null), 2200);
    return () => clearTimeout(t);
  }, [pos]);

  // Inactive, the child gets no "leave": a bubble left from before must not
  // come back when the slot turns active again.
  if (!active && pos) setPos(null);
  if (!active) return children;

  const childProps = children.props;
  const track = (e: React.MouseEvent<HTMLElement>) =>
    setPos(onOwnTarget(e) ? null : { x: e.clientX, y: e.clientY });
  const clear = () => setPos(null);

  const clone = React.cloneElement(children, {
    onMouseEnter: (e: React.MouseEvent<HTMLElement>) => {
      childProps.onMouseEnter?.(e);
      track(e);
    },
    onMouseMove: (e: React.MouseEvent<HTMLElement>) => {
      childProps.onMouseMove?.(e);
      track(e);
    },
    onMouseLeave: (e: React.MouseEvent<HTMLElement>) => {
      childProps.onMouseLeave?.(e);
      clear();
    },
    // Touch never hovers. A past slot can't be added to, so the tap has nothing
    // else to answer with — show the reason and fade it out on its own.
    onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
      childProps.onPointerDown?.(e);
      if (e.pointerType === "mouse" || onOwnTarget(e)) return;
      setPos({ x: e.clientX, y: e.clientY, fromTap: true });
    },
  });

  return (
    <>
      {clone}
      {pos &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            style={{
              // A tap near the right edge would push the bubble off-screen.
              left: Math.min(pos.x + 12, window.innerWidth - 200),
              top: pos.y + 16,
            }}
            className={cn(
              "pointer-events-none fixed z-[100] max-w-[240px] rounded-lg bg-primary px-2 py-1",
              "text-[11px] text-primary-foreground"
            )}
          >
            {label ??
              intl.formatMessage({ id: "calendar.cell.past_slot", defaultMessage: "You can't add in the past" })}
          </div>,
          document.body
        )}
    </>
  );
}
