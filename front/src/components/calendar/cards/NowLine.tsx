"use client";
import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { formatClockAt } from "../timeFormat";

interface Props {
  /**
   * If provided, the line only renders when `now.getHours() === hour`.
   * If omitted, the line is always rendered (caller is responsible for placement).
   */
  hour?: number;
  /**
   * If false, the line never renders (e.g. not viewing today). The hook still
   * runs so component identity is stable.
   */
  active?: boolean;
  /** Show the current time in the hour gutter to the left of the line. */
  showMarker?: boolean;
  /** The time alone, for an hour gutter that stays in view while the days scroll past it. */
  markerOnly?: boolean;
}

/**
 * Self-contained "current time" indicator. Owns its own `now` state and ticks
 * every minute, so the parent timeline does not re-render for the marker.
 */
export function NowLine({ hour, active = true, showMarker = true, markerOnly = false }: Props) {
  const intl = useIntl();
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(new Date()), 60_000);
    return () => clearInterval(id);
  }, [active]);

  if (!active) return null;
  if (hour !== undefined && now.getHours() !== hour) return null;

  const minutePct = (now.getMinutes() / 60) * 100;

  const marker = "w-[50px] -translate-y-1/2 whitespace-nowrap rounded-md bg-spot-text px-0.5 py-0.5 text-center font-sans text-[10px] font-medium leading-4 tracking-tight tabular-nums text-background";
  if (markerOnly) {
    return (
      <span className={`pointer-events-none absolute right-0 mt-1 ${marker}`} style={{ top: `${minutePct}%` }}>
        {formatClockAt(now, intl.locale)}
      </span>
    );
  }

  return (
    <div
      className="pointer-events-none absolute -left-px right-0 z-10"
      style={{ top: `${minutePct}%` }}
    >
      <div className="relative flex h-2 items-center">
        {showMarker && (
          <span className={`absolute right-full top-1/2 ${marker}`}>
            {formatClockAt(now, intl.locale)}
          </span>
        )}
        <span className="flex-1 h-px bg-spot-text" />
      </div>
    </div>
  );
}
