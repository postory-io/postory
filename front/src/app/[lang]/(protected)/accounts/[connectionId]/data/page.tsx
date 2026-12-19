"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import Link from "next/link";
import { AccountPageNav } from "@/components/connectors/AccountPageNav";
import { AccountTopBar } from "@/components/connectors/AccountTopBar";
import { PageBody } from "@/components/layout/PageBody";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  ConnectorInsightsView,
  type InsightsExtraTab,
} from "@/components/connectors/ConnectorInsightsView";
import { ActivityTab } from "@/components/connectors/data/ActivityTab";
import {
  answerParam,
  answeredParam,
  receivedFilterFromQuery,
  ReceivedReplyList,
  type ReceivedFilter,
} from "@/components/connectors/data/ReceivedReplyList";
import {
  coverageLine,
  DATA_PAGE_TABS,
  DATA_TAB_LABEL,
  effectiveDataTab,
  SEARCH_PLACEHOLDER,
} from "@/components/connectors/data/dataPageText";
import { useAccountReconnect } from "@/components/connectors/useAccountReconnect";
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext";
import { ensureNetworksLoaded, useNetworks } from "@/contexts/NetworksContext";
import { useAccessState } from "@/hooks/useAccessState";
import { useAccountData } from "@/hooks/useAccountData";
import { useAccountDataContent } from "@/hooks/useAccountDataContent";
import { useDebouncedValue } from "@/hooks/useDebouncedValue";
import { hasAccountData, readsComments } from "@/lib/accountDataPlatforms";
import { ApiError } from "@/services/api";
import { getConnectorDetail, listConnectors } from "@/services/connectors";
import type { ConnectorDetailResponse, ConnectorResponse } from "@/types/connector";

import { ChannelDataHeader } from "./ChannelDataHeader";
import { useVisitedDataTabs } from "./useVisitedDataTabs";
import { refreshedAtLabel } from "@/components/connectors/data/refreshTime";

/**
 * What we hold for one channel: when it was refreshed, the
 * "Refresh now" button (never an automatic refresh), what we
 * store, and the Posts, Comments and Activity tabs.
 *
 * X, Threads and Bluesky read the owner archive through `useAccountDataContent`
 * — one cursor per stream; LinkedIn shares nothing to read, so it renders the
 * posts published through Postory (the detail's `last_posts`) under a line
 * saying so, with no button.
 */
export default function AccountDataPage() {
  const intl = useIntl();
  const params = useParams<{ connectionId: string }>();
  const connectionId = params.connectionId;
  const [data, setData] = useState<ConnectorDetailResponse | null>(null);
  // The list row carries what the detail does not: `suspended` and
  // `is_plan_paused`, which the card, `/accounts/[id]` and the handoff gate on.
  const [listConnection, setListConnection] =
    useState<ConnectorResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<"not_found" | "failed" | null>(null);
  // The raw field value and the settled one are two different things: the input
  // is controlled by `search` so typing never lags, and only `debouncedSearch`
  // is allowed to start a request.
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  // `?tab=received_replies` is how Home's links jump straight into a list. It
  // seeds the tab and nothing more — switching tabs afterwards is local state,
  // so the URL does not grow a history entry per click.
  const searchParams = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const { tab, visitedTabs, visitTab } = useVisitedDataTabs(requestedTab);

  // Every network with an archive (the catalog's `archive` capability).
  useNetworks();
  const hasData = hasAccountData(data?.platform);
  // The tab on screen: a `?tab=` link naming no tab this page has (an old
  // `?tab=followers` or `?tab=replies` too) opens Posts.
  // Comments only where the network gives them (its `replies` capability):
  // TikTok's channel has no Comments tab, and `?tab=received_replies` opens Posts.
  const comments = readsComments(data?.platform);
  const pageTabs = comments ? DATA_PAGE_TABS : DATA_PAGE_TABS.filter((id) => id !== "received_replies");
  const shownTab = effectiveDataTab(tab, pageTabs);
  // Keep a visited list mounted for quick return, but only ask the API for
  // streams the user has opened. Search needs every stream's match count.
  const searching = debouncedSearch.trim().length > 0;
  const shouldLoad = (stream: string) =>
    searching || shownTab === stream || visitedTabs.has(stream);
  const { summary, reload: reloadSummary } = useAccountData(
    hasData ? connectionId : null,
  );
  // Both streams take the same query. A search loads all tabs so switching
  // lands on results already fetched; without search, unopened tabs stay idle.
  const posts = useAccountDataContent(hasData ? connectionId : null, "posts", {
    query: debouncedSearch,
    enabled: shouldLoad("posts"),
  });
  // Replies other people left on the user's posts. Same keyset feed, same
  // query, same search rule — `GET /data/content` filters this stream
  // by `q` like the other two.
  // The All / Unanswered / Answered filter is part of the request, so a change
  // resets the stream to its first page like a new search does.
  // `?answer=failed` (Home's "N replies couldn't send") opens on Failed.
  const [receivedFilter, setReceivedFilter] = useState<ReceivedFilter>(() =>
    receivedFilterFromQuery(searchParams.get("answer")),
  );
  const received = useAccountDataContent(
    hasData ? connectionId : null,
    "received_replies",
    {
      query: debouncedSearch,
      enabled: comments && shouldLoad("received_replies"),
      answered: answeredParam(receivedFilter),
      answer: answerParam(receivedFilter),
    },
  );
  // Bumped after a reconnect, to re-read the detail the page shows.
  const [detailToken, setDetailToken] = useState(0);
  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        // The catalog too: whether the network has data is its `archive`
        // capability. A failed catalog read shows the page without it.
        const [detail, accountList] = await Promise.all([
          getConnectorDetail(connectionId),
          listConnectors(),
          ensureNetworksLoaded().catch(() => undefined),
        ]);
        if (cancelled) return;
        setData(detail);
        setListConnection(
          accountList.connectors.find((item) => item.id === connectionId) ??
            null,
        );
      } catch (err) {
        // A 404 is a stale bookmark or someone else's id — the page has a
        // friendly state for it, so it is not a product analytics exception. A 422 is a
        // malformed id in the URL: not found to the reader, the same state.
        if (err instanceof ApiError && (err.status === 404 || err.status === 422)) {
          if (!cancelled) setError("not_found");
        } else {
          console.error("Failed to load connector detail:", err);
          if (!cancelled) setError("failed");
        }
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [connectionId, detailToken]);

  // The Reconnect a start refused until the account is reconnected offers —
  // the card's flow, on this page's refresh header.
  // Not for a read-only user or a suspended account, as on the card. A
  // reconnect that lands on another row moves the page to it.
  const router = useRouter();
  const { isReadOnly } = useAccessState();
  const onReconnected = useCallback(
    (connection: ConnectorResponse) => {
      if (connection.id !== connectionId) {
        router.replace(`/accounts/${encodeURIComponent(connection.id)}/data`);
        return;
      }
      setDetailToken((token) => token + 1);
      void reloadSummary();
    },
    [connectionId, reloadSummary, router],
  );
  const { reconnect } = useAccountReconnect({
    platform: data?.platform,
    authVariant: listConnection?.auth_variant,
    connectionId,
    entryPoint: "account_data_reconnect",
    onReconnected,
  });
  const canReconnect = !isReadOnly && !listConnection?.suspended;
  const gate = useOptionalCalendarGate();
  // Bumped when a refresh lands, so the Activity tab lists it.
  const [activityToken, setActivityToken] = useState(0);
  const onRefreshed = useCallback(() => setActivityToken((n) => n + 1), []);

  const handleLoadMore = useCallback(
    (kind: "posts" | "replies") => {
      if (kind === "posts") posts.loadMore();
    },
    [posts],
  );

  // Coverage is the summary's, not the content page's: `GET /data` is the one
  // payload that carries both streams' totals whichever tab is open.
  //
  // WHILE A SEARCH IS ON it has to be the content page's instead — the summary
  // describes the whole archive, and pairing "349 posts" with a list of three
  // matches is exactly the lie we called out. `list_content` narrows
  // its own coverage by the same filter.
  const coverage = useMemo(
    () =>
      searching
        ? {
            posts: coverageLine(posts.coverage ?? undefined, "match", intl),
          }
        : {
            posts: coverageLine(summary?.coverage.posts, "posts", intl),
          },
    [searching, posts.coverage, summary, intl],
  );

  const ownAvatarUrl = data?.platform_avatar_url ?? null;
  const ownUsername = data?.platform_username ?? null;
  const platform = data?.platform ?? null;
  const receivedTab = useMemo<InsightsExtraTab>(
    () => ({
      id: "received_replies",
      label: intl.formatMessage(DATA_TAB_LABEL.received_replies),
      // Counted like the other tabs: the page's own count while searching, the
      // summary's (the whole list, whatever the filter) otherwise.
      count:
        (searching ? received.coverage?.total : undefined) ??
        summary?.totals.received_replies ??
        received.coverage?.total ??
        0,
      // Filtered or searched, the line counts what the list is showing.
      coverage: searching
        ? coverageLine(received.coverage ?? undefined, "match", intl)
        : receivedFilter !== "all"
          ? coverageLine(received.coverage ?? undefined, receivedFilter, intl)
          : coverageLine(summary?.coverage.received_replies, "received_replies", intl),
      content: (
        <ReceivedReplyList
          items={received.items}
          loading={received.loading}
          loadingMore={received.loadingMore}
          hasMore={received.hasMore}
          error={received.error}
          onRetry={received.reload}
          onLoadMore={received.loadMore}
          searching={debouncedSearch.trim()}
          onClearSearch={() => setSearch("")}
          filter={receivedFilter}
          onFilterChange={setReceivedFilter}
          ownAvatarUrl={ownAvatarUrl}
          ownUsername={ownUsername}
          platform={platform}
          refreshedAt={summary?.refreshed_at ?? null}
        />
      ),
    }),
    [
      debouncedSearch,
      intl,
      ownAvatarUrl,
      ownUsername,
      platform,
      received,
      receivedFilter,
      searching,
      summary,
    ],
  );

  const loadActivity = shouldLoad("activity");
  const activityTab = useMemo<InsightsExtraTab>(
    () => ({
      id: "activity",
      label: intl.formatMessage(DATA_TAB_LABEL.activity),
      content: (
        <ActivityTab
          connectionId={connectionId}
          reloadToken={activityToken}
          enabled={loadActivity}
        />
      ),
    }),
    [activityToken, connectionId, intl, loadActivity],
  );

  const extraTabs = useMemo<InsightsExtraTab[]>(
    () => (comments ? [receivedTab, activityTab] : [activityTab]),
    [comments, receivedTab, activityTab],
  );

  if (isLoading) {
    return (
      <PageBody width="narrow" align="start">
        <AccountTopBar />
        <div className="flex items-center justify-center py-24">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      </PageBody>
    );
  }

  if (error || !data) {
    return (
      <PageBody width="narrow" align="start">
        <AccountTopBar />
        <div className="text-center py-24 space-y-4">
          <p className="text-muted-foreground">
            {error === "not_found"
              ? intl.formatMessage({ id: "connectors.data.account_not_found", defaultMessage: "Channel not found." })
              : error === "failed"
                ? intl.formatMessage({
                    id: "connectors.data.load_account_failed",
                    defaultMessage: "Failed to load channel data. Please try again.",
                  })
                : intl.formatMessage({ id: "connectors.data.not_found", defaultMessage: "Connection not found." })}
          </p>
          <Button variant="outline" asChild>
            <Link href="/settings/channels">
              {intl.formatMessage({ id: "connectors.data.back_to_accounts", defaultMessage: "Back to Channels" })}
            </Link>
          </Button>
        </div>
      </PageBody>
    );
  }

  const view = hasData ? { ...data, last_posts: posts.items, last_replies: [] } : data;
  // A refresh that succeeded and found no posts says so, with when it ran.
  const refreshedAt = hasData ? summary?.refreshed_at ?? null : null;

  return (
    <PageBody width="narrow" align="start">
      <AccountTopBar account={data} />
      <AccountPageNav connectionId={connectionId} active="data" />
      <ChannelDataHeader
        account={data}
        listConnection={listConnection}
        summary={hasData ? summary : null}
        balance={gate?.creditBalance ?? summary?.balance ?? null}
        readOnly={isReadOnly || !!listConnection?.suspended || !!listConnection?.is_plan_paused}
        onReconnect={reconnect && canReconnect ? reconnect : undefined}
        onRefreshed={onRefreshed}
      />
      {posts.error && (
        <div
          role="alert"
          className="mb-4 rounded-lg border border-destructive/30 p-4 text-sm"
        >
          <p>
            {intl.formatMessage({
              id: "connectors.data.load_failed",
              defaultMessage: "Some saved posts or replies couldn’t load. Your data has not been removed.",
            })}
          </p>
          <Button
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={() => posts.reload()}
          >
            {intl.formatMessage({ id: "connectors.data.try_again", defaultMessage: "Try again" })}
          </Button>
        </div>
      )}
      <ConnectorInsightsView
        data={view}
        showReplies={!hasData}
        errors={hasData ? { posts: !!posts.error } : undefined}
        postsTotal={
          hasData
            ? searching
              ? posts.coverage?.total
              : summary?.coverage.posts.total
            : undefined
        }
        onLoadMore={hasData ? handleLoadMore : undefined}
        hasMore={hasData ? { posts: posts.hasMore } : undefined}
        loadingMore={hasData ? { posts: posts.loadingMore } : undefined}
        loading={hasData ? { posts: posts.loading } : undefined}
        coverage={hasData ? coverage : undefined}
        extraTabs={hasData ? extraTabs : undefined}
        tab={hasData ? shownTab : undefined}
        onTabChange={hasData ? visitTab : undefined}
        search={
          hasData && shownTab !== "activity"
            ? {
                value: search,
                onChange: setSearch,
                placeholder: intl.formatMessage(SEARCH_PLACEHOLDER[shownTab] ?? SEARCH_PLACEHOLDER.posts),
                // "Settled but not yet answered" — the spinner shows while the
                // request for the current term is in flight, and the moment the
                // user types again (raw !== settled) it shows again.
                pending:
                  search.trim() !== debouncedSearch.trim() ||
                  posts.loading ||
                  (comments && received.loading),
              }
            : undefined
        }
        emptyTitle={
          refreshedAt
            ? intl.formatMessage({
                id: "connectors.data.no_posts_window",
                defaultMessage: "No posts in the last 90 days",
              })
            : undefined
        }
        emptyHint={
          refreshedAt
            ? refreshedAtLabel(intl, refreshedAt)
            : hasData
            ? intl.formatMessage({
                id: "connectors.data.empty_hint_refresh",
                defaultMessage: "Refresh the channel to read its posts from the last 90 days.",
              })
            : intl.formatMessage({
                id: "connectors.data.empty_hint_linkedin",
                defaultMessage: "Posts you publish through Postory show here.",
              })
        }
      />

    </PageBody>
  );
}
