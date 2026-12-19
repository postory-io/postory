"use client";

import { useIntl } from "react-intl";

import { announceRefresh } from "@/components/connectors/data/refreshToast";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import {
  tokenBlocksRefresh,
  useChannelRefresh,
  type ChannelRefresh,
} from "@/components/connectors/data/useChannelRefresh";

import type { AnalyticsState } from "./useAnalytics";

export interface AnalyticsRefresh {
  refresh: ChannelRefresh;
  /** The shown channel's last successful refresh; null: never. */
  refreshedAt: string | null;
  /** When the held posts were last fetched by any run; null: unknown. */
  dataFrom: string | null;
  /** A dead Threads token: reconnect first, nothing is started. */
  needsReconnect: boolean;
  /** The balance is under one refresh: a press opens the buy-credits dialog. */
  noCredits: boolean;
}

/**
 * Analytics' refresh: the shown channel's cached numbers paint
 * at once and nothing refreshes on its own — only a press on "Refresh now"
 * starts one (trigger `analytics`); the page re-reads when a run lands.
 */
export function useAnalyticsRefresh(state: AnalyticsState): AnalyticsRefresh {
  const { accounts, connectionId, reload } = state;
  const account = accounts?.find((a) => a.id === connectionId) ?? null;
  const refreshedAt = account?.data_summary?.refreshed_at ?? null;
  const intl = useIntl();
  const refresh = useChannelRefresh({
    connectionId,
    trigger: "analytics",
    onFinished: (outcome) => {
      announceRefresh(intl, outcome);
      reload();
    },
  });

  const needsReconnect = tokenBlocksRefresh(account);
  const balance = useOptionalCalendarGate()?.creditBalance;
  const noCredits = typeof balance === "number" && balance < 1;
  const dataFrom = account?.data_summary?.data_from ?? null;
  return { refresh, refreshedAt, dataFrom, needsReconnect, noCredits };
}
