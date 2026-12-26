/**
 * The words of the quiet channel-data chip (`AccountSourceChip`): «…»
 * when the channel's data the reply read was last refreshed,
 * in the viewer's zone and language (`connectors/data/refreshTime`, the channel card's
 * own day and clock).
 */
import type { IntlShape } from "react-intl";

import { clockTime, shortDay } from "@/components/connectors/data/refreshTime";

/** «…» / "updated Nov 21, 2:32 PM"; "" without a stamp. */
export function updatedLabel(intl: IntlShape, iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso || Number.isNaN(new Date(iso).getTime())) return "";
  return intl.formatMessage(
    { id: "studio.source.updated", defaultMessage: "updated {date}, {time}" },
    { date: shortDay(intl, iso, now), time: clockTime(intl, iso) },
  );
}

/** «…» / "Oct 1 – 31, 2026"; one day alone when both are it. The days are calendar days
 * (YYYY-MM-DD), so they are read and written in UTC: the viewer's zone would move them by one. */
export function spanLabel(intl: IntlShape, since: string, until: string): string {
  const [from, to] = [since, until].map((day) => new Date(`${day}T00:00:00Z`));
  if (Number.isNaN(from.getTime()) || Number.isNaN(to.getTime())) return `${since} – ${until}`;
  return intl.formatDateTimeRange(from, to, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

/** The oldest stamp among the sources (the data the reply leaned on is at least that old). */
export function oldestStamp(stamps: (string | null | undefined)[]): string | null {
  let oldest: string | null = null;
  for (const stamp of stamps) {
    if (!stamp || Number.isNaN(new Date(stamp).getTime())) continue;
    if (oldest === null || new Date(stamp).getTime() < new Date(oldest).getTime()) oldest = stamp;
  }
  return oldest;
}

/**
 * The chip's line: one channel — «…», several — «…»;
 * then «…» when the refresh time is known.
 */
export function chipLabel(
  intl: IntlShape,
  handles: string[],
  stamps: (string | null | undefined)[],
  now: number = Date.now(),
): string {
  const head =
    handles.length === 1 && handles[0]
      ? intl.formatMessage({ id: "studio.source.chip_account", defaultMessage: "Channel data {handle}" }, { handle: handles[0] })
      : intl.formatMessage({ id: "studio.source.chip", defaultMessage: "Your channel data" });
  const updated = updatedLabel(intl, oldestStamp(stamps), now);
  return updated ? `${head} · ${updated}` : head;
}
