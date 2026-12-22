"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

import { ensureNetworksLoaded } from "@/contexts/NetworksContext";
import { hasAccountData } from "@/lib/accountDataPlatforms";
import { connectorNeedsReconnect } from "@/lib/connectorStatus";
import { listConnectors } from "@/services/connectors";
import {
  ANALYTICS_PERIODS,
  getAnalyticsOverview,
  type AnalyticsPeriod,
  type AnalyticsOverview,
} from "@/services/analytics";
import type { ConnectorResponse } from "@/types/connector";

export interface AnalyticsState {
  /** The accounts whose network has a channel archive; null while they load. */
  accounts: ConnectorResponse[] | null;
  accountsError: boolean;
  connectionId: string | null;
  period: AnalyticsPeriod;
  /** The picked account's last overview — kept on screen while another period loads. */
  overview: AnalyticsOverview | null;
  loading: boolean;
  error: boolean;
  setConnectionId: (id: string) => void;
  setPeriod: (period: AnalyticsPeriod) => void;
  retry: () => void;
  /** Re-read the accounts (each row's `data_summary.refreshed_at`) and the overview — after a refresh. */
  reload: () => void;
}

/** The accounts the page can show (their network's `archive` capability, from
 *  the catalog), in the order the accounts list gives them. */
export function analyticsAccounts(connectors: ConnectorResponse[]): ConnectorResponse[] {
  return connectors.filter((c) => hasAccountData(c.platform));
}

/**
 * The channel Analytics opens on when the URL names none: the first one that
 * needs no reconnect (the Channels page's "Reconnect needed": an expired,
 * revoked or failed token, or a forced re-auth) and holds data, then the first
 * that needs none, then the list's order — never a channel waiting on a
 * reconnect while a healthy one exists.
 */
export function defaultAnalyticsAccount(accounts: ConnectorResponse[]): ConnectorResponse | null {
  const healthy = accounts.filter((a) => !connectorNeedsReconnect(a));
  const withData = (a: ConnectorResponse) => (a.data_summary?.posts ?? 0) > 0 || !!a.data_summary?.refreshed_at;
  return healthy.find(withData) ?? healthy[0] ?? accounts.find(withData) ?? accounts[0] ?? null;
}

/** Old rows still spell X "twitter"; the URL may too. */
const networkId = (platform: string | null | undefined) => {
  const id = platform?.trim().toLowerCase() || null;
  return id === "twitter" ? "x" : id;
};

/**
 * The channel the URL asks for: `?account=<id>` when it is still connected,
 * else `?platform=<network>`'s channel (the healthy one first, as
 * `defaultAnalyticsAccount` orders), else the page's default — never another
 * network's channel while the named network has one.
 */
export function resolveAnalyticsAccount(
  accounts: ConnectorResponse[],
  account: string | null,
  platform: string | null,
): ConnectorResponse | null {
  const named = account ? accounts.find((a) => a.id === account) : undefined;
  if (named) return named;
  const network = networkId(platform);
  const onNetwork = network ? accounts.filter((a) => networkId(a.platform) === network) : [];
  return defaultAnalyticsAccount(onNetwork.length > 0 ? onNetwork : accounts);
}

/** Fired after the page writes its own query, so the store re-reads it (popstate covers Back/Forward). */
const QUERY_EVENT = "analytics:query";

function subscribeQuery(onChange: () => void): () => void {
  window.addEventListener("popstate", onChange);
  window.addEventListener(QUERY_EVENT, onChange);
  return () => {
    window.removeEventListener("popstate", onChange);
    window.removeEventListener(QUERY_EVENT, onChange);
  };
}
const readQuery = () => window.location.search;
const serverQuery = () => "";

/** `?days=` (`today`, `yesterday` or a number of days) as a period the page offers, or the fallback. */
function parsePeriod(raw: string | null, fallback: AnalyticsPeriod): AnalyticsPeriod {
  return ANALYTICS_PERIODS.find((period) => String(period) === raw) ?? fallback;
}

/** A pick goes into the URL as a new history entry, so reload, Back and a bookmark keep it. */
function writeQuery(account: string | null, period: AnalyticsPeriod) {
  const params = new URLSearchParams(window.location.search);
  if (account) params.set("account", account);
  else params.delete("account");
  // The account now says which channel; a `platform=` left beside it would only mislead.
  params.delete("platform");
  params.set("days", String(period));
  const next = `?${params.toString()}`;
  if (next === window.location.search) return;
  window.history.pushState(null, "", `${window.location.pathname}${next}${window.location.hash}`);
  window.dispatchEvent(new Event(QUERY_EVENT));
}

/** The channel the open resolved to goes into the URL in place (no history entry): a
 *  re-read of the accounts after a refresh, or a reload, keeps it on screen. */
function pinAccount(account: string) {
  const params = new URLSearchParams(window.location.search);
  params.set("account", account);
  params.delete("platform");
  const next = `?${params.toString()}`;
  if (next === window.location.search) return;
  window.history.replaceState(window.history.state, "", `${window.location.pathname}${next}${window.location.hash}`);
  window.dispatchEvent(new Event(QUERY_EVENT));
}

/**
 * The page's data: the accounts, the picked account and period, and that
 * pair's overview. The pick lives in the URL (`?account=&days=`, or a link's
 * `?platform=`), resolved by `resolveAnalyticsAccount` and then pinned there as
 * `account=`. A switch keeps the previous
 * overview until the new one lands (no skeleton flash); an answer for a pair
 * no longer picked is dropped.
 */
export function useAnalytics(initialPeriod: AnalyticsPeriod = 30): AnalyticsState {
  const [accounts, setAccounts] = useState<ConnectorResponse[] | null>(null);
  const [accountsError, setAccountsError] = useState(false);
  const [accountsToken, setAccountsToken] = useState(0);
  const query = new URLSearchParams(useSyncExternalStore(subscribeQuery, readQuery, serverQuery));
  const wanted = query.get("account");
  const wantedPlatform = query.get("platform");
  const period = parsePeriod(query.get("days"), initialPeriod);
  // Resolved only once the accounts are in, from the URL read in that same render:
  // no channel exists before it, so nothing (the open's refresh) runs on a transient default.
  const connectionId = accounts ? (resolveAnalyticsAccount(accounts, wanted, wantedPlatform)?.id ?? null) : null;
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [attempt, setAttempt] = useState(0);
  // The request the last answer was for; loading = the current one has none yet.
  const [settled, setSettled] = useState<{ key: string; error: boolean } | null>(null);
  const key = connectionId ? `${connectionId}|${period}|${attempt}` : null;

  useEffect(() => {
    let live = true;
    // The catalog first: which networks have data is its `archive` capability.
    Promise.all([listConnectors(), ensureNetworksLoaded()])
      .then(([res]) => {
        if (!live) return;
        const usable = analyticsAccounts(res.connectors);
        setAccounts(usable);
      })
      .catch((err: unknown) => {
        if (!live) return;
        // A re-read after a refresh keeps the list it has.
        if (accountsToken > 0) {
          console.error("analytics: accounts failed to reload", err);
          return;
        }
        setAccountsError(true);
        setAccounts([]);
        console.error("analytics: accounts failed to load", err);
      });
    return () => {
      live = false;
    };
  }, [accountsToken]);

  useEffect(() => {
    if (connectionId && connectionId !== wanted) pinAccount(connectionId);
  }, [connectionId, wanted]);

  useEffect(() => {
    if (!connectionId || !key) return;
    let live = true;
    getAnalyticsOverview(connectionId, period)
      .then((res) => {
        if (!live) return;
        setOverview(res);
        setSettled({ key, error: false });
      })
      .catch((err: unknown) => {
        if (!live) return;
        setSettled({ key, error: true });
        console.error("analytics: overview failed to load", err);
      });
    return () => {
      live = false;
    };
  }, [connectionId, period, key]);

  const loading = key !== null && settled?.key !== key;
  const error = settled !== null && settled.key === key && settled.error;

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const reload = useCallback(() => {
    setAccountsToken((n) => n + 1);
    setAttempt((n) => n + 1);
  }, []);
  const setConnectionId = useCallback((id: string) => writeQuery(id, period), [period]);
  const setPeriod = useCallback((next: AnalyticsPeriod) => writeQuery(connectionId, next), [connectionId]);

  return {
    accounts,
    accountsError,
    connectionId,
    period,
    // Only the picked account's: after a period change the last one stays (dimmed)
    // until the new one lands; after an account switch another account's numbers
    // never show under its name — loading and error states do.
    overview: overview && overview.connection_id === connectionId ? overview : null,
    loading,
    error,
    setConnectionId,
    setPeriod,
    retry,
    reload,
  };
}
