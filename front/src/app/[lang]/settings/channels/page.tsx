"use client";

import { Suspense, useState, useCallback, useEffect, useMemo, useRef } from "react";
import { useAccessState } from "@/hooks/useAccessState";
import { useMoreChannels } from "@/components/billing/plans/useMoreChannels";
import { useCreditPurchaseReturn } from "@/components/billing/useCreditPurchaseReturn";
import { ChannelPlanPanel } from "@/components/connectors/ChannelPlanPanel";
import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { reconnectHandleFor } from "@/components/connectors/platformConnectConfig";
import {
  CONNECTORS_CHANGED_EVENT,
  listConnectors,
  disconnectConnection,
  retryAnalysis,
  retryXAnalysis,
  retryBlueskyAnalysis,
} from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";
import { getUsage, type ChannelPlanSummary } from "@/services/usage";
import { offerFailedDeliveryRetry as offerFailedDeliveryRetryFor } from "@/components/connectors/failedDeliveryRetry";
import { ApiError, isXReauthError } from "@/services/api";
import { canRetryAnalysis } from "@/lib/accountDataPlatforms";
import { slotUsingCount } from "@/lib/networkLimits";
import { toast } from "sonner";
import { useIntl } from "react-intl";
import { useSearchParams } from "next/navigation";
import { AccountsDataHandoff } from "./AccountsDataHandoff";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { AccountsGrid } from "./AccountsGrid";
import { AddChannelDialog } from "@/components/connectors/AddChannelDialog";
import { CloudOfferCards } from "@/components/cloudLink/CloudOfferCards";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { TRAINING_TOAST_ID, useConnectionsLive } from "./useConnectionsLive";
import { useNetworks } from "@/contexts/NetworksContext";
import { CONNECT_KEYS, connectKeyPlatform, isConnectKey, offeredConnectKeys, offeredKeyFor, type ConnectKey } from "@/lib/connectablePlatforms";

/**
 * Reports the `?connect=` query whenever it changes. A same-route `<Link>` (the
 * publish-failures Reconnect clicked while on this page) never remounts the
 * page, so the handoff effect would read the URL only once. Its own component
 * so `useSearchParams` sits inside a Suspense boundary (prerender).
 */
function ConnectQueryWatch({ onChange }: { onChange: (query: string) => void }) {
  const search = useSearchParams();
  const connect = search.get("connect");
  const query = connect ? `${connect}:${search.get("reconnect") ?? ""}:${search.get("account") ?? ""}` : "";
  useEffect(() => {
    onChange(query);
  }, [query, onChange]);
  return null;
}

export default function ConnectorsPage() {
  const intl = useIntl();
  // Read-only accounts keep every connected account visible and disconnectable;
  // they just cannot add new ones (a new connection is a write).
  const { planFirst } = useAccessState();
  const catalog = useNetworks();
  const offered = useMemo(() => offeredConnectKeys(CONNECT_KEYS, catalog?.networks), [catalog]);
  const [connections, setConnections] = useState<ConnectorResponse[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [connectKey, setConnectKey] = useState<ConnectKey | null>(null);
  // The Add channel picker: the header's button and the grid's card open it.
  const [adding, setAdding] = useState(false);
  // The connection a Reconnect fixes: its drawer starts on that account (Mastodon's server).
  const [reconnectId, setReconnectId] = useState<string | null>(null);
  const [disconnecting, setDisconnecting] = useState<string | null>(null);
  const disconnectingRef = useRef(new Set<string>());
  const [retrying, setRetrying] = useState<string | null>(null);
  // Plan cap for social accounts: null = unlimited. Used to gate net-new connects
  // (the live count is `slotUsingCount(connections)`, the backend's count).
  const [socialLimit, setSocialLimit] = useState<number | null>(null);
  const [enforcementEnabled, setEnforcementEnabled] = useState(false);
  const [channelPlan, setChannelPlan] = useState<ChannelPlanSummary | null>(null);
  const openMoreChannels = useMoreChannels();
  const [usageLoaded, setUsageLoaded] = useState(false);
  // The live `?connect=` query: re-runs the handoff on a same-route arrival.
  const [connectQuery, setConnectQuery] = useState("");

  // Every state write sits in a promise callback, so the mount effect below
  // sets nothing synchronously (`react-hooks/set-state-in-effect`).
  const loadConnections = useCallback(
    () =>
      listConnectors({ includePaused: true })
        .then((response) => setConnections(response.connectors))
        .catch((err) => console.error("Failed to load connections:", err))
        .finally(() => setIsLoading(false)),
    [],
  );

  useEffect(() => {
    loadConnections();
  }, [loadConnections]);

  // How many channels the account holds: a connect past them is stopped before OAuth begins.
  const loadUsage = useCallback(() => {
    return getUsage()
      .then((usage) => {
        setSocialLimit(usage.metrics.social_accounts.limit);
        setEnforcementEnabled(usage.enforcement_enabled);
        setChannelPlan(usage.channels);
      })
      .catch((err) => {
        console.error("Failed to load usage:", err);
      })
      .finally(() => setUsageLoaded(true));
  }, []);

  useEffect(() => {
    void loadUsage();
  }, [loadUsage]);

  // Back on this tab: a channel connected in another one takes room here too, or a connect past
  // the plan's channels is refused only after the provider's page (INFRA stuck-user-2994ffff).
  // And one reconnected over this page (ReconnectHost) shows as connected, a plan changed over it opens or
  // pauses channels.
  useEffect(() => {
    const onChanged = () => {
      void loadConnections();
      void loadUsage();
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") onChanged();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener(CONNECTORS_CHANGED_EVENT, onChanged);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener(CONNECTORS_CHANGED_EVENT, onChanged);
    };
  }, [loadConnections, loadUsage]);

  useCreditPurchaseReturn({
    onCredited: loadUsage,
    onSettled: loadUsage,
  });

  const { justCompletedIds } = useConnectionsLive({
    connections,
    reload: loadConnections,
  });

  // Opens the platform's connect modal after callers apply the plan cap.
  const openConnectModal = useCallback((platformId: string) => {
    if (isConnectKey(platformId) && offered.includes(platformId)) setConnectKey(platformId);
  }, [offered]);

  const startAdding = () => {
    if (!planFirst()) setAdding(true);
  };

  const handleConnect = (platformId: string, isReconnect = false, connectionId?: string) => {
    // A link or a Reconnect names a way in this copy may have no app for: the network's other one.
    const key = isConnectKey(platformId) ? offeredKeyFor(platformId, offered) : null;
    if (!key) return;
    setReconnectId(isReconnect ? connectionId ?? null : null);
    if (planFirst()) return;

    // Gate net-new connects by plan capacity. Reconnecting an existing account
    // never grows the count, so it bypasses this cap; the backend remains the write gate.
    const overPlanCap =
      !isReconnect &&
      enforcementEnabled &&
      socialLimit !== null &&
      slotUsingCount(connections) >= socialLimit;

    if (overPlanCap) {
      void openMoreChannels(channelPlan);
      return;
    }

    openConnectModal(key);
  };

  // Consume a connect handoff only after BOTH account count and usage
  // capacity are loaded. Opening OAuth on mount used null defaults and bypassed
  // the plan's channel limit for a user already at it.
  //
  // A real mount, and a same-route `<Link>` to `?connect=` (no remount; the
  // query arrives through `ConnectQueryWatch`).
  useEffect(() => {
    if (isLoading || !usageLoaded) return;
    const url = new URL(window.location.href);
    const requested = url.searchParams.get("connect");
    if (!isConnectKey(requested)) return;
    if (!catalog && !offered.includes(requested)) return;
    // `&reconnect=1` (MCP get_connect_link for a revoked or expired account):
    // the flow the card's Reconnect button opens, past the plan's account cap
    // — the account is already counted, and the callback updates it.
    // `&account=<connection id>`: which account it reconnects.
    const reconnect = url.searchParams.get("reconnect") === "1";
    const account = url.searchParams.get("account") ?? undefined;
    url.searchParams.delete("connect");
    url.searchParams.delete("reconnect");
    url.searchParams.delete("account");
    // One handoff from the URL (an external system) once both loads land; the
    // query is scrubbed below, so it never re-fires.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    handleConnect(requested, reconnect, account);
    // `null`, not `window.history.state`: Next skips its router sync for its own
    // state object, so `useSearchParams` kept the consumed `?connect=` and a
    // second same-route Reconnect changed nothing ConnectQueryWatch could see.
    // Next copies its internal state onto the entry itself.
    window.history.replaceState(null, "", `${url.pathname}${url.search}`);
    // Query scrubbing makes this one-shot under StrictMode effect replay.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoading, usageLoaded, catalog, offered, connectQuery]);

  const handleDisconnect = async (connectionId: string) => {
    // One DELETE per account at a time: a double click on the confirm sent two,
    // and said "Disconnected" and "Failed to disconnect" together.
    if (disconnectingRef.current.has(connectionId)) return;
    disconnectingRef.current.add(connectionId);
    setDisconnecting(connectionId);
    try {
      await disconnectConnection(connectionId);
      // social_account_disconnected is fired server-side from DELETE /accounts/{id}.
      // The panel over the list counts connections: re-read it too.
      await Promise.all([loadConnections(), loadUsage()]);
      toast.success(
        intl.formatMessage({
          id: "accounts.toast.disconnected",
          defaultMessage: "Disconnected successfully",
        }),
      );
    } catch (err) {
      console.error("Failed to disconnect:", err);
      toast.error(
        intl.formatMessage({
          id: "accounts.toast.disconnect_failed",
          defaultMessage: "Failed to disconnect",
        }),
      );
    } finally {
      disconnectingRef.current.delete(connectionId);
      setDisconnecting(null);
    }
  };

  const offerFailedDeliveryRetry = useCallback(
    (connection: ConnectorResponse) => offerFailedDeliveryRetryFor(connection, intl),
    [intl],
  );

  const handleConnected = useCallback(
    (connection: ConnectorResponse, trainVoice = true) => {
      if (trainVoice) {
        toast.loading(
          intl.formatMessage({
            id: "accounts.toast.training",
            defaultMessage: "Analysing the channel's posts...",
          }),
          { id: TRAINING_TOAST_ID, duration: Infinity },
        );
      }
      void loadConnections();
      void offerFailedDeliveryRetry(connection);
    },
    [intl, loadConnections, offerFailedDeliveryRetry],
  );

  const handleRetryAnalysis = async (connectionId: string) => {
    const connection = connections.find((c) => c.id === connectionId);
    // Another network has no analysis to retry: its id sent to the Threads
    // retry ran Threads analysis on a LinkedIn token.
    if (!canRetryAnalysis(connection?.platform)) return;
    setRetrying(connectionId);
    // Enter the server's accepted state immediately. FastAPI's background task
    // keeps the proxied request open until analysis finishes, so waiting for
    // the response leaves the card on "Error" and never starts the poller.
    setConnections((current) =>
      current.map((connection) =>
        connection.id === connectionId
          ? {
              ...connection,
              processing_status: "processing",
              processing_error: null,
              processing_stage: "fetching_posts",
              posts_fetched_count: 0,
            }
          : connection,
      ),
    );
    try {
      if (connection?.platform === "x") {
        await retryXAnalysis(connectionId);
      } else if (connection?.platform === "bluesky") {
        await retryBlueskyAnalysis(connectionId);
      } else if (connection?.platform === "threads") {
        await retryAnalysis(connectionId);
      }
      await loadConnections();
    } catch (err) {
      // X answers 409 when the run is neither errored nor stale by the
      // server's clock — this card was simply showing a stale view. That is
      // "still running", not a failure: re-read the row and say nothing. The
      // welcome wizard treats the same 409 the same way.
      if (
        err instanceof ApiError &&
        err.status === 409 &&
        connection?.platform === "x"
      ) {
        await loadConnections();
        return;
      }
      console.error("Failed to retry analysis:", err);
      // Restore the authoritative state when validation or the retry itself
      // fails (for example, a legacy X connection requiring reconnection).
      await loadConnections();
      // A legacy X connection opens the reconnect modal globally — don't double-toast.
      if (!isXReauthError(err)) {
        toast.error(
          intl.formatMessage({
            id: "accounts.toast.retry_failed",
            defaultMessage: "Failed to retry analysis",
          }),
        );
      }
    } finally {
      setRetrying(null);
    }
  };

  // Settings → Channels (was the /accounts page).
  const reconnecting = connections.find((c) => c.id === reconnectId);

  return (
    <SettingsSection
      title={intl.formatMessage({
        id: "settings.tabs.channels",
        defaultMessage: "Channels",
      })}
      description={intl.formatMessage({
        id: "accounts.page.description",
        defaultMessage: "Connect and manage your social media channels.",
      })}
      // The header's lime Add once a channel is listed; with
      // none, the empty state's own button is the one action.
      actions={
        !isLoading && connections.some((c) => offered.some((key) => connectKeyPlatform(key) === c.platform)) && (
          <Button
            variant="accent"
            className="max-sm:h-11"
            onClick={startAdding}
            data-testid="add-account-header"
          >
            <Plus className="size-4" />
            {intl.formatMessage({ id: "accounts.grid.add_button", defaultMessage: "Add channel" })}
          </Button>
        )
      }
    >
      <ChannelPlanPanel
        summary={channelPlan}
        onMore={() => void openMoreChannels(channelPlan)}
      />
      <AccountsGrid
        connections={connections}
        isLoading={isLoading}
        disconnecting={disconnecting}
        retrying={retrying}
        justCompletedIds={justCompletedIds}
        onConnect={handleConnect}
        onDisconnect={handleDisconnect}
        onRetryAnalysis={handleRetryAnalysis}
        onAdd={startAdding}
      />
      {/* A copy people run themselves: the networks it connects only through Postory Cloud, greyed. */}
      {!isLoading && <CloudOfferCards />}
      <AddChannelDialog
        open={adding}
        onOpenChange={setAdding}
        keys={offered}
        onPick={(key) => handleConnect(key)}
      />

      <Suspense fallback={null}>
        <AccountsDataHandoff />
        <ConnectQueryWatch onChange={setConnectQuery} />
      </Suspense>

      {/* social_account_connected is fired server-side from POST /accounts/{platform}/callback. */}
      {connectKey && (
        <PlatformConnectModal
          key={`${connectKey}:${reconnectId ?? ""}`}
          platform={connectKey}
          open
          initialHandle={reconnectHandleFor(connectKey, reconnecting)}
          manageUrl={reconnecting?.manage_url}
          reconnecting={reconnecting}
          onOpenChange={(open) => { if (!open) setConnectKey(null); }}
          entryPoint="accounts_page"
          // An account held by Postory Cloud has no posts read here, and only an analysis that runs is waited for.
          onConnected={(connection) => handleConnected(connection, !connection.manage_url && connection.processing_status === "processing")}
        />
      )}
    </SettingsSection>
  );
}
