"use client";

import { useIntl, type IntlShape } from "react-intl";
import { CartesianGrid, Line, LineChart, XAxis, YAxis } from "recharts";

import { StatCard } from "@/components/cards/StatCard";
import { FAINT } from "@/components/cards/cardStyles";
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from "@/components/ui/chart";
import { cn } from "@/lib/utils";
import type { AnalyticsOverview } from "@/services/analytics";

import { shortDate } from "./analyticsFormat";

/** The one series: the accent seen on cream, the lime on dark. */
const LINE = "var(--spot-text)";

/**
 * Round gridlines around the readings: a whole step of 1, 2, 2.5 or 5 × 10ⁿ
 * giving about four bands, so the axis reads 340 / 350 / 360, never 337 / 346.
 */
export function followerTicks(min: number, max: number): number[] {
  const raw = Math.max(1, (max - min) / 4);
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw && Number.isInteger(s)) ?? 10 * magnitude;
  const low = Math.max(0, Math.floor(min / step) * step - (min % step === 0 && min > 0 ? step : 0));
  const high = Math.ceil(max / step) * step + (max % step === 0 ? step : 0);
  const ticks: number[] = [];
  for (let v = low; v <= high; v += step) ticks.push(v);
  return ticks;
}

/**
 * One label per gridline, every label different: compact (12.3K) only past
 * 10,000, at the fewest decimals (1 or 2) that tell the ticks apart — the step
 * sets it — and in full (12,340 / 12,345) when even 2 would repeat.
 */
export function followerTickLabels(intl: IntlShape, ticks: number[]): string[] {
  const full = ticks.map((v) => intl.formatNumber(v));
  if (ticks.length === 0 || ticks[ticks.length - 1] < 10000) return full;
  for (const digits of [1, 2]) {
    const compact = ticks.map((v) => intl.formatNumber(v, { notation: "compact", maximumFractionDigits: digits }));
    if (new Set(compact).size === compact.length) return compact;
  }
  return full;
}

/**
 * Followers on each day Postory read the profile, over the period. Days with
 * no reading are not drawn (the history never invents a day): the line joins
 * the readings it has, each at its own date. Fewer than two readings is a sentence, not a chart.
 */
export function FollowersChart({ overview }: { overview: AnalyticsOverview }) {
  const intl = useIntl();
  const points = overview.account.daily
    .filter((d) => d.followers != null)
    .map((d) => ({ date: d.date, at: Date.parse(`${d.date}T00:00:00Z`), label: shortDate(intl, d.date), followers: d.followers as number }));
  const title = intl.formatMessage({ id: "analytics.followers.title", defaultMessage: "Followers" });
  const name = intl.formatMessage({ id: "analytics.followers.series", defaultMessage: "Followers" });
  const config: ChartConfig = { followers: { label: name, color: LINE } };

  let body: React.ReactNode;
  if (points.length < 2) {
    body = (
      <p className={cn("px-5 pb-5 text-[13px] leading-relaxed", FAINT)} data-testid="analytics-followers-empty">
        {points.length === 1
          ? intl.formatMessage(
              {
                id: "analytics.followers.one_reading",
                defaultMessage:
                  "One reading so far ({count} on {date}). The line starts with the next profile refresh.",
              },
              { count: intl.formatNumber(points[0].followers), date: points[0].label },
            )
          : intl.formatMessage({
              id: "analytics.followers.none",
              defaultMessage:
                "No follower readings in this period yet. Postory records the count each time it refreshes the profile, so the line fills in from there.",
            })}
      </p>
    );
  } else {
    const values = points.map((p) => p.followers);
    const ticks = followerTicks(Math.min(...values), Math.max(...values));
    const tickText = followerTickLabels(intl, ticks);
    const dayLabel = (at: number) => shortDate(intl, new Date(at).toISOString());
    const labels = new Map(ticks.map((v, i) => [v, tickText[i]]));
    // Wide enough for the longest label (12,345,000 in full), never narrower than before.
    const axisWidth = Math.max(52, 8 + 7 * Math.max(...tickText.map((l) => l.length)));
    body = (
      <div className="px-3 pb-4">
        <ChartContainer config={config} className="aspect-auto h-[220px] w-full pointer-coarse:[&_.recharts-layer]:outline-none">
          <LineChart data={points} margin={{ left: 4, right: 12, top: 8, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis
              dataKey="at"
              type="number"
              scale="time"
              domain={["dataMin", "dataMax"]}
              // The days read, not the scale's own ticks: those fall on the browser's local midnights.
              ticks={points.map((p) => p.at)}
              tickFormatter={dayLabel}
              axisLine={false}
              tickLine={false}
              minTickGap={24}
              tick={{ fontSize: 11 }}
            />
            <YAxis
              width={axisWidth}
              axisLine={false}
              tickLine={false}
              allowDecimals={false}
              domain={[ticks[0], ticks[ticks.length - 1]]}
              ticks={ticks}
              tickFormatter={(v: number) => labels.get(v) ?? intl.formatNumber(v)}
              tick={{ fontSize: 11 }}
            />
            <ChartTooltip
              cursor={{ stroke: "var(--line2)", strokeWidth: 1 }}
              content={<ChartTooltipContent indicator="line" labelFormatter={(at) => dayLabel(at as number)} formatter={(v) => intl.formatNumber(v)} />}
            />
            <Line
              type="monotone"
              dataKey="followers"
              name={name}
              stroke={LINE}
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
              dot={points.length <= 14 ? { r: 4, fill: LINE, stroke: "var(--card)", strokeWidth: 2 } : false}
              activeDot={{ r: 5, fill: LINE, stroke: "var(--card)", strokeWidth: 2 }}
              isAnimationActive={false}
            />
          </LineChart>
        </ChartContainer>
        <table className="sr-only">
          <caption>{title}</caption>
          <tbody>
            {points.map((p) => (
              <tr key={p.date}>
                <th scope="row">{p.label}</th>
                <td>{intl.formatNumber(p.followers)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <StatCard title={title} tightHeader data-testid="analytics-followers">
      {body}
    </StatCard>
  );
}
