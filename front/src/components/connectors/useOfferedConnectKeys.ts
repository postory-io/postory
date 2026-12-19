"use client";

import { useMemo } from "react";

import { useNetworks } from "@/contexts/NetworksContext";
import { CONNECT_KEYS, offeredConnectKeys, type ConnectKey } from "@/lib/connectablePlatforms";

/**
 * The connect tiles this user may see, from their own catalog
 * (`GET /api/networks`, which lists a preview network only for an admin or an
 * app reviewer): every place that offers a connect reads it, so a network in
 * preview reaches no one else.
 */
export function useOfferedConnectKeys(keys: readonly ConnectKey[] = CONNECT_KEYS): ConnectKey[] {
  const catalog = useNetworks();
  return useMemo(
    () => offeredConnectKeys(keys, catalog?.networks.map((network) => network.platform)),
    [keys, catalog],
  );
}
