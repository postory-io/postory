"use client";

import { useEffect, useRef } from "react";
import { useIntl } from "react-intl";

import { usePlanGate } from "@/components/billing/plans/usePlanGate";
import { FOCUS } from "@/components/cards/cardStyles";
import { AccountIdentity } from "@/components/ui/platform-avatar";
import { cn } from "@/lib/utils";
import { ANALYTICS_PERIODS, type AnalyticsPeriod } from "@/services/analytics";
import type { ConnectorResponse } from "@/types/connector";

function Identity({ account, size }: { account: ConnectorResponse; size: number }) {
  return (
    <AccountIdentity
      platform={account.platform}
      avatarUrl={account.platform_avatar_url}
      username={account.platform_username}
      displayName={account.platform_display_name ?? null}
      verifiedType={account.verified_type ?? null}
      size={size}
    />
  );
}

/**
 * Which account the page is about, as a label: the Channels side panel picks
 * it; this says it where that panel is not open beside the page (collapsed,
 * or a phone).
 */
export function ShownAccount({ accounts, value }: { accounts: ConnectorResponse[]; value: string | null }) {
  const selected = accounts.find((a) => a.id === value) ?? null;
  if (!selected) return null;
  return (
    <span className="flex h-8 min-w-0 items-center" data-testid="analytics-account">
      <Identity account={selected} size={20} />
    </span>
  );
}

/** Today, yesterday, 7 / 30 / 90 days or a year, as one segmented control; it scrolls where a phone is too narrow for it. */
export function PeriodToggle({ value, onChange }: { value: AnalyticsPeriod; onChange: (period: AnalyticsPeriod) => void }) {
  const intl = useIntl();
  const label = (period: AnalyticsPeriod) => {
    if (period === "today") return intl.formatMessage({ id: "analytics.filters.today", defaultMessage: "Today" });
    if (period === "yesterday") return intl.formatMessage({ id: "analytics.filters.yesterday", defaultMessage: "Yesterday" });
    if (period < 365) return intl.formatMessage({ id: "analytics.filters.days", defaultMessage: "{days} days" }, { days: period });
    return intl.formatMessage(
      { id: "analytics.filters.years", defaultMessage: "{years, plural, one {# year} other {# years}}" },
      { years: period / 365 },
    );
  };
  const { openUpgrade } = usePlanGate();
  // Where the track scrolls, the picked period is always in it whole.
  const track = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = track.current;
    const on = box?.querySelector<HTMLElement>('[aria-checked="true"]');
    if (!box || !on || box.scrollWidth <= box.clientWidth) return;
    const boxRect = box.getBoundingClientRect();
    const onRect = on.getBoundingClientRect();
    if (onRect.right > boxRect.right) box.scrollLeft += onRect.right - boxRect.right + 2;
    else if (onRect.left < boxRect.left) box.scrollLeft -= boxRect.left - onRect.left + 2;
  }, [value]);
  return (
    <div
      ref={track}
      role="radiogroup"
      aria-label={intl.formatMessage({ id: "analytics.filters.period", defaultMessage: "Period" })}
      className="scrollbar-hide inline-flex h-8 max-w-full gap-0 overflow-x-auto max-sm:w-full pointer-coarse:h-11 rounded-full p-0.5 inset-ring inset-ring-line2 sm:gap-0.5"
    >
      {ANALYTICS_PERIODS.map((period) => {
        const on = period === value;
        return (
          <button
            key={period}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => {
              // One day is on every plan; a longer period is as far back as the plan reads.
              if (typeof period === "string" || !openUpgrade(`analytics_days:${period}`)) onChange(period);
            }}
            data-testid={`analytics-period-${period}`}
            className={cn(
              "shrink-0 whitespace-nowrap rounded-full px-2 text-xs transition-colors max-sm:grow max-[380px]:px-[5px] sm:px-3",
              FOCUS,
              on ? "bg-primary text-primary-foreground" : "text-foreground hover:text-spot-text",
            )}
          >
            {label(period)}
          </button>
        );
      })}
    </div>
  );
}
