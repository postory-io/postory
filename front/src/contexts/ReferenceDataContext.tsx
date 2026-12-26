"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { AllReferences } from "@/types/reference";
import { fetchReferences } from "@/services/references";
import { AuthContext } from "@/contexts/AuthContext";

export interface ReferenceDataContextType {
  data: AllReferences | null;
  isLoading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  /**
   * Re-read the catalogue with no loading state, for a model menu on open: a local
   * subscription's state (a login done meanwhile, a limit spent) shows. Only while
   * the catalogue has model sections; otherwise it does nothing and sends nothing.
   * A failed read keeps what is shown.
   */
  reloadQuietly: () => Promise<void>;
}

export const ReferenceDataContext = createContext<
  ReferenceDataContextType | undefined
>(undefined);

/**
 * Keeps the provider available app-wide without fetching the catalogue on
 * routes that never consume it (for example public marketing and tool pages).
 */
export const ReferenceDataLoadContext = createContext<() => void>(() => {});

/** While the page has no catalogue and its read failed: read again this often, and never sooner than the gap. */
export const FAILED_READ_RETRY_MS = 20_000;
export const FAILED_READ_GAP_MS = 3_000;

interface ReferenceDataProviderProps {
  children: React.ReactNode;
}

export function ReferenceDataProvider({
  children,
}: ReferenceDataProviderProps) {
  const auth = useContext(AuthContext);
  const user = auth?.user;
  // The providers turned on, as one stable key: "claude,codex". Any change re-reads the catalogue.
  const enabledKeys = user?.local_ai_available === true
    ? Object.keys(user.local_subscriptions ?? {}).filter((key) => user.local_subscriptions?.[key] === true).sort().join(",")
    : "";
  const scope = `${user?.id ?? "guest"}:${enabledKeys}`;
  const [data, setData] = useState<AllReferences | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const hasRequestedInitialLoad = useRef(false);
  // The catalogue last set, for reloadQuietly (a stable callback), and its read in flight.
  const dataRef = useRef<AllReferences | null>(null);
  const quietReload = useRef<Promise<void> | null>(null);
  const previousScope = useRef(scope);
  const readGeneration = useRef(0);
  // When the last read failed with no catalogue to show; null while one runs or there is one.
  const failedAt = useRef<number | null>(null);

  // Remove disabled providers in the same render; a pending catalogue read cannot re-enable them.
  const visibleData = useMemo(() => {
    if (!data || !auth) return data;
    const on = new Set(enabledKeys ? enabledKeys.split(",") : []);
    const enabled = (key: string) => on.has(key);
    return {
      ...data,
      aiModels: data.aiModels.filter((model) => !model.section || enabled(model.section)),
      modelSections: data.modelSections?.filter((section) => enabled(section.key)),
    };
  }, [data, auth, enabledKeys]);

  const loadData = useCallback(async () => {
    const generation = ++readGeneration.current;
    failedAt.current = null;
    setIsLoading(true);
    setError(null);

    try {
      const freshData = await fetchReferences();
      if (generation !== readGeneration.current) return;
      dataRef.current = freshData;
      setData(freshData);
    } catch (err) {
      if (generation !== readGeneration.current) return;
      if (!dataRef.current) failedAt.current = Date.now();
      setError(
        err instanceof Error ? err.message : "Failed to load reference data"
      );
    } finally {
      if (generation === readGeneration.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (previousScope.current === scope) return;
    previousScope.current = scope;
    readGeneration.current++;
    quietReload.current = null;
    if (hasRequestedInitialLoad.current) void loadData();
  }, [scope, loadData]);

  const refresh = useCallback(async () => {
    hasRequestedInitialLoad.current = true;
    await loadData();
  }, [loadData]);

  const reloadQuietly = useCallback(() => {
    if (auth && !enabledKeys) return Promise.resolve();
    if (!dataRef.current?.modelSections?.length) return Promise.resolve();
    if (quietReload.current) return quietReload.current;
    const generation = readGeneration.current;
    const run = fetchReferences()
      .then((freshData) => {
        if (generation !== readGeneration.current) return;
        // Nothing changed: no new catalogue object, so no consumer re-renders.
        if (JSON.stringify(freshData) === JSON.stringify(dataRef.current)) return;
        dataRef.current = freshData;
        setData(freshData);
      })
      // The menu keeps the state it shows; its next open reads again.
      .catch(() => {})
      .finally(() => {
        if (quietReload.current === run) quietReload.current = null;
      });
    quietReload.current = run;
    return run;
  }, [auth, enabledKeys]);

  // Back from the terminal where the local AI was started or logged in: re-read, so no
  // button keeps saying it is not ready. Listens only while there are model sections.
  const hasSections = !!visibleData?.modelSections?.length;
  useEffect(() => {
    if (!hasSections) return;
    const onFocus = () => void reloadQuietly();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [hasSections, reloadQuietly]);

  const retryFailed = useCallback(() => {
    if (failedAt.current === null || Date.now() - failedAt.current < FAILED_READ_GAP_MS) return;
    void loadData();
  }, [loadData]);

  // The first read failed (a weak connection, a short outage): without a catalogue the chat has
  // no message box, so it is read again once the page or the connection is back, and now and then.
  const hasFailed = !data && !isLoading && error !== null;
  useEffect(() => {
    if (!hasFailed) return;
    const retry = () => { if (document.visibilityState !== "hidden") retryFailed(); };
    const timer = window.setInterval(retry, FAILED_READ_RETRY_MS);
    window.addEventListener("focus", retry);
    window.addEventListener("online", retry);
    document.addEventListener("visibilitychange", retry);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", retry);
      window.removeEventListener("online", retry);
      document.removeEventListener("visibilitychange", retry);
    };
  }, [hasFailed, retryFailed]);

  const ensureLoaded = useCallback(() => {
    if (hasRequestedInitialLoad.current) {
      retryFailed();
      return;
    }
    hasRequestedInitialLoad.current = true;
    void loadData();
  }, [loadData, retryFailed]);

  const value = useMemo(
    () => ({ data: visibleData, isLoading, error, refresh, reloadQuietly }),
    [visibleData, isLoading, error, refresh, reloadQuietly]
  );

  return (
    <ReferenceDataLoadContext.Provider value={ensureLoaded}>
      <ReferenceDataContext.Provider value={value}>
        {children}
      </ReferenceDataContext.Provider>
    </ReferenceDataLoadContext.Provider>
  );
}
