export const MINUTE_MS = 60_000;
export const HOUR_MS = 60 * MINUTE_MS;
export const DAY_MS = 24 * HOUR_MS;

export type ElapsedUnit = "minute" | "hour" | "day";

/**
 * A span as whole units of the largest unit under it — every relative-time
 * label in the app counts through here, so one instant reads the same age
 * everywhere. Truncated, never rounded: 2 days 17 hours is "2d", on Home's
 * cards ("Last scan 2d ago") and on the report and history rows ("2d ago")
 * alike. Home once rounded and said "3d" beside a report saying "2d" for the
 * same check. A negative span counts as its length.
 */
export function elapsed(ms: number): { amount: number; unit: ElapsedUnit } {
  const span = Math.abs(ms);
  if (span < HOUR_MS) return { amount: Math.floor(span / MINUTE_MS), unit: "minute" };
  if (span < DAY_MS) return { amount: Math.floor(span / HOUR_MS), unit: "hour" };
  return { amount: Math.floor(span / DAY_MS), unit: "day" };
}
