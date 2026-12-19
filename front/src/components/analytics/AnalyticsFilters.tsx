"use client";

import { useIntl } from "react-intl";

import { usePlanGate } from "@/components/billing/plans/usePlanGate";
import { FOCUS } from "@/components/cards/cardStyles";
import { AccountIdentity } from "@/components/ui/platform-avatar";
import { cn } from "@/lib/utils";
import { ANALYTICS_DAYS, type AnalyticsDays } from "@/services/analytics";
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

/** 7 / 30 / 90 days, 1 / 2 years, as one segmented control. */
export function PeriodToggle({ value, onChange }: { value: AnalyticsDays; onChange: (d: AnalyticsDays) => void }) {
  const intl = useIntl();
  const { openUpgrade } = usePlanGate();
  return (
    <div
      role="radiogroup"
      aria-label={intl.formatMessage({ id: "analytics.filters.period", defaultMessage: "Period" })}
      className="inline-flex h-8 shrink-0 gap-0.5 rounded-full p-0.5 inset-ring inset-ring-line2"
    >
      {ANALYTICS_DAYS.map((days) => {
        const on = days === value;
        return (
          <button
            key={days}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => {
              if (!openUpgrade(`analytics_days:${days}`)) onChange(days);
            }}
            data-testid={`analytics-period-${days}`}
            className={cn(
              "rounded-full px-3 text-xs transition-colors",
              FOCUS,
              on ? "bg-primary text-primary-foreground" : "text-foreground hover:text-spot-text",
            )}
          >
            {days < 365
              ? intl.formatMessage({ id: "analytics.filters.days", defaultMessage: "{days} days" }, { days })
              : intl.formatMessage(
                  { id: "analytics.filters.years", defaultMessage: "{years, plural, one {# year} other {# years}}" },
                  { years: days / 365 },
                )}
          </button>
        );
      })}
    </div>
  );
}
