"use client"

import { useEffect, useSyncExternalStore } from "react"
import { fetchNetworks } from "@/services/networks"
import {
  networksSnapshot,
  setNetworksCatalog,
  subscribeNetworks,
  type NetworksCatalog,
} from "@/lib/networkLimits"

let inflight: Promise<void> | null = null

/**
 * Fetch `GET /api/networks` once per page; concurrent callers share the one
 * request. A failure is reported and the next caller tries again.
 */
export function ensureNetworksLoaded(): Promise<void> {
  if (networksSnapshot()) return Promise.resolve()
  if (!inflight) {
    inflight = fetchNetworks()
      .then((catalog) => { setNetworksCatalog(catalog) })
      .finally(() => { inflight = null })
  }
  return inflight
}

/**
 * The network registry (limits, capabilities, settings schemas), fetched once
 * and cached for the page. A component that renders a limit calls this so it
 * re-renders when the catalog arrives; null until then.
 */
export function useNetworks(): NetworksCatalog | null {
  const catalog = useSyncExternalStore(subscribeNetworks, networksSnapshot, () => null)
  useEffect(() => {
    if (catalog) return
    ensureNetworksLoaded().catch((error: unknown) => {
      // The composer still counts; it only has no ceiling to show until a reload.
      console.error("Network rules failed to load", error)
    })
  }, [catalog])
  return catalog
}
