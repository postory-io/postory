/**
 * Number and timestamp formatting for the account feed.
 *
 * A leaf on purpose: the profile header, the post rows and the coverage
 * line all need these, and every one of them is imported BY the view — so the
 * helpers must not live in a module that imports them back.
 */

import type { IntlShape } from "react-intl";
import { networkName } from "@/lib/capabilities";
import type { ConnectorDetailResponse } from "@/types/connector";

/** `5.9K` / `…` — a compact count in the app locale. */
export function formatNumber(n: number, locale = "en"): string {
  return new Intl.NumberFormat(locale, {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(n);
}

/** The plural basis for a count shown compact: "6K" / "…" reads as
 *  thousands, so the noun agrees with the thousands (uk "…"),
 *  not with the raw count's last digit ("…"). Below 1,000
 *  nothing is compacted, so the count is its own basis. */
export function compactPluralBasis(n: number): number {
  return n >= 1000 ? 1000 : n;
}

export type ProfileCountKey = "followers" | "following" | "posts";

/**
 * The profile counts a channel's detail carries, in the order shown: the
 * follower count always, following and posts where the network gave a number
 * (Instagram's, not a Page's; Bluesky's posts are not shown). One list: the
 * profile header shows these and «What we store» names them.
 */
export function profileCounts(
  platform: string,
  insights: ConnectorDetailResponse["profile_insights"] | null | undefined,
): { key: ProfileCountKey; count: number }[] {
  if (!insights) return [];
  const out: { key: ProfileCountKey; count: number }[] = [];
  if (typeof insights.followers_count === "number") out.push({ key: "followers", count: insights.followers_count });
  if ("following_count" in insights && typeof insights.following_count === "number") {
    out.push({ key: "following", count: insights.following_count });
  }
  if ("posts_count" in insights && platform !== "bluesky" && typeof insights.posts_count === "number") {
    out.push({ key: "posts", count: insights.posts_count });
  }
  return out;
}

const AGE_UNITS = [
  { unit: "minute", ms: 60_000, below: 60 },
  { unit: "hour", ms: 3_600_000, below: 24 },
  { unit: "day", ms: 86_400_000, below: 7 },
  { unit: "week", ms: 604_800_000, below: 4 },
] as const;

/**
 * Compact relative age for a feed row: `now` · `12m` · `5h` · `3d` · `2w` · `Mar 3`,
 * in the app locale (`…` · `…` · `…` in Ukrainian).
 */
export function timeAgo(iso: string, intl: IntlShape): string {
  const diff = Date.now() - new Date(iso).getTime();
  if (diff < 60_000) {
    return intl.formatMessage({ id: "connectors.time.now", defaultMessage: "now" });
  }
  // English keeps X's own narrow `5d`; other languages read a spaced short unit.
  const unitDisplay = intl.locale.toLowerCase().startsWith("en") ? "narrow" : "short";
  for (const { unit, ms, below } of AGE_UNITS) {
    const value = Math.floor(diff / ms);
    if (value < below) {
      return new Intl.NumberFormat(intl.locale, { style: "unit", unit, unitDisplay }).format(value);
    }
  }
  return intl.formatDate(iso, { month: "short", day: "numeric" });
}

/**
 * The network a channel's links open on: its connection's platform, named as
 * in a sentence by the network catalog (`networkName`) — never guessed from a
 * link's host (an Instagram or Facebook link is no X link).
 */
export function networkOf(platform: string | null | undefined): string {
  return networkName(platform);
}

/** `Open on Instagram` — the channel's own network named, in the app locale. */
export function openOnLabel(intl: IntlShape, platform: string | null | undefined): string {
  return intl.formatMessage(
    { id: "connectors.post.open_on", defaultMessage: "Open on {network}" },
    { network: networkOf(platform) },
  );
}

/** `2 reposts + 1 quote-post` — the hover note on a count that folds quotes into reposts. */
export function repostsQuotesTitle(intl: IntlShape, reposts: number, quotes: number): string {
  return intl.formatMessage(
    {
      id: "connectors.profile.reposts_quotes",
      defaultMessage:
        "{reposts} {reposts, plural, one {repost} other {reposts}} + {quotes} {quotes, plural, one {quote-post} other {quote-posts}}",
    },
    { reposts, quotes },
  );
}
