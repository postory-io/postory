"use client";

import { useEffect, useRef, useState } from "react";
import analytics from "@/lib/analytics";

import { ApiError } from "@/services/api";
import { defaultAccountDataApi, type AccountDataApi } from "@/services/accountData";
import { isRunActive, type AccountDataRun } from "@/types/accountData";

const POLL_INTERVAL_MS = 1000;

// Stop polling after this many consecutive 404s — the run is gone (a disconnect
// cascaded it away, or the id is wrong); hammering the API every second helps
// nobody.
const MAX_NOT_FOUND = 3;

// Surface transient (non-404) failures only after this many consecutive misses
// while a run is already on screen — a single network blip must not replace a
// healthy progress bar with an error.
const MAX_TRANSIENT_FAILURES = 3;

// Client ceiling, 30 minutes rather than the checker's 9: a 1,000 + 1,000
// import legitimately walks ~100 provider pages. Anchored to VISIBLE polling
// time, not wall clock — a tab left in the background for an hour must come
// back to a live poll, not to a run declared stalled while nobody was watching.
export const MAX_ACTIVE_POLL_MS = 30 * 60 * 1000;

export interface UseAccountDataRunOptions {
  api?: AccountDataApi;
  /** False stops the poll dead — the drawer is closed. */
  enabled?: boolean;
  /** Paint from the summary's `active_run` before the first poll lands. */
  initialRun?: AccountDataRun | null;
  /** Called once, when a polled run reaches a terminal status. */
  onTerminal?: (run: AccountDataRun) => void;
}

export interface UseAccountDataRunReturn {
  run: AccountDataRun | null;
  error: Error | null;
  /** The run is gone, as opposed to a transient fetch failure worth retrying. */
  notFound: boolean;
  /** The 30-minute ceiling was hit — polling has stopped. */
  stalled: boolean;
  isLoading: boolean;
}

/**
 * Polls one account-data run every second while it is pending or running.
 *
 * The shape of a run poll — generation guard, 3×404, 3
 * transient failures, a client ceiling — and adds the two things a drawer needs
 * that a full page does not: it stops entirely when the drawer closes, and it
 * pauses while the browser tab is hidden.
 */
export function useAccountDataRun(
  connectionId: string | null,
  runId: string | null,
  options: UseAccountDataRunOptions = {},
): UseAccountDataRunReturn {
  const { api = defaultAccountDataApi, enabled = true, initialRun = null, onTerminal } = options;

  const [run, setRun] = useState<AccountDataRun | null>(initialRun);
  const [error, setError] = useState<Error | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [stalled, setStalled] = useState(false);
  const [isLoading, setIsLoading] = useState<boolean>(!!runId && !initialRun);

  // Bumped whenever the run changes (or on unmount) so an in-flight response
  // for run A can never write state after run B started.
  const generationRef = useRef(0);
  const apiRef = useRef(api);
  apiRef.current = api;
  const onTerminalRef = useRef(onTerminal);
  onTerminalRef.current = onTerminal;
  // Read at poll start only — a caller rebuilding the seed object every render
  // must not restart the poll.
  const initialRunRef = useRef(initialRun);
  initialRunRef.current = initialRun;

  useEffect(() => {
    generationRef.current += 1;
    const generation = generationRef.current;
    const seed = initialRunRef.current;

    /* eslint-disable react-hooks/set-state-in-effect */
    // Synchronous reset keyed on the run id — the drawer stays mounted across
    // runs, so without this the previous run's progress lingers under the new
    // one until the first poll lands.
    setRun(seed && seed.id === runId ? seed : null);
    setError(null);
    setNotFound(false);
    setStalled(false);
    setIsLoading(!!runId && !(seed && seed.id === runId));
    /* eslint-enable react-hooks/set-state-in-effect */

    if (!runId || !connectionId || !enabled) return;

    let timer: ReturnType<typeof setTimeout> | null = null;
    let notFoundCount = 0;
    let transientFailures = 0;
    let latest: AccountDataRun | null = seed && seed.id === runId ? seed : null;
    let terminalNotified = false;

    // Visible-only elapsed accounting for the ceiling.
    let visibleMs = 0;
    let visibleSince = isHidden() ? null : Date.now();
    const bankVisibleTime = () => {
      if (visibleSince !== null) {
        visibleMs += Date.now() - visibleSince;
        visibleSince = null;
      }
    };

    const live = () => generation === generationRef.current;

    const fetchOnce = async () => {
      try {
        const next = await apiRef.current.getRun(connectionId, runId);
        if (!live()) return;
        latest = next;
        notFoundCount = 0;
        transientFailures = 0;
        setRun(next);
        setError(null);
        setNotFound(false);
        setIsLoading(false);
        if (!isRunActive(next) && !terminalNotified) {
          terminalNotified = true;
          onTerminalRef.current?.(next);
        }
      } catch (e) {
        if (!live()) return;
        const err = e instanceof Error ? e : new Error(String(e));
        if (e instanceof ApiError && e.status === 404) {
          notFoundCount += 1;
          if (notFoundCount >= MAX_NOT_FOUND) {
            setNotFound(true);
            setError(new Error("This run no longer exists."));
          }
        } else {
          transientFailures += 1;
          // While a run is visibly in progress a blip stays silent and polling
          // continues; with nothing on screen there is nothing better to show.
          if (latest === null || transientFailures >= MAX_TRANSIENT_FAILURES) {
            setError(err);
          }
        }
        setIsLoading(false);
      }
    };

    const schedule = () => {
      timer = setTimeout(tick, POLL_INTERVAL_MS);
    };

    const tick = async () => {
      if (!live()) return;
      if (isHidden()) {
        // Paused, not stopped: keep the timer alive so the run resumes the
        // instant the tab comes back, and stop the ceiling's clock meanwhile.
        bankVisibleTime();
        schedule();
        return;
      }
      if (visibleSince === null) visibleSince = Date.now();

      await fetchOnce();
      if (!live()) return;
      if (latest && !isRunActive(latest)) return;
      if (notFoundCount >= MAX_NOT_FOUND) return;

      const activeMs = visibleMs + (visibleSince === null ? 0 : Date.now() - visibleSince);
      if (activeMs > MAX_ACTIVE_POLL_MS) {
        // The run held credits at creation. Reaching this ceiling means the
        // server-side reaper never flipped it, so nothing settled the hold and
        // nothing was logged server-side. Fires at most once per run.
        analytics.capture("$exception", {
          $exception_type: "AccountDataRunPollCeiling",
          $exception_message: "X account data run never reached a terminal state",
          $exception_source: "frontend",
          source: "frontend",
          error_origin: "account_data_run_poll",
          connection_id: connectionId,
          run_id: runId,
          last_status: latest?.status ?? null,
          active_ms: activeMs,
          transient_failures: transientFailures,
        });
        setStalled(true);
        setError(new Error("This run stalled and didn't finish."));
        return;
      }
      schedule();
    };

    const onVisibility = () => {
      if (!live()) return;
      if (isHidden()) {
        bankVisibleTime();
        return;
      }
      // Back in front: poll now instead of waiting out the pending second.
      visibleSince = Date.now();
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      void tick();
    };

    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisibility);
    }
    void tick();

    return () => {
      if (generationRef.current === generation) generationRef.current += 1;
      if (timer) clearTimeout(timer);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisibility);
      }
    };
  }, [connectionId, runId, enabled]);

  return { run, error, notFound, stalled, isLoading };
}

function isHidden(): boolean {
  return typeof document !== "undefined" && document.visibilityState === "hidden";
}
