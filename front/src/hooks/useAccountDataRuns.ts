"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { defaultAccountDataApi, type AccountDataApi } from "@/services/accountData";
import type { AccountDataRun } from "@/types/accountData";

const PAGE_SIZE = 15;

export interface UseAccountDataRunsOptions {
  api?: AccountDataApi;
  enabled?: boolean;
  pageSize?: number;
  /** Change this to force a refetch — e.g. when a run just finished. */
  reloadToken?: number;
}

export interface UseAccountDataRunsReturn {
  runs: AccountDataRun[];
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  error: Error | null;
  loadMore: () => void;
  reload: () => void;
}

/**
 * The run history for one connection, keyset-paged on
 * `(created_at, id)` — the same cursor pair `list_scans` uses, so a run
 * inserted while the user is reading page 2 cannot shift the window and hide a
 * row.
 */
export function useAccountDataRuns(
  connectionId: string | null,
  options: UseAccountDataRunsOptions = {},
): UseAccountDataRunsReturn {
  const {
    api = defaultAccountDataApi,
    enabled = true,
    pageSize = PAGE_SIZE,
    reloadToken = 0,
  } = options;

  const [runs, setRuns] = useState<AccountDataRun[]>([]);
  const [loading, setLoading] = useState<boolean>(!!connectionId && enabled);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  const genRef = useRef(0);
  const inFlightRef = useRef(false);
  const apiRef = useRef(api);
  apiRef.current = api;

  const fetchFirstPage = useCallback(async () => {
    if (!connectionId || !enabled) return;
    const gen = genRef.current;
    inFlightRef.current = true;
    try {
      const page = await apiRef.current.listRuns(connectionId, { limit: pageSize });
      if (gen !== genRef.current) return;
      setRuns(page.runs);
      setHasMore(page.has_more);
      setError(null);
    } catch (e) {
      if (gen !== genRef.current) return;
      setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (gen === genRef.current) setLoading(false);
      inFlightRef.current = false;
    }
  }, [connectionId, enabled, pageSize]);

  useEffect(() => {
    genRef.current += 1;
    /* eslint-disable react-hooks/set-state-in-effect */
    setRuns([]);
    setHasMore(false);
    setError(null);
    setLoading(!!connectionId && enabled);
    /* eslint-enable react-hooks/set-state-in-effect */
    inFlightRef.current = false;
    if (!connectionId || !enabled) return;
    void fetchFirstPage();
    return () => {
      genRef.current += 1;
    };
  }, [connectionId, enabled, reloadToken, fetchFirstPage]);

  const loadMore = useCallback(() => {
    if (!connectionId || !enabled || !hasMore || inFlightRef.current) return;
    const last = runs[runs.length - 1];
    if (!last) return;
    const seenIds = new Set(runs.map((r) => r.id));
    const gen = genRef.current;
    inFlightRef.current = true;
    setLoadingMore(true);
    apiRef.current
      .listRuns(connectionId, {
        limit: pageSize,
        before_created_at: last.created_at,
        before_id: last.id,
      })
      .then((page) => {
        if (gen !== genRef.current) return;
        // A concurrent insert can only add rows NEWER than the cursor, so a
        // duplicate here would mean the server paged wrong — drop it rather
        // than render the same run twice.
        const fresh = page.runs.filter((r) => !seenIds.has(r.id));
        setRuns((prev) => [...prev, ...fresh]);
        // A page that adds nothing new cannot advance the cursor, so believing
        // its `has_more` would re-request the same page forever.
        setHasMore(fresh.length > 0 && page.has_more);
      })
      .catch((e: unknown) => {
        if (gen !== genRef.current) return;
        setError(e instanceof Error ? e : new Error(String(e)));
      })
      .finally(() => {
        if (gen === genRef.current) setLoadingMore(false);
        inFlightRef.current = false;
      });
  }, [connectionId, enabled, hasMore, pageSize, runs]);

  const reload = useCallback(() => {
    void fetchFirstPage();
  }, [fetchFirstPage]);

  return { runs, loading, loadingMore, hasMore, error, loadMore, reload };
}
