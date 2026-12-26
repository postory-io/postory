"use client";

import { useEffect, useRef } from "react";

import { clearFullPageNavigation } from "@/services/apiRetry";

export type RedirectStallReason = "timeout" | "returned_without_result";

export interface RedirectStallInfo {
  reason: RedirectStallReason;
  /** Wall-clock time since the handoff was armed. */
  elapsedMs: number;
  /** `pagehide` came first: the launch left and this wake is a Back. */
  left: boolean;
}

/**
 * The floor under any stall deadline.
 *
 * Whatever a caller asks for, an authorization is not "stalled" in the first
 * half-minute. The old 10s welcome watchdog and the connect modal's 25s one
 * both fired while the user was still reading the provider's consent screen,
 * and the panel they produced said the flow had failed when it had not — 32 of
 * 34 `oauth_connect_abandoned` events carried `from_phase="stalled"`.
 */
const MIN_STALL_MS = 30_000;

/**
 * The floor under the *returned-to-us* deadline.
 *
 * Coming back to this tab with nothing to show is a much stronger signal than
 * a clock running out, so it may fire earlier — but still never in the first
 * seconds, when a stray focus event (an OS notification, a tab switch to copy
 * a password) is not a giving-up.
 */
const MIN_RETURN_MS = 20_000;

/**
 * Notice an OAuth handoff that has produced nothing — including one that never
 * left this document at all.
 *
 * `window.location.assign(auth_url)` is supposed to tear the page down. On
 * mobile it can silently fail to. Android hands a verified provider URL
 * (`x.com/i/oauth2/authorize?…`) to the installed native app via App Links and
 * leaves the browser tab exactly where it was; a cross-network navigation that
 * hangs does the same for as long as it hangs. The document survives with the
 * "redirecting" flag still set and every connect button disabled, and no
 * `pageshow` ever fires — the page never unloaded, so there is nothing to
 * restore — which is precisely the gap `useResetOnPageRestore` cannot cover.
 * Seen on Android: the auth URL is issued, no callback of any kind follows,
 * and the page that asked stays alive.
 *
 * Two signals, because the tab may be frozen for the whole wait. A backgrounded
 * mobile tab is throttled to the point of running no timers at all, so the
 * deadline is re-checked against the wall clock every time the tab wakes rather
 * than trusted to fire on its own. A wake may carry its own, earlier deadline
 * (`returnAfterMs`): the user is back here with no result, which is a real
 * dead end rather than a guess about one.
 *
 * A wake after `pagehide` is a Back, not a stall: the launch did leave, the
 * document sat frozen in the bfcache (its timer with it), and the restore's
 * `visibilitychange` runs before any `pageshow` reset can disarm us. So
 * `pagehide` stops the timer, and a later wake past the return deadline reports
 * `returned_without_result`, never `"timeout"` (the true never-left). A popup
 * launch never hides its opener, so it keeps both signals.
 *
 * `armed` starts the clock, and dropping it back to false disarms and resets —
 * so a retry has to pass through false, which every caller does anyway when it
 * clears its "redirecting" state. `onStalled` is held in a ref rather than
 * depended on: it closes over the attempt in flight, and re-running the effect
 * each time its identity changed would silently restart the countdown.
 */
export function useRedirectStall(
  armed: boolean,
  afterMs: number,
  onStalled: (info: RedirectStallInfo) => void,
  returnAfterMs?: number,
): void {
  const onStalledRef = useRef(onStalled);
  useEffect(() => {
    onStalledRef.current = onStalled;
  });

  const deadline = Math.max(afterMs, MIN_STALL_MS);
  const returnDeadline = Math.max(returnAfterMs ?? deadline, MIN_RETURN_MS);

  useEffect(() => {
    if (!armed) return;

    const startedAt = Date.now();
    let settled = false;
    // The document was hidden by a navigation: the launch left.
    let left = false;
    const fire = (reason: RedirectStallReason) => {
      if (settled) return;
      settled = true;
      // The launch marked a navigation that never came: this page's failed
      // requests must fail again, not hang.
      if (!left) clearFullPageNavigation();
      onStalledRef.current({ reason, elapsedMs: Date.now() - startedAt, left });
    };
    const checkClock = () => {
      const elapsed = Date.now() - startedAt;
      if (left) {
        if (elapsed >= returnDeadline) fire("returned_without_result");
        return;
      }
      if (elapsed >= deadline) fire("timeout");
      else if (elapsed >= returnDeadline) fire("returned_without_result");
    };

    const timer = setTimeout(() => fire("timeout"), deadline);
    const onVisibility = () => {
      if (document.visibilityState === "visible") checkClock();
    };
    const onPageHide = () => {
      left = true;
      clearTimeout(timer);
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", checkClock);
    window.addEventListener("pagehide", onPageHide);

    return () => {
      settled = true;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", checkClock);
      window.removeEventListener("pagehide", onPageHide);
    };
  }, [armed, deadline, returnDeadline]);
}
