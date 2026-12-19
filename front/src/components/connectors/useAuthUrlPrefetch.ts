"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  PLATFORM_CONNECT_CONFIG,
  type ConnectKey,
} from "@/components/connectors/platformConnectConfig";

/**
 * The server's OAuth state lives 600 s (`OAUTH_STATE_TTL_SECONDS`); an auth URL
 * older than this is refetched rather than risk a consent screen whose callback
 * the server has already forgotten.
 */
export const AUTH_URL_FRESH_MS = 8 * 60_000;

interface Entry {
  url: string;
  fetchedAt: number;
}

/** The cache itself, outside React: one per mounted caller. */
function createAuthUrlCache() {
  const entries = new Map<ConnectKey, Entry>();
  const pending = new Map<ConnectKey, Promise<string>>();
  const timers = new Map<ConnectKey, ReturnType<typeof setTimeout>>();
  // The platforms kept warm: only these re-arm the refresh timer. Anything else
  // (Bluesky on pointer-down — a PAR round-trip to the PDS — or a stall's retry
  // URL) is fetched once and left to go stale, never refetched for as long as
  // the tab stays open.
  let warm: ReadonlySet<ConnectKey> = new Set();
  let alive = true;

  const forget = (platform: ConnectKey) => {
    entries.delete(platform);
    clearTimeout(timers.get(platform));
  };

  function fetchUrl(platform: ConnectKey): Promise<string> {
    const inFlight = pending.get(platform);
    if (inFlight) return inFlight;
    const request = PLATFORM_CONNECT_CONFIG[platform]
      .getAuthUrl()
      .then(({ auth_url }) => {
        if (alive) {
          forget(platform);
          entries.set(platform, { url: auth_url, fetchedAt: Date.now() });
          // Replace it before it goes stale, so an idle step still holds one.
          if (warm.has(platform)) {
            timers.set(
              platform,
              setTimeout(() => {
                entries.delete(platform);
                void fetchUrl(platform).catch(() => {});
              }, AUTH_URL_FRESH_MS),
            );
          }
        }
        return auth_url;
      })
      .finally(() => {
        pending.delete(platform);
      });
    pending.set(platform, request);
    return request;
  }

  return {
    /** Warm the cache; a failure here is silent — the tap fetches and reports. */
    prefetch(platform: ConnectKey) {
      const entry = entries.get(platform);
      if (entry && Date.now() - entry.fetchedAt < AUTH_URL_FRESH_MS) return;
      void fetchUrl(platform).catch(() => {});
    },
    /** A fresh URL, now, or null. Hands it out once. */
    take(platform: ConnectKey): string | null {
      const entry = entries.get(platform);
      forget(platform);
      return entry && Date.now() - entry.fetchedAt < AUTH_URL_FRESH_MS ? entry.url : null;
    },
    /**
     * The slow path, when `take` had nothing fresh: fetch (or join the fetch in
     * flight), and hand that URL out once too, so no later tap reuses it.
     */
    async acquire(platform: ConnectKey): Promise<string> {
      const url = await fetchUrl(platform);
      if (entries.get(platform)?.url === url) forget(platform);
      return url;
    },
    /**
     * Replace the kept-warm set. A platform that leaves it is forgotten, timer
     * included: a list that empties (the connect drawer closing) must not keep
     * minting authorize URLs every 8 minutes for as long as the tab is open.
     */
    keepWarm(platforms: readonly ConnectKey[]) {
      const next = new Set(platforms);
      for (const platform of warm) if (!next.has(platform)) forget(platform);
      warm = next;
    },
    clear() {
      for (const platform of [...entries.keys()]) forget(platform);
    },
    revive() {
      alive = true;
    },
    dispose() {
      alive = false;
      for (const timer of timers.values()) clearTimeout(timer);
      entries.clear();
    },
  };
}

/**
 * Keep a ready authorize URL per platform, so the tap that starts a connect can
 * navigate synchronously. That matters on Android: the Chrome intent that keeps
 * X's or Threads' app from claiming the page is only honoured from a user
 * gesture, and a navigation that first awaits a fetch has spent it. Used by
 * /welcome's Connect step and by the connect drawer (`usePlatformConnect`).
 *
 * Every URL is used once: `take` / `acquire` hand it out and forget it, because
 * the state inside may be consumed by the callback that launch leads to. The
 * next one is warmed only when the page is still standing (the caller's stall
 * path, a bfcache restore) — a launch that leaves would orphan it. A held URL
 * of a listed platform is refetched when it would go stale; one warmed ad hoc
 * through `prefetch` (pointer-down, the stall path) is not.
 */
export function useAuthUrlPrefetch(platforms: readonly ConnectKey[]) {
  const [cache] = useState(createAuthUrlCache);
  const platformsRef = useRef(platforms);
  useEffect(() => {
    platformsRef.current = platforms;
  });

  const key = platforms.join(",");
  useEffect(() => {
    cache.revive();
    cache.keepWarm(platformsRef.current);
    for (const platform of platformsRef.current) cache.prefetch(platform);
  }, [cache, key]);

  useEffect(() => () => cache.dispose(), [cache]);

  /** Forget every held URL (a bfcache restore) and warm the listed ones again. */
  const reset = useCallback(() => {
    cache.clear();
    for (const platform of platformsRef.current) cache.prefetch(platform);
  }, [cache]);

  return { prefetch: cache.prefetch, take: cache.take, acquire: cache.acquire, reset };
}
