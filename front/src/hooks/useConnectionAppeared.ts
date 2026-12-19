"use client";

import { useEffect, useRef } from "react";

import { listConnectors } from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Poll cadence while the tab is visible. */
export const CONNECTION_POLL_MS = 3_000;

/** The OAuth state lives 10 minutes server-side; nothing can land after it. */
export const CONNECTION_POLL_WINDOW_MS = 10 * 60_000;

/**
 * Notice a connect that finished somewhere else.
 *
 * On Android the authorize page can end up in another tab or in the provider's
 * app, and the callback then runs in a document that is not this one — so this
 * page sits on its "redirecting" state (or its stall panel) over a connect that
 * worked. While `platform` is set, this re-reads the connectors list — on
 * `focus`, on `visibilitychange` to visible, and every 3 s while visible, for up
 * to 10 minutes — and calls `onAppeared` once with the first connection of that
 * platform that was NOT in the list when the attempt armed. A pre-existing one
 * never counts (a user adding a second X account already has the first).
 *
 * The baseline is the first list read after arming. The caller arms this in the
 * same tap that launches the provider, and no one completes an authorization in
 * the ~100 ms that read takes. A reconnect of an account already in the list
 * reuses its row (`claim_social_account` upserts), so it is not "new" here: the
 * callback path still finishes that one.
 *
 * Keyed on `attempt` as well as `platform`: every launch bumps it, so a retry
 * of the same platform re-arms a fresh baseline and a fresh 10-minute window
 * (keyed on the platform alone, a retry kept the first attempt's clock and
 * polling was dead for it once that ran out). When a window ends without a
 * connection, `onExpired` fires once — the attempt's authorize URL is dead by
 * then, and the caller must stop offering it.
 *
 * The callbacks are held in refs: they close over the attempt, and re-running
 * the effect whenever their identity changed would reset the baseline and the
 * window.
 */
export function useConnectionAppeared(
  platform: string | null,
  attempt: number,
  onAppeared: (connection: ConnectorResponse) => void,
  onExpired?: () => void,
): void {
  const onAppearedRef = useRef(onAppeared);
  const onExpiredRef = useRef(onExpired);
  useEffect(() => {
    onAppearedRef.current = onAppeared;
    onExpiredRef.current = onExpired;
  });

  useEffect(() => {
    if (!platform) return;

    const startedAt = Date.now();
    let baseline: Set<string> | null = null;
    let busy = false;
    let done = false;

    const stop = () => {
      done = true;
      clearInterval(timer);
      clearTimeout(deadline);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", check);
    };

    async function check() {
      if (done || busy) return;
      if (Date.now() - startedAt > CONNECTION_POLL_WINDOW_MS) {
        expire();
        return;
      }
      busy = true;
      try {
        const { connectors } = await listConnectors();
        if (done) return;
        const ofPlatform = connectors.filter((c) => c.platform === platform);
        if (baseline === null) {
          baseline = new Set(ofPlatform.map((c) => c.id));
          return;
        }
        const known = baseline;
        const fresh = ofPlatform.find((c) => !known.has(c.id));
        if (fresh) {
          stop();
          onAppearedRef.current(fresh);
        }
      } catch {
        // A failed read is only a missed tick: the next one retries, and the
        // callback page (or the stall panel) still owns telling the user.
      } finally {
        busy = false;
      }
    }

    function expire() {
      if (done) return;
      stop();
      onExpiredRef.current?.();
    }

    function onVisibility() {
      if (document.visibilityState === "visible") void check();
    }

    // Throttled or frozen while hidden anyway; the wake events cover the return.
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void check();
    }, CONNECTION_POLL_MS);
    // Ends the window even when no check runs (a hidden tab polls nothing), so
    // the caller drops the dead URL whether or not the user is looking.
    const deadline = setTimeout(expire, CONNECTION_POLL_WINDOW_MS);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", check);
    void check(); // the baseline

    return stop;
  }, [platform, attempt]);
}
