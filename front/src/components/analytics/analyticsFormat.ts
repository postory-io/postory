import type { IntlShape } from "react-intl";

import { honestChange } from "@/components/cards/honestChange";
import type { AnalyticsOverview } from "@/services/analytics";

/** 1,284 · 12.9K — a figure as the tiles and lists show it. */
export function compactNumber(intl: IntlShape, n: number): string {
  return intl.formatNumber(n, { notation: "compact", maximumFractionDigits: 1 });
}

/** A local calendar day ("2026-11-03") as "Nov 3" in the page's language. */
export function shortDate(intl: IntlShape, isoDay: string): string {
  const d = new Date(`${isoDay.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return isoDay;
  return d.toLocaleDateString(intl.locale, { month: "short", day: "numeric", timeZone: "UTC" });
}

/**
 * A moment (an ISO timestamp, e.g. a post's `posted_at`) as "Nov 24" on the
 * user's calendar: the day in `tz` (the overview's `period.tz`, the zone the
 * backend buckets days in), else in the browser's zone.
 */
export function postDate(intl: IntlShape, isoStamp: string, tz?: string | null): string {
  const d = new Date(isoStamp);
  if (Number.isNaN(d.getTime())) return isoStamp;
  const opts: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };
  if (tz) {
    try {
      return d.toLocaleDateString(intl.locale, { ...opts, timeZone: tz });
    } catch {
      // An unknown zone (RangeError): the browser's own.
    }
  }
  return d.toLocaleDateString(intl.locale, opts);
}

/**
 * A local day with the month spelled out ("November 5", "…"), for a
 * date that ends a sentence: uk's short month ends in its own dot ("…"),
 * so the sentence's full stop doubled it.
 */
export function longDate(intl: IntlShape, isoDay: string): string {
  const d = new Date(`${isoDay.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return isoDay;
  return d.toLocaleDateString(intl.locale, { month: "long", day: "numeric", timeZone: "UTC" });
}

/** A local hour of the day (0–23) as the locale writes it: "14:00" or "2 PM". */
export function hourLabel(intl: IntlShape, hour: number): string {
  return new Date(Date.UTC(2020, 0, 1, hour)).toLocaleTimeString(intl.locale, {
    hour: "numeric",
    minute: intl.locale.startsWith("en") ? undefined : "2-digit",
    timeZone: "UTC",
  });
}

/** A post's media type (`x_imported_posts.media_type`) in words. */
export function mediaTypeLabel(intl: IntlShape, mediaType: string): string {
  switch (mediaType) {
    case "TEXT":
      return intl.formatMessage({ id: "analytics.format.text", defaultMessage: "Text" });
    case "IMAGE":
      return intl.formatMessage({ id: "analytics.format.image", defaultMessage: "Image" });
    case "VIDEO":
      return intl.formatMessage({ id: "analytics.format.video", defaultMessage: "Video" });
    case "CAROUSEL":
      return intl.formatMessage({ id: "analytics.format.carousel", defaultMessage: "Carousel" });
    default:
      return intl.formatMessage({ id: "analytics.format.other", defaultMessage: "Other" });
  }
}

export type ChangeKey = "items" | "views" | "engagement";

/**
 * The change a tile may show, or null for no badge. The backend sends null
 * when there is nothing to compare — including a previous period the held
 * history does not cover (`x_data/history_coverage`); Home's `honestChange`
 * then drops a 0 now and a window of fewer than 3 posts.
 */
export function tileChange(overview: AnalyticsOverview, key: ChangeKey): number | null {
  const current = key === "items" ? overview.totals.items : (overview.totals[key] ?? 0);
  return honestChange(current, overview.previous.change_pct[key] ?? null, overview.totals.items);
}

/** The first day Postory read any number for this account (posts or profile), or null. */
export function historyStart(overview: AnalyticsOverview): string | null {
  const days = [overview.history_since, overview.account.history_since].filter(
    (d): d is string => typeof d === "string" && d.length > 0,
  );
  if (days.length === 0) return null;
  return days.sort()[0];
}

/**
 * Nothing to show at all: no daily reading of the account yet and no post
 * in the period. The page then shows its empty state instead of zeros.
 */
export function overviewIsEmpty(overview: AnalyticsOverview): boolean {
  return historyStart(overview) === null && overview.totals.items === 0 && overview.top_posts.length === 0;
}

/** Posts of the period whose counts Postory never read: left out of every total, never a zero in it. */
export function unreadPosts(overview: AnalyticsOverview): number {
  return overview.excluded.no_metrics;
}

/** The period's first local day, from `period.since` (an ISO stamp in the user's zone). */
export function periodStartDay(overview: AnalyticsOverview): string {
  return overview.period.since.slice(0, 10);
}
