"use client";

import { useIntl } from "react-intl";
import { Bar, BarChart, CartesianGrid, Cell, XAxis, YAxis } from "recharts";

import { StatCard } from "@/components/cards/StatCard";
import { FAINT } from "@/components/cards/cardStyles";
import { ChartContainer, ChartTooltip, type ChartConfig } from "@/components/ui/chart";
import { cn } from "@/lib/utils";
import type { AnalyticsHour, AnalyticsOverview } from "@/services/analytics";

import { hourLabel } from "./analyticsFormat";

/** Fewer posts than this in an hour and its average is not ranked (`performance.MIN_BUCKET`). */
export const MIN_HOUR_POSTS = 3;
const RANKED = "var(--spot-text)";
const THIN = "var(--chart-muted)";

interface HourBar {
  hour: number;
  label: string;
  avg: number;
  items: number;
  ranked: boolean;
}

function hourBars(byHour: AnalyticsHour[], label: (h: number) => string): HourBar[] {
  const found = new Map(byHour.map((h) => [h.hour, h]));
  return Array.from({ length: 24 }, (_, hour) => {
    const h = found.get(hour);
    return {
      hour,
      label: label(hour),
      avg: h?.avg_engagement ?? 0,
      items: h?.items ?? 0,
      ranked: (h?.items ?? 0) >= MIN_HOUR_POSTS,
    };
  });
}

/**
 * Average engagement per post by the local hour it went out, over the period.
 * Hours with 3+ posts are ranked (the accent); thinner hours are drawn muted
 * and never called best. The best hour is `performance.summarize`'s own.
 */
export function BestHoursChart({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const title = intl.formatMessage({ id: "analytics.hours.title", defaultMessage: "Best hours" });
  const bars = hourBars(overview.by_hour, (h) => hourLabel(intl, h));
  const best = overview.best_hour;
  const config: ChartConfig = { avg: { label: title, color: RANKED } };
  const avgText = (n: number) => intl.formatNumber(n, { maximumFractionDigits: 1 });

  if (overview.by_hour.length === 0) {
    return (
      <StatCard title={title} tightHeader data-testid="analytics-hours">
        <p className={cn("px-5 pb-5 text-[13px]", FAINT)}>
          {intl.formatMessage({
            id: "analytics.hours.none",
            defaultMessage: "No posts with counts in this period yet.",
          })}
        </p>
      </StatCard>
    );
  }

  return (
    <StatCard title={title} tightHeader data-testid="analytics-hours">
      <p className="px-5 pb-2 text-[13px] leading-relaxed text-muted-foreground" data-testid="analytics-best-hour">
        {best
          ? intl.formatMessage(
              {
                id: "analytics.hours.best",
                defaultMessage:
                  "Your posts at {hour} did best: {avg} engagements on average over {items, plural, one {# post} other {# posts}}.",
              },
              { hour: hourLabel(intl, best.hour), avg: avgText(best.avg_engagement ?? 0), items: best.items },
            )
          : intl.formatMessage({
              id: "analytics.hours.no_best",
              defaultMessage: "No hour has 3 or more posts with engagement yet, so none is ranked best.",
            })}
      </p>
      <div className="px-3 pb-3">
        <ChartContainer config={config} className="aspect-auto h-[180px] w-full pointer-coarse:[&_.recharts-layer]:outline-none">
          <BarChart data={bars} margin={{ left: 4, right: 8, top: 8, bottom: 0 }} barCategoryGap={2}>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis dataKey="label" axisLine={false} tickLine={false} interval={5} tick={{ fontSize: 11 }} />
            <YAxis width={36} axisLine={false} tickLine={false} allowDecimals={false} tick={{ fontSize: 11 }} />
            <ChartTooltip
              cursor={{ fill: "var(--panel)" }}
              content={({ active, payload }) => {
                const bar = active && payload?.[0] ? (payload[0].payload as HourBar) : null;
                if (!bar) return null;
                return (
                  <div className="rounded-xl border border-line2 bg-card px-2.5 py-1.5 text-xs shadow-sm">
                    <div className="font-medium tabular-nums text-foreground">
                      {intl.formatMessage(
                        { id: "analytics.hours.tooltip_avg", defaultMessage: "{avg} avg engagements" },
                        { avg: avgText(bar.avg) },
                      )}
                    </div>
                    <div className="text-muted-foreground">
                      {intl.formatMessage(
                        {
                          id: "analytics.hours.tooltip_hour",
                          defaultMessage: "{hour} · {items, plural, one {# post} other {# posts}}",
                        },
                        { hour: bar.label, items: bar.items },
                      )}
                    </div>
                  </div>
                );
              }}
            />
            <Bar dataKey="avg" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false}>
              {bars.map((bar) => (
                <Cell key={bar.hour} fill={bar.ranked ? RANKED : THIN} />
              ))}
            </Bar>
          </BarChart>
        </ChartContainer>
        <div className={cn("flex flex-wrap items-center gap-x-4 gap-y-1 px-2 pt-2 text-[12px]", FAINT)}>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="size-2.5" style={{ background: RANKED }} />
            {intl.formatMessage({ id: "analytics.hours.legend_ranked", defaultMessage: "3+ posts" })}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="size-2.5" style={{ background: THIN }} />
            {intl.formatMessage({ id: "analytics.hours.legend_thin", defaultMessage: "Too few posts to rank" })}
          </span>
        </div>
        <table className="sr-only">
          <caption>{title}</caption>
          <tbody>
            {bars
              .filter((b) => b.items > 0)
              .map((b) => (
                <tr key={b.hour}>
                  <th scope="row">{b.label}</th>
                  <td>{avgText(b.avg)}</td>
                  <td>{b.items}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </StatCard>
  );
}
