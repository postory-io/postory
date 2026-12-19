"use client";

import { useCallback, useRef, useState } from "react";

import { createBrowserHandoff } from "@/services/auth";
import type { BrowserHandoffPlatform, BrowserHandoffSurface } from "@/types/auth";

export interface SecureHandoff {
  /** `${origin}/browser-handoff#token=…` — a one-time sign-in: keep it out of autocapture. */
  url: string;
  expiresIn: number;
}

/** A link this close to its expiry is minted again rather than handed out. */
const EXPIRY_MARGIN_MS = 30_000;

/**
 * The secure browser handoff, minted on first ask and shared by every way of
 * passing it on (copy, QR) until it is about to expire. Its destination is the
 * surface's connect drawer (`/welcome?connect=…`, `/settings/channels?connect=…`); the
 * OAuth callback stays bound to the session the link signs in.
 */
export function useSecureHandoff(
  surface: BrowserHandoffSurface,
  platform: BrowserHandoffPlatform,
  track: (event: string, extra?: Record<string, unknown>) => void,
) {
  const [handoff, setHandoff] = useState<SecureHandoff | null>(null);
  const pendingRef = useRef<{ promise: Promise<SecureHandoff>; expiresAt: number } | null>(null);

  const mint = useCallback(
    (via: "copy" | "qr"): Promise<SecureHandoff> => {
      const held = pendingRef.current;
      if (held && Date.now() < held.expiresAt - EXPIRY_MARGIN_MS) return held.promise;
      const entry = {
        expiresAt: Number.POSITIVE_INFINITY,
        promise: createBrowserHandoff(surface, platform).then((response) => {
          const value: SecureHandoff = {
            url: `${window.location.origin}/browser-handoff#token=${encodeURIComponent(response.token)}`,
            expiresIn: response.expiresIn,
          };
          entry.expiresAt = Date.now() + response.expiresIn * 1000;
          setHandoff(value);
          track("oauth_browser_handoff_created", { expires_in: response.expiresIn, via });
          return value;
        }),
      };
      // A failed mint is not held: the next ask tries again.
      entry.promise.catch(() => {
        if (pendingRef.current === entry) pendingRef.current = null;
      });
      pendingRef.current = entry;
      return entry.promise;
    },
    [platform, surface, track],
  );

  return { handoff, mint };
}
