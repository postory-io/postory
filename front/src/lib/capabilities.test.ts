/**
 * What the selected accounts' networks take, read from the
 * catalog (`test/factories/networks.catalog.json` is `back/contracts/networks.json`):
 * LinkedIn takes no first comment and no thread parts.
 */
import { setNetworksCatalog } from "@/lib/networkLimits"
import { capabilityGate, capabilityReason, networkMayOffer, networkOffers } from "@/lib/capabilities"
import { makeLinkedInConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"

const x = makeXConnector({ id: "x-1" })
const linkedin = makeLinkedInConnector({ id: "li-1" })

describe("capabilityGate", () => {
  it("is on for X and LinkedIn together, naming LinkedIn as the one that won't get it", () => {
    const gate = capabilityGate([x, linkedin], "first_comment")
    expect(gate.allowed).toBe(true)
    expect(gate.partial).toBe(true)
    expect(gate.affected.map((account) => account.id)).toEqual(["li-1"])
    expect(gate.reason).toBe("LinkedIn doesn't allow a first comment")
  })

  it("is off for LinkedIn alone, with the copy table's reason", () => {
    expect(capabilityGate([linkedin], "first_comment")).toMatchObject({ allowed: false, partial: false })
    expect(capabilityGate([linkedin], "thread").reason).toBe("LinkedIn doesn't allow thread parts")
  })

  it("counts an account that needs a reconnect as taking it, and an account's own state over its network's", () => {
    const threads = makeThreadsConnector({ capability_states: { first_comment: "needs_reconnect" } })
    expect(capabilityGate([threads], "first_comment")).toMatchObject({ allowed: true, partial: false })
    const blocked = makeXConnector({ capability_states: { delete: "unsupported" } })
    expect(capabilityGate([blocked], "delete").allowed).toBe(false)
  })

  it("requires a declared capability once the network is known, with account facts taking priority", () => {
    expect(capabilityGate([x], "article").allowed).toBe(false)
    expect(capabilityGate([{ ...x, capability_states: { article: "available" } }], "article").allowed).toBe(true)
    setNetworksCatalog(null)
    expect(capabilityGate([x], "article").allowed).toBe(true)
  })

  it("is on with nothing selected", () => {
    expect(capabilityGate([], "first_comment")).toMatchObject({ allowed: true, partial: false, reason: null })
  })
})

describe("network-wide reads", () => {
  it("says coming soon for what a network has not built yet, and nothing for what it has", () => {
    expect(capabilityReason("mention_search", "not_available_yet", "threads")).toMatch(/coming soon on Threads$/)
    expect(capabilityReason("first_comment", "available", "x")).toBeNull()
  })

  it("offers stats on X, Threads and Bluesky, delete on LinkedIn and Threads, and may offer what is still coming", () => {
    expect(["x", "threads", "bluesky"].every((p) => networkOffers(p, "analytics"))).toBe(true)
    expect(networkOffers("linkedin", "analytics")).toBe(false)
    expect(networkOffers("linkedin", "delete")).toBe(true)
    expect(networkOffers("threads", "delete")).toBe(true)
    expect(networkOffers("threads", "mention_search")).toBe(false)
    expect(networkMayOffer("threads", "mention_search")).toBe(true)
    expect(networkMayOffer("linkedin", "first_comment")).toBe(false)
  })
})
