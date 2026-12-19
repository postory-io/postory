"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  defaultAccountDataApi,
  subscribeAccountDataChanges,
  type AccountDataApi,
} from "@/services/accountData";
import type { AccountDataSummary } from "@/types/accountData";

export interface UseAccountDataOptions {
  /** Inject another client; defaults to the owner routes. */
  api?: AccountDataApi;
  /** False keeps the hook mounted but silent — the drawer is closed. */
  enabled?: boolean;
}

export interface UseAccountDataReturn {
  summary: AccountDataSummary | null;
  loading: boolean;
  error: Error | null;
  reload: () => Promise<void>;
}

/**
 * The `GET /data` summary for one connection.
 *
 * Subscribes to the change bus so a refresh finished anywhere re-reads this
 * copy.
 */
export function useAccountData(
  connectionId: string | null,
  options: UseAccountDataOptions = {},
): UseAccountDataReturn {
  const { api = defaultAccountDataApi, enabled = true } = options;

  const [summary, setSummary] = useState<AccountDataSummary | null>(null);
  const [loading, setLoading] = useState<boolean>(!!connectionId && enabled);
  const [error, setError] = useState<Error | null>(null);

  // Bumped on every connection/enabled switch so a resolving fetch for the
  // previous one can never write into the current one's state.
  const genRef = useRef(0);
  const apiRef = useRef(api);
  useEffect(() => {
    apiRef.current = api;
  });
  // One request at a time, plus at most one trailing one. A single mutation
  // reaches this hook from several directions at once (the page's own
  // callback, the change bus, a tab returning to the front), and without this
  // each one was its own `GET /data`. The trailing fetch is what keeps the
  // last state honest: whoever asked while a request was already out gets a
  // fresh read afterwards, so a mutation can never be missed — it just costs
  // one extra request instead of N.
  const inFlightRef = useRef<Promise<void> | null>(null);
  const queuedRef = useRef(false);

  const fetchOnce = useCallback(async () => {
    if (!connectionId) return;
    const gen = genRef.current;
    try {
      const next = await apiRef.current.getSummary(connectionId);
      if (gen !== genRef.current) return;
      setSummary(next);
      setError(null);
    } catch (e) {
      if (gen !== genRef.current) return;
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (gen === genRef.current) setLoading(false);
    }
  }, [connectionId]);

  const fetchSummary = useCallback(async () => {
    if (!connectionId || !enabled) return;
    const pending = inFlightRef.current;
    if (pending) {
      queuedRef.current = true;
      // Resolves when the current request lands — the caller is not made to
      // wait for the trailing one it just booked.
      return pending;
    }
    // Every ref touch below is guarded on the generation this pump started in:
    // a request still in flight when the connection changes must not clear the
    // NEW connection's in-flight marker, nor eat the trailing fetch it queued.
    const gen = genRef.current;
    const pump = (async () => {
      try {
        do {
          queuedRef.current = false;
          await fetchOnce();
        } while (queuedRef.current && gen === genRef.current);
      } finally {
        if (gen === genRef.current) {
          inFlightRef.current = null;
          queuedRef.current = false;
        }
      }
    })();
    inFlightRef.current = pump;
    return pump;
  }, [connectionId, enabled, fetchOnce]);

  useEffect(() => {
    genRef.current += 1;
    // A request for the previous connection must not be able to satisfy — or
    // queue a trailing fetch for — the new one.
    inFlightRef.current = null;
    queuedRef.current = false;
    /* eslint-disable react-hooks/set-state-in-effect */
    // Synchronous reset keyed on the connection: without it the previous
    // account's totals stay on screen under the new one until the fetch lands.
    setSummary(null);
    setError(null);
    setLoading(!!connectionId && enabled);
    /* eslint-enable react-hooks/set-state-in-effect */
    if (!connectionId || !enabled) return;
    void fetchSummary();
    return () => {
      genRef.current += 1;
    };
  }, [connectionId, enabled, fetchSummary]);

  useEffect(() => {
    if (!connectionId || !enabled) return;
    return subscribeAccountDataChanges((changed) => {
      if (changed !== connectionId) return;
      void fetchSummary();
    });
  }, [connectionId, enabled, fetchSummary]);

  // A refresh can be started where this hook cannot hear it: the chat, an AI
  // app, another tab. Coming back to the front re-reads the summary.
  useEffect(() => {
    if (!connectionId || !enabled) return;
    if (typeof document === "undefined") return;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") return;
      void fetchSummary();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [connectionId, enabled, fetchSummary]);

  return { summary, loading, error, reload: fetchSummary };
}
