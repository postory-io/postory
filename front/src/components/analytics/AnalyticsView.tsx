"use client";

import { AlertTriangle, Users } from "lucide-react";
import Link from "next/link";
import { useIntl } from "react-intl";

import { BTN_CLAY, BTN_GHOST, SKELETON_BAR } from "@/components/cards/cardStyles";
import { ChannelPanelList, useChannelPanelText } from "@/components/connectors/ChannelPanelList";
import { ChannelRefreshBar } from "@/components/connectors/data/ChannelRefreshBar";
import { useAccountReconnect } from "@/components/connectors/useAccountReconnect";
import { PageBody } from "@/components/layout/PageBody";
import { PageHeader } from "@/components/layout/PageHeader";
import { SidePanel, SidePanelButton } from "@/components/layout/side-panel/SidePanel";
import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState";
import { EmptyState } from "@/components/ui/empty-state";
import { cn } from "@/lib/utils";

import { PeriodToggle, ShownAccount } from "./AnalyticsFilters";
import { overviewIsEmpty } from "./analyticsFormat";
import { BestHoursChart } from "./BestHoursChart";
import { FollowersChart } from "./FollowersChart";
import { FormatsSplit } from "./FormatsSplit";
import { AnalyticsEmpty, HistoryNote, UnreadPostsNote } from "./HistoryNote";
import { MetricTiles } from "./MetricTiles";
import { TopPostsList } from "./TopPostsList";
import { sharesPublicOnly } from "@/components/connectors/data/publicOnlyText";
import type { AnalyticsState } from "./useAnalytics";
import { useAnalyticsRefresh } from "./useAnalyticsRefresh";

function Skeleton() {
  return (
    <div className="flex flex-col gap-4" data-testid="analytics-loading">
      <div className={cn(SKELETON_BAR, "h-[98px] w-full")} />
      <div className="grid gap-4 lg:grid-cols-2">
        <div className={cn(SKELETON_BAR, "h-[280px]")} />
        <div className={cn(SKELETON_BAR, "h-[280px]")} />
      </div>
    </div>
  );
}

/** "1" pinned, "0" collapsed by the user; absent: pinned (the list is the page's navigation). */
const ANALYTICS_PANEL_KEY = "postory-analytics-panel-pinned";

/**
 * The `/analytics` page: one account over a day or a longer period (`useAnalytics`
 * holds the data). The account is picked in the Channels side panel (
 * as on Calendar), pinned open from lg until the user collapses
 * it; on phones its Sheet, from the bar's Channels button.
 */
export function AnalyticsView({ state }: { state: AnalyticsState }) {
  const intl = useIntl();
  const { accounts, connectionId } = state;
  // A switch keeps the last overview on screen, dimmed, until the new one lands.
  const current = state.overview;
  // One day is one reading of the follower count: a line needs more.
  const oneDay = !!current?.day;
  const panel = useSidePanelState(ANALYTICS_PANEL_KEY, { defaultPinned: true });
  const { title: channelsTitle, toggleLabels } = useChannelPanelText();
  // The shown channel's refresh: the last-updated time and the Refresh now button.
  const live = useAnalyticsRefresh(state);
  const shown = accounts?.find((a) => a.id === connectionId) ?? null;
  // TikTok gives apps its public videos only: an empty list says so.
  const publicOnly = sharesPublicOnly(shown?.platform);
  const { reconnect } = useAccountReconnect({
    platform: shown?.platform,
    authVariant: shown?.auth_variant,
    connectionId: shown?.id,
    entryPoint: "analytics_reconnect",
    onReconnected: () => state.reload(),
  });
  const select = (id: string | null) => {
    if (id) state.setConnectionId(id);
    // A peek or the Sheet gives way to the account it opened; a pin stays.
    panel.closePeek();
    panel.setSheetOpen(false);
  };

  // TikTok without its videos: the reconnect stands where the overview would.
  const videosLocked =
    shown?.platform === "tiktok" && shown.capability_states?.archive === "needs_reconnect";

  // The first row starts clear of the panel's floating toggle (`--side-panel-inset`, past PageBody's own 1rem).
  const filters =
    accounts && accounts.length > 0 ? (
      <div
        className="flex flex-wrap items-center gap-2 md:pl-[calc(var(--side-panel-inset,1rem)-1rem)]"
        data-testid="analytics-filters"
      >
        {/* The panel open beside the page shows the account; elsewhere this does. */}
        {!panel.pinnedOpen && <ShownAccount accounts={accounts} value={connectionId} />}
        <PeriodToggle value={state.period} onChange={state.setPeriod} />
      </div>
    ) : null;

  let content: React.ReactNode;
  if (accounts === null) {
    content = <Skeleton />;
  } else if (accounts.length === 0) {
    content = state.accountsError ? (
      <EmptyState
        icon={AlertTriangle}
        data-testid="analytics-accounts-error"
        title={intl.formatMessage({ id: "analytics.error.accounts", defaultMessage: "Couldn't load your channels" })}
        action={
          <button type="button" className={cn(BTN_GHOST, "pointer-coarse:h-10")} onClick={() => window.location.reload()}>
            {intl.formatMessage({ id: "analytics.error.retry", defaultMessage: "Try again" })}
          </button>
        }
      />
    ) : (
      <EmptyState
        icon={Users}
        data-testid="analytics-no-accounts"
        title={intl.formatMessage({ id: "analytics.no_accounts.title", defaultMessage: "Connect a channel" })}
        description={intl.formatMessage({
          id: "analytics.no_accounts.description",
          defaultMessage: "Analytics covers your X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest channels. Connect one to see how its posts do.",
        })}
        action={
          <Link href="/settings/channels" className={cn(BTN_CLAY, "pointer-coarse:h-10")}>
            {intl.formatMessage({ id: "analytics.no_accounts.action", defaultMessage: "Connect a channel" })}
          </Link>
        }
      />
    );
  } else if (state.error && !current) {
    content = (
      <EmptyState
        icon={AlertTriangle}
        size="compact"
        data-testid="analytics-error"
        title={intl.formatMessage({ id: "analytics.error.overview", defaultMessage: "Couldn't load analytics" })}
        action={
          <button type="button" className={cn(BTN_GHOST, "pointer-coarse:h-10")} onClick={state.retry}>
            {intl.formatMessage({ id: "analytics.error.retry", defaultMessage: "Try again" })}
          </button>
        }
      />
    );
  } else if (!current) {
    content = <Skeleton />;
  } else {
    // A refresh that failed while the last overview stays on screen: said, with a retry,
    // naming the period shown when it is not the one picked — over an empty history too.
    const stale = state.error ? (
      <div className="flex flex-wrap items-center gap-2 text-[13px] text-block" role="alert" data-testid="analytics-stale">
        <span>
          {(current.day ?? current.days) !== state.period
            ? intl.formatMessage({
                id: "analytics.error.stale_period",
                defaultMessage: "Couldn't load this period; showing the last one loaded.",
              })
            : intl.formatMessage({
                id: "analytics.error.stale",
                defaultMessage: "Couldn't refresh these numbers; showing the last ones loaded.",
              })}
        </span>
        <button type="button" className={cn(BTN_GHOST, "pointer-coarse:h-10")} onClick={state.retry}>
          {intl.formatMessage({ id: "analytics.error.retry", defaultMessage: "Try again" })}
        </button>
      </div>
    ) : null;
    content = (
      <div
        className={cn("flex flex-col gap-4 transition-opacity", state.loading && "opacity-60")}
        aria-busy={state.loading}
        data-testid={overviewIsEmpty(current) ? undefined : "analytics-overview"}
      >
        {stale}
        {videosLocked && shown?.id === current.connection_id ? (
          <>
            {shown.capability_states?.analytics === "available" && <FollowersChart overview={current} />}
            {shown.capability_states?.analytics === "available" && <button type="button" className={cn(BTN_GHOST, "pointer-coarse:h-10")} onClick={reconnect}>
              {intl.formatMessage({ id: "tiktok.analytics.reconnect_videos", defaultMessage: "Reconnect TikTok to see video analytics" })}
            </button>}
          </>
        ) : overviewIsEmpty(current) ? (
          <>
            <UnreadPostsNote overview={current} />
            <AnalyticsEmpty publicOnly={publicOnly} />
          </>
        ) : (
          <>
            {!oneDay && <HistoryNote overview={current} />}
            <UnreadPostsNote overview={current} />
            <MetricTiles overview={current} />
            <div className="grid min-w-0 gap-4 lg:grid-cols-2">
              {!oneDay && <FollowersChart overview={current} />}
              <TopPostsList overview={current} publicOnly={publicOnly} />
              <BestHoursChart overview={current} />
              <FormatsSplit overview={current} />
            </div>
          </>
        )}
      </div>
    );
  }

  return (
    <SidePanel
      state={panel}
      title={channelsTitle}
      toggleLabels={toggleLabels}
      testId="analytics-panel"
      renderBody={() => (
        <ChannelPanelList
          accounts={accounts}
          selectedId={connectionId}
          onSelect={select}
          emptyLine={intl.formatMessage({
            id: "analytics.no_accounts.panel",
            defaultMessage: "Analytics covers X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest.",
          })}
          error={state.accountsError}
        />
      )}
    >
      <PageBody width="full">
        <PageHeader
          title={intl.formatMessage({ id: "analytics.title", defaultMessage: "Analytics" })}
          start={<SidePanelButton label={channelsTitle} onClick={() => panel.setSheetOpen(true)} iconBelowSm />}
          below={filters}
        />
        {connectionId && accounts && accounts.length > 0 && (
          <ChannelRefreshBar
            className="mb-4"
            refreshedAt={live.refreshedAt}
            dataFrom={live.dataFrom}
            refresh={live.refresh}
            needsReconnect={live.needsReconnect}
            onReconnect={reconnect}
            noCredits={live.noCredits}
          />
        )}
        {content}
      </PageBody>
    </SidePanel>
  );
}
