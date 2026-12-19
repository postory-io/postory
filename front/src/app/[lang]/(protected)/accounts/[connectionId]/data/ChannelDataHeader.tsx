"use client";

import { useEffect, useRef } from "react";
import { useIntl } from "react-intl";

import { ChannelRefreshBar } from "@/components/connectors/data/ChannelRefreshBar";
import { announceRefresh } from "@/components/connectors/data/refreshToast";
import { StoredDataNote } from "@/components/connectors/data/StoredDataNote";
import {
  RECONNECT_CODES,
  tokenBlocksRefresh,
  useChannelRefresh,
} from "@/components/connectors/data/useChannelRefresh";
import { useNetworks } from "@/contexts/NetworksContext";
import { dataPlatformName, hasAccountData } from "@/lib/accountDataPlatforms";
import { accountLabel } from "@/lib/platformNames";
import type { CreditBalance } from "@/services/usage";
import type { AccountDataSummary } from "@/types/accountData";
import type { ConnectorDetailResponse, ConnectorResponse } from "@/types/connector";

interface ChannelDataHeaderProps {
  account: ConnectorDetailResponse;
  /** The accounts-list row: its token state and card digest. */
  listConnection: ConnectorResponse | null;
  /** `GET /data`; null off X, Threads and Bluesky, or while it loads. */
  summary: AccountDataSummary | null;
  balance: CreditBalance | null;
  readOnly: boolean;
  onReconnect?: () => void;
  /** A refresh this page asked for has landed. */
  onRefreshed: () => void;
}

/** The last refresh failed on a dead token, and nothing has refreshed since. */
function lastRefreshNeedsReconnect(summary: AccountDataSummary | null): boolean {
  const last = summary?.last_run;
  if (!last || last.kind !== "refresh" || last.status !== "failed") return false;
  if (!last.error_code || !RECONNECT_CODES.has(last.error_code)) return false;
  if (!summary?.refreshed_at) return true;
  return new Date(summary.refreshed_at).getTime() < new Date(last.started_at ?? last.created_at).getTime();
}

/**
 * «…», when it was refreshed and the button — or, on
 * LinkedIn, why there is nothing to refresh.
 */
export function ChannelDataHeader({
  account,
  listConnection,
  summary,
  balance,
  readOnly,
  onReconnect,
  onRefreshed,
}: ChannelDataHeaderProps) {
  const intl = useIntl();
  useNetworks();
  const hasData = hasAccountData(account.platform);
  const refresh = useChannelRefresh({
    connectionId: hasData ? account.id : null,
    trigger: "user",
    onFinished: (outcome) => {
      announceRefresh(intl, outcome);
      onRefreshed();
    },
  });

  // A refresh already running (the chat, an AI app, another tab) is followed, never restarted.
  const followed = useRef<string | null>(null);
  const activeRefresh = summary?.active_run?.kind === "refresh" ? summary.active_run.id : null;
  const { follow } = refresh;
  useEffect(() => {
    if (!activeRefresh || followed.current === activeRefresh) return;
    followed.current = activeRefresh;
    follow(activeRefresh);
  }, [activeRefresh, follow]);

  // The catalog's prefix: a Facebook Page is named bare, an Instagram account "@…".
  const handle = account.platform_username
    ? accountLabel(account)
    : account.platform_display_name ?? "";
  const network = account.platform === "linkedin" ? "LinkedIn" : dataPlatformName(account.platform);
  const title = intl.formatMessage(
    { id: "connectors.data.header_title", defaultMessage: "Channel data · {handle} ({network})" },
    { handle, network },
  );
  const price = summary?.prices.refresh ?? 1;
  const charged = summary?.prices.charged !== false;
  const noCredits = charged && typeof balance === "number" && balance < price;
  const refreshedAt = summary?.refreshed_at ?? listConnection?.data_summary?.refreshed_at ?? null;

  return (
    <section className="mb-4 space-y-3 rounded-xl border border-line2 bg-card px-5 py-4" data-testid="channel-data-header">
      <h2 className="min-w-0 break-words text-base font-semibold text-foreground">{title}</h2>
      {hasData ? (
        <>
          <ChannelRefreshBar
            refreshedAt={refreshedAt}
            dataFrom={listConnection?.data_summary?.data_from ?? null}
            refresh={refresh}
            noCredits={noCredits}
            needsReconnect={tokenBlocksRefresh(listConnection) || lastRefreshNeedsReconnect(summary)}
            onReconnect={onReconnect}
            readOnly={readOnly || summary?.can_run.reason === "read_only"}
          />
          <StoredDataNote account={account} />
        </>
      ) : (
        <p className="text-[13px] leading-relaxed text-muted-foreground" data-testid="channel-data-no-refresh">
          {intl.formatMessage({
            id: "connectors.data.linkedin_note",
            defaultMessage: "LinkedIn doesn't let apps read a channel's posts; here are the posts published through Postory.",
          })}
        </p>
      )}
    </section>
  );
}
