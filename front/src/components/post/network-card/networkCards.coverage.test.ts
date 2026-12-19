/**
 * Every network ships with its post card ("…"):
 * a network in the catalog contract or a provider in
 * the backend's registry with no card here fails, so the composer, the chat, the
 * calendar and the gallery never fall back to a drawing of another network.
 */
import { describe, expect, it } from "vitest"
import { describeCrossStack, readBackendSource, readContract } from "@/test/support/backend"
import { CONNECT_KEYS } from "@/lib/connectablePlatforms"
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig"
import { NETWORK_CARDS } from "./NetworkPostCard"
import { CARD_PLATFORMS } from "./types"

describe("network cards", () => {
  it("every connect tile has its connection adapter", () => {
    expect(Object.keys(PLATFORM_CONNECT_CONFIG).sort()).toEqual([...CONNECT_KEYS].sort())
  })

  it("every card platform has its card", () => {
    expect(Object.keys(NETWORK_CARDS).sort()).toEqual([...CARD_PLATFORMS].sort())
  })
})

describeCrossStack("every backend network has its card", () => {
  it("the catalog contract's networks", () => {
    const catalog = readContract<{ networks: { platform: string }[] }>("networks.json")
    const missing = catalog.networks.map((n) => n.platform).filter((platform) => !(platform in NETWORK_CARDS))
    expect(missing).toEqual([])
  })

  it("the registry's providers", () => {
    const registry = readBackendSource("app/services/networks/registry.py")
    const block = registry.match(/PROVIDERS[^=]*=\s*\{[\s\S]*?for p in \(([\s\S]*?)\)/)
    expect(block, "PROVIDERS in registry.py").not.toBeNull()
    const modules = [...block![1].matchAll(/(\w+)\.PROVIDER/g)].map((m) => m[1])
    expect(modules.length).toBeGreaterThan(0)
    const missing = modules.filter((name) => {
      const source = readBackendSource(`app/services/networks/${name}.py`)
      const platform = source.match(/^\s*platform\s*(?::\s*\w+\s*)?=\s*["'](\w+)["']/m)?.[1] ?? name
      return !(platform in NETWORK_CARDS)
    })
    expect(missing).toEqual([])
  })
})
