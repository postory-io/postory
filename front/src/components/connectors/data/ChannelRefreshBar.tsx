"use client";

import { AlertTriangle, Link2, Loader2, RefreshCw } from "lucide-react";
import { useIntl } from "react-intl";

import { refreshPriceNote } from "@/components/connectors/data/refreshPrice";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { Button } from "@/components/ui/button";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { clockTime, shortDay } from "./refreshTime";
import type { ChannelRefresh } from "./useChannelRefresh";

export interface ChannelRefreshBarProps {
  /** The start of the last successful refresh; null: never refreshed. */
  refreshedAt: string | null;
  /** When the held posts were last fetched by any run: "Last updated {date}" when never refreshed. */
  dataFrom?: string | null;
  refresh: ChannelRefresh;
  /** The balance is under one refresh: a press opens the buy-credits dialog. */
  noCredits?: boolean;
  /** The channel must be reconnected before it can be read (a dead Threads token). */
  needsReconnect?: boolean;
  onReconnect?: () => void;
  /** Suspended, plan-paused or read-only: nothing metered starts. */
  readOnly?: boolean;
  className?: string;
}

const WARN = "flex items-start gap-1.5 text-[13px] leading-relaxed text-wait-text";

/**
 * One control on Analytics and the channel data page: "Last
 * updated {date} at {time}" beside "Refresh now". A refresh starts only on a
 * press; the price is named in the button's tooltip alone. No credits → the
 * press opens the buy-credits dialog; a refusal is one short line.
 */
export function ChannelRefreshBar({
  refreshedAt,
  dataFrom = null,
  refresh,
  noCredits = false,
  needsReconnect = false,
  onReconnect,
  readOnly = false,
  className,
}: ChannelRefreshBarProps) {
  const intl = useIntl();
  const { openBuyCredits } = useBuyCredits();
  const reconnect = needsReconnect || refresh.problem === "reconnect";
  const outOfCredits = noCredits || refresh.problem === "no_credits";
  const buy = () =>
    openBuyCredits({
      neededCredits: 1,
      returnPath: typeof window === "undefined" ? undefined : window.location.pathname + window.location.search,
    });

  const when = refreshedAt
    ? intl.formatMessage(
        { id: "connectors.refresh.last_updated", defaultMessage: "Last updated {date} at {time}" },
        { date: shortDay(intl, refreshedAt), time: clockTime(intl, refreshedAt) },
      )
    : dataFrom
      ? intl.formatMessage(
          { id: "connectors.refresh.last_updated_day", defaultMessage: "Last updated {date}" },
          { date: shortDay(intl, dataFrom) },
        )
      : intl.formatMessage({ id: "connectors.refresh.not_updated", defaultMessage: "Not updated yet" });

  let action: React.ReactNode;
  if (reconnect) {
    action = onReconnect ? (
      <Button size="sm" variant="outline" onClick={onReconnect} data-testid="channel-refresh-reconnect">
        <Link2 className="size-4" />
        {intl.formatMessage({ id: "connectors.refresh.reconnect", defaultMessage: "Reconnect" })}
      </Button>
    ) : null;
  } else {
    action = (
      <Hint content={refreshPriceNote(intl)}>
        <Button
          size="sm"
          variant="outline"
          onClick={outOfCredits ? buy : () => void refresh.start()}
          disabled={readOnly || refresh.running}
          data-testid="channel-refresh-button"
          data-state={refresh.running ? "running" : outOfCredits ? "no_credits" : "idle"}
        >
          {refresh.running ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
          {refresh.running
            ? intl.formatMessage({ id: "connectors.refresh.running", defaultMessage: "Refreshing…" })
            : intl.formatMessage({ id: "connectors.refresh.now", defaultMessage: "Refresh now" })}
        </Button>
      </Hint>
    );
  }

  // Why the last press could not refresh, in one short line.
  let status: React.ReactNode = null;
  if (reconnect) {
    status = (
      <p className={WARN} data-testid="channel-refresh-reconnect-note">
        <AlertTriangle aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        {intl.formatMessage({
          id: "connectors.refresh.reconnect_hint",
          defaultMessage: "Reconnect the channel to refresh its data.",
        })}
      </p>
    );
  } else if (refresh.problem && refresh.problem !== "no_credits" && !refresh.running) {
    status = (
      <p className={WARN} role="alert" data-testid="channel-refresh-problem" data-problem={refresh.problem}>
        <AlertTriangle aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        {refresh.problem === "busy"
          ? intl.formatMessage({
              id: "connectors.refresh.busy",
              defaultMessage: "The channel's writing profile is being rebuilt. Try again in a minute.",
            })
          : refresh.problem === "provider"
            ? intl.formatMessage({
                id: "connectors.refresh.provider_busy",
                defaultMessage: "The network is busy right now. Try again in a minute.",
              })
            : intl.formatMessage({ id: "connectors.refresh.failed_plain", defaultMessage: "Couldn't refresh the data." })}
      </p>
    );
  }

  return (
    <div className={cn("space-y-1.5", className)} data-testid="channel-refresh-bar">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <p className="text-[13px] tabular-nums text-muted-foreground" data-testid="channel-refreshed-at">
          {when}
        </p>
        {action}
      </div>
      {status}
    </div>
  );
}
