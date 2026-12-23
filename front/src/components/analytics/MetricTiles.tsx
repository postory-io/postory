"use client";

import { useIntl } from "react-intl";

import { ChangePill } from "@/components/cards/ChangePill";
import { EYEBROW, FAINT, PILL_BROKEN, PILL_GOOD, PILL_NEUTRAL } from "@/components/cards/cardStyles";
import { cn } from "@/lib/utils";
import type { AnalyticsOverview } from "@/services/analytics";

import { compactNumber, periodStartDay, shortDate, tileChange, unreadPosts } from "./analyticsFormat";

interface Tile {
  key: string;
  label: string;
  value: string;
  /** A percent change on the previous period, or null for no badge. */
  change?: number | null;
  /** An absolute change (followers), signed, or null for none. */
  delta?: number | null;
  /** One quiet line under the figure. */
  note?: string | null;
}

/** The followers change as a pill: +8 / −3 / 0, words for screen readers. */
function DeltaPill({ value }: { value: number }) {
  const intl = useIntl();
  const abs = intl.formatNumber(Math.abs(value));
  const cls = value > 0 ? PILL_GOOD : value < 0 ? PILL_BROKEN : PILL_NEUTRAL;
  return (
    <span className={cn(cls, "tabular-nums")} data-testid="analytics-followers-delta">
      <span aria-hidden>
        {value > 0 ? "+" : value < 0 ? "−" : ""}
        {abs}
      </span>
      <span className="sr-only">
        {value > 0
          ? intl.formatMessage(
              {
                id: "analytics.tiles.followers_up",
                defaultMessage: "up {count, plural, one {# follower} other {# followers}} over the period",
              },
              { count: Math.abs(value) },
            )
          : value < 0
            ? intl.formatMessage(
                {
                  id: "analytics.tiles.followers_down",
                  defaultMessage: "down {count, plural, one {# follower} other {# followers}} over the period",
                },
                { count: Math.abs(value) },
              )
            : intl.formatMessage({
                id: "analytics.tiles.followers_flat",
                defaultMessage: "no change in followers over the period",
              })}
      </span>
    </span>
  );
}

/**
 * The period's headline figures. A change badge shows only when it is real:
 * the backend nulls it when the previous period is not covered by the held
 * history, and `tileChange` drops thin windows. Bluesky gives no views, so
 * its views tile and the rate over views are left out. A period whose posts
 * all wait for their first numbers has no figures: dashes, never zeros.
 */
export function MetricTiles({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const views = overview.views_available;
  const account = overview.account;
  const unread = overview.totals.items === 0 && unreadPosts(overview) > 0;
  // One reading, or none in this period: the last known count with its day, and no change.
  const followersSince = account.change == null && account.end_date
    ? intl.formatMessage(
        { id: "analytics.tiles.followers_read_on", defaultMessage: "As of {date}" },
        { date: shortDate(intl, account.end_date) },
      )
    : account.history_since && account.history_since > periodStartDay(overview)
      ? intl.formatMessage(
          { id: "analytics.tiles.followers_since", defaultMessage: "Change since {date}" },
          { date: shortDate(intl, account.history_since) },
        )
      : null;

  const tiles: Tile[] = [
    {
      key: "posts",
      label: intl.formatMessage({ id: "analytics.tiles.posts", defaultMessage: "Posts" }),
      value: unread ? "—" : compactNumber(intl, overview.totals.items),
      change: tileChange(overview, "items"),
    },
    // Bluesky counts no views: the tile is left out, not shown as a dash (plan).
    ...(views
      ? [
          {
            key: "views",
            label: intl.formatMessage({ id: "analytics.tiles.views", defaultMessage: "Views" }),
            value: unread ? "—" : compactNumber(intl, overview.totals.views ?? 0),
            change: tileChange(overview, "views"),
          },
        ]
      : []),
    {
      key: "engagement",
      label: intl.formatMessage({ id: "analytics.tiles.engagement", defaultMessage: "Engagements" }),
      value: unread ? "—" : compactNumber(intl, overview.totals.engagement),
      change: tileChange(overview, "engagement"),
    },
    ...(views
      ? [
          {
            key: "rate",
            label: intl.formatMessage({ id: "analytics.tiles.rate", defaultMessage: "Engagement rate" }),
            value:
              overview.averages.engagement_rate_pct == null
                ? "—"
                : intl.formatNumber(overview.averages.engagement_rate_pct / 100, {
                    style: "percent",
                    maximumFractionDigits: 1,
                  }),
          },
        ]
      : []),
    {
      key: "followers",
      label: intl.formatMessage({ id: "analytics.tiles.followers", defaultMessage: "Followers" }),
      value: account.end == null ? "—" : account.end < 10000 ? intl.formatNumber(account.end) : compactNumber(intl, account.end),
      delta: account.change,
      note:
        account.end == null
          ? intl.formatMessage({
              id: "analytics.tiles.followers_none",
              defaultMessage: "Read on the next profile refresh",
            })
          : followersSince,
    },
  ];

  return (
    <dl
      className={cn(
        "grid grid-cols-2 gap-px rounded-xl border border-line2 bg-line2 overflow-hidden",
        tiles.length === 5 ? "md:grid-cols-5" : tiles.length === 4 ? "md:grid-cols-4" : "md:grid-cols-3",
      )}
      data-testid="analytics-tiles"
    >
      {tiles.map((tile, i) => (
        <div
          key={tile.key}
          className={cn(
            "flex min-w-0 flex-col gap-2 bg-card px-4 py-4",
            // An odd last tile on a phone spans the row instead of leaving a hole.
            i === tiles.length - 1 && tiles.length % 2 === 1 && "col-span-2 md:col-span-1",
          )}
          data-testid={`analytics-tile-${tile.key}`}
        >
          <dt className={EYEBROW}>{tile.label}</dt>
          <dd className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className="font-display text-[26px] font-black leading-none tracking-[-0.04em] text-foreground">
              {tile.value}
            </span>
            {tile.change != null && <ChangePill value={tile.change} />}
            {tile.delta != null && <DeltaPill value={tile.delta} />}
          </dd>
          {tile.note && <dd className={cn("text-[12px] leading-snug", FAINT)}>{tile.note}</dd>}
        </div>
      ))}
    </dl>
  );
}
