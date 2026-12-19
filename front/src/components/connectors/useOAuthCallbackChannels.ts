"use client";

import { useCallback, useEffect } from "react";

import {
  isTrustedOAuthOrigin,
  listenForOAuthCallback,
  type OAuthCallbackBroadcast,
  type OAuthDoneBroadcast,
} from "@/lib/oauthConnectChannel";

/**
 * The two channels an OAuth answer comes back to the connect drawer on.
 *
 * `postMessage` from `window.opener` is the pre-COOP path, kept for the
 * browsers where the opener survives. The BroadcastChannel is the one the
 * callback actually comes back on, and the reason the `popup.closed` poller
 * that used to live in the drawer is gone: COOP detaches our WindowProxy, so
 * `closed` flips to true a second after the redirect on a popup that is alive
 * and about to succeed — 96 false stall panels in 60 days, 17 of 49 of whose
 * owners connected anyway seconds later.
 *
 * `canClaim` decides whether a broadcast callback is this drawer's attempt;
 * pass a stable callback (it reads refs), or every render re-subscribes.
 */
export function useOAuthCallbackChannels(
  messageType: string,
  onCallback: (data: Record<string, unknown>) => Promise<void>,
  canClaim: (data: OAuthCallbackBroadcast) => boolean,
  onDone: (data: OAuthDoneBroadcast) => Promise<void>,
): void {
  const handleOAuthMessage = useCallback(
    (event: MessageEvent) => {
      if (!isTrustedOAuthOrigin(event.origin)) return;
      void onCallback(event.data ?? {});
    },
    [onCallback],
  );

  useEffect(() => {
    window.addEventListener("message", handleOAuthMessage);
    return () => window.removeEventListener("message", handleOAuthMessage);
  }, [handleOAuthMessage]);

  useEffect(
    () =>
      listenForOAuthCallback(
        messageType,
        (data) => void onCallback(data),
        canClaim,
        (data) => void onDone(data),
      ),
    [messageType, onCallback, canClaim, onDone],
  );
}
