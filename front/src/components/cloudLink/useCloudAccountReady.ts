"use client";

import { useEffect, useRef } from "react";

import { syncCloudLink } from "@/services/cloudLink";
import { listConnectors } from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";

const READ_MS = 3_000;
const SYNC_MS = 10_000;
const WINDOW_MS = 15 * 60_000;

const works = (account: ConnectorResponse) => (account.token_status ?? "valid") === "valid";

/**
 * While `waiting`, notice an account connected or reconnected on Postory Cloud in another tab: this copy asks the
 * cloud again while its own tab is open, and `onReady` runs once for the first account of `platform` that is new
 * here or works again.
 */
export function useCloudAccountReady(platform: string, waiting: boolean, onReady: (account: ConnectorResponse) => void): void {
  const ready = useRef(onReady);
  useEffect(() => { ready.current = onReady; });

  useEffect(() => {
    if (!waiting) return;
    const started = Date.now();
    let before: Set<string> | null = null;
    let busy = false;
    let done = false;
    let asked = 0;

    const look = async () => {
      if (done || busy || document.visibilityState !== "visible" || Date.now() - started > WINDOW_MS) return;
      busy = true;
      try {
        if (before && Date.now() - asked > SYNC_MS) {
          asked = Date.now();
          await syncCloudLink();
        }
        const { connectors } = await listConnectors();
        if (done) return;
        const working = connectors.filter((c) => c.platform === platform && c.manage_url && works(c));
        const known = before;
        before ??= new Set(working.map((c) => c.id));
        const fresh = known && working.find((c) => !known.has(c.id));
        if (fresh) {
          done = true;
          ready.current(fresh);
        }
      } catch {
        // A failed read is a missed tick: the next one asks again.
      } finally {
        busy = false;
      }
    };

    const timer = setInterval(() => void look(), READ_MS);
    window.addEventListener("focus", look);
    document.addEventListener("visibilitychange", look);
    void look();
    return () => {
      done = true;
      clearInterval(timer);
      window.removeEventListener("focus", look);
      document.removeEventListener("visibilitychange", look);
    };
  }, [platform, waiting]);
}
