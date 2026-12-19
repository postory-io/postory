"use client";
import { useEffect, useState } from "react";

/**
 * The current time, resolved on the client after mount (`null` before).
 *
 * Pastness (which calendar slots/days have elapsed) and the Today grid's
 * rotation depend on the wall clock. Computing that during SSR / first hydration
 * would mismatch the server clock and trip React hydration warnings, so callers
 * treat `null` as "nothing is past yet" and only apply past styling once this
 * resolves on the client.
 *
 * Ticks every `tickMs` (default 60s) so time-dependent UI stays live without a
 * reload: reminders flip to overdue at their time, relative times advance, and
 * elapsed slots/days grey out. A minute is coarse enough that re-rendering a
 * calendar view on each tick is cheap. Pass `tickMs = 0` to resolve once on mount
 * without ticking (the live red "now" line is still owned separately by NowLine).
 */
export function useClientNow(tickMs: number = 60_000): Date | null {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    if (!tickMs) return;
    const id = setInterval(() => setNow(new Date()), tickMs);
    return () => clearInterval(id);
  }, [tickMs]);
  return now;
}
