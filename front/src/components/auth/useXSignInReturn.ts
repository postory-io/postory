"use client";

import { useCallback, useEffect, useRef } from "react";

import { hasAddAccountSnapshot } from "@/lib/addAccountRedirect";
import { captureWhenReady } from "@/lib/analyticsReady";
import { getAuthToken } from "@/services/api";
import { takeSameTabLaunch, type SameTabLaunch } from "@/services/connectors";

/** Past this a marker is a forgotten attempt, not a Back from X (as /welcome's). */
export const X_SIGNIN_RETURN_WINDOW_MS = 30 * 60_000;

export const X_SIGNIN_ENTRY_POINTS = ["x_signup", "x_login"] as const;

export interface XSignInReturn {
  /** The page the attempt launched from: `x_signup` or `x_login`. */
  entryPoint: string;
  launch: string;
  elapsedMs: number;
}

/**
 * A session with no add-account under way: the sign-in finished, so a marker
 * still here is not a Back without an answer. The callback drops the marker, but
 * a Back to a page kept from before the launch was seen to read it anyway:
 * a new sign-up was sent off /welcome's plan step to the return
 * help.
 */
export const isSignedInAlready = () => Boolean(getAuthToken()) && !hasAddAccountSnapshot();

export const isXSignInLaunch = (marker: SameTabLaunch) =>
  marker.platform === "x" &&
  (X_SIGNIN_ENTRY_POINTS as readonly string[]).includes(marker.entryPoint ?? "");

/**
 * The user came back to /register or /login from "Continue with X" without an
 * answer — Back from x.com. `useRedirectStall` sees only a Back past its 20 s
 * floor through the bfcache, and the restore reset (`endAttempt`) ends the rest
 * silently; a fresh load of the page sees nothing at all (as
 * /welcome's `useWelcomeConnectReturn`).
 *
 * The launch writes the marker (`markSameTabLaunch` with the entry point);
 * /auth/x/callback drops it on arrival, so a sign-in that finished — or that X
 * denied, which the callback sends to /login itself — never reads as a return.
 * Read at mount (a fresh load), on `pageshow` (a bfcache restore) and by the
 * caller's `check` (the stall clock's own Back); once per attempt, the marker
 * is taken on the first read. Only an X sign-in's marker: /welcome's stays for
 * /welcome.
 */
export function useXSignInReturn(onReturned: (info: XSignInReturn) => void): () => boolean {
  const onReturnedRef = useRef(onReturned);
  useEffect(() => {
    onReturnedRef.current = onReturned;
  }, [onReturned]);

  const check = useCallback((): boolean => {
    const marker = takeSameTabLaunch(isXSignInLaunch);
    if (!marker?.entryPoint || isSignedInAlready()) return false;
    const elapsedMs = Date.now() - marker.startedAt;
    if (elapsedMs < 0 || elapsedMs > X_SIGNIN_RETURN_WINDOW_MS) return false;
    // A fresh load runs this at mount, before the deferred product analytics init.
    captureWhenReady("oauth_connect_stalled", {
      platform: "x",
      entry_point: marker.entryPoint,
      reason: "returned_without_result",
      elapsed_ms: elapsedMs,
      launch: marker.launch,
    });
    onReturnedRef.current({ entryPoint: marker.entryPoint, launch: marker.launch, elapsedMs });
    return true;
  }, []);

  useEffect(() => {
    check();
    window.addEventListener("pageshow", check);
    return () => window.removeEventListener("pageshow", check);
  }, [check]);

  return check;
}
