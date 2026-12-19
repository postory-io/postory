"use client";

import { useIntl } from "react-intl";

import { StatCard } from "@/components/cards/StatCard";
import { FAINT } from "@/components/cards/cardStyles";
import { cn } from "@/lib/utils";
import type { AnalyticsOverview } from "@/services/analytics";

import { mediaTypeLabel } from "./analyticsFormat";

/**
 * How each format did: posts of that kind (and their share of all posts) and
 * their average engagements per post, one ranked row each, the bar that average
 * against the best format's. Each figure names its unit, so no legend.
 */
export function FormatsSplit({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const title = intl.formatMessage({ id: "analytics.formats.title", defaultMessage: "Formats" });
  const rows = [...overview.formats].sort(
    (a, b) => (b.avg_engagement ?? 0) - (a.avg_engagement ?? 0) || b.items - a.items,
  );
  const top = Math.max(0, ...rows.map((r) => r.avg_engagement ?? 0));
  const total = rows.reduce((n, r) => n + r.items, 0);

  return (
    <StatCard title={title} tightHeader data-testid="analytics-formats">
      {rows.length === 0 ? (
        <p className={cn("px-5 pb-5 text-[13px]", FAINT)}>
          {intl.formatMessage({ id: "analytics.formats.none", defaultMessage: "No posts with counts in this period yet." })}
        </p>
      ) : (
        <ul className="flex flex-col gap-3 px-5 pb-5 pt-1">
          {rows.map((row) => {
            const avg = row.avg_engagement ?? 0;
            const share = total ? row.items / total : 0;
            return (
              <li key={row.media_type} className="flex flex-col gap-1.5" data-testid={`analytics-format-${row.media_type}`}>
                <div className="flex items-baseline justify-between gap-3 text-[13px]">
                  <span className="min-w-0 truncate font-medium text-foreground">
                    {mediaTypeLabel(intl, row.media_type)}
                    <span className="ml-2 font-normal text-muted-foreground">
                      {intl.formatMessage(
                        {
                          id: "analytics.formats.posts",
                          defaultMessage: "{items, plural, one {# post} other {# posts}} · {share} of all posts",
                        },
                        { items: row.items, share: intl.formatNumber(share, { style: "percent" }) },
                      )}
                    </span>
                  </span>
                  <span className="shrink-0 tabular-nums text-muted-foreground">
                    {intl.formatMessage(
                      { id: "analytics.formats.avg", defaultMessage: "{avg} engagements/post" },
                      { avg: intl.formatNumber(avg, { maximumFractionDigits: 1 }) },
                    )}
                  </span>
                </div>
                <span className="block h-2 w-full bg-panel" aria-hidden>
                  <span
                    className="block h-full rounded-r-[4px] bg-spot-text"
                    style={{ width: `${top > 0 ? Math.max(2, (avg / top) * 100) : 0}%` }}
                  />
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </StatCard>
  );
}
