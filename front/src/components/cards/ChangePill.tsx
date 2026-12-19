"use client";

import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";
import { useDashboardIntl } from "@/components/start/attention/useDashboardIntl";

import { PILL_BROKEN, PILL_GOOD, PILL_NEUTRAL } from "./cardStyles";

/**
 * A change on the previous period as a pill: green up, red down, grey when it
 * rounds to 0%. Nothing when there is no baseline. The words are for screen
 * readers; the sign and figure are what the eye reads.
 */
export function ChangePill({ value, className }: { value: number | null; className?: string }) {
  const t = useDashboardIntl();
  const intl = useIntl();
  if (value == null) return null;
  const abs = Math.abs(value);
  const rounded = Math.round(abs * 10) / 10;
  const pct = intl.formatNumber(abs / 100, { style: "percent", maximumFractionDigits: rounded < 10 ? 1 : 0 });
  const up = value > 0;
  const flat = rounded === 0;
  return (
    <span className={cn(flat ? PILL_NEUTRAL : up ? PILL_GOOD : PILL_BROKEN, "tabular-nums", className)}>
      <span aria-hidden>
        {flat ? "" : up ? "+" : "−"}
        {pct}
      </span>
      <span className="sr-only">
        {flat
          ? t("performance.change_none", "no change on the previous period")
          : up
            ? t("performance.change_up", "up {pct}% on the previous period", { pct: rounded })
            : t("performance.change_down", "down {pct}% on the previous period", { pct: rounded })}
      </span>
    </span>
  );
}
