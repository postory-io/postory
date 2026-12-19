/**
 * The network registry as `GET /api/networks` serves it, for tests: a copy of
 * `back/contracts/networks.json` (the frozen body). `networkSettingsMessages.test.ts`
 * holds the two equal on the host; when the backend's registry moves, re-copy it.
 * `setup.ts` / `setup.node.ts` prime the front's store with it, so a limit
 * lookup answers as it would once the page fetched the catalog.
 */
import catalog from "./networks.catalog.json"
import type { NetworksCatalog } from "@/lib/networkLimits"

export function networksCatalog(): NetworksCatalog {
  return structuredClone(catalog) as NetworksCatalog
}

/** A connector's `text_limits` as `/api/accounts` computes them for an X account's tier. */
export function xTextLimits(tier: "free" | "premium" | "unknown") {
  const { base, premium } = catalog.networks.find((n) => n.platform === "x")!.limits
  const wide = premium ?? base
  return tier === "free"
    ? { limit: base, publish_limit: base, tier }
    : tier === "premium"
      ? { limit: wide, publish_limit: wide, tier }
      : { limit: base, publish_limit: wide, tier }
}

/**
 * The test catalog with `platforms` taken out: what a user whose catalog lacks
 * them is served — a network still in preview, or one closed to them since
 * (a demoted app reviewer). Instagram and Facebook are public since Meta's App
 * Review, so the frozen contract lists them; a test
 * about the preview gate takes them out here.
 */
export function networksCatalogWithout(...platforms: string[]): NetworksCatalog {
  const out = networksCatalog()
  out.networks = out.networks.filter((network) => !platforms.includes(network.platform))
  return out
}
