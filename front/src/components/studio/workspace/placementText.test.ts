import { describe, expect, it } from "vitest"
import { makeConnector } from "@/test/factories/connectors"
import { placementNetworks } from "./placementText"

// A reschedule returned the deliveries in another order and the status line read
// "Threads, Bluesky, X" where it had read "X, Bluesky, Threads".
describe("placementNetworks", () => {
  const x = makeConnector({ platform: "x" })
  const sky = makeConnector({ platform: "bluesky" })
  const threads = makeConnector({ platform: "threads" })
  const accounts = [x, sky, threads]

  it("names the networks in the accounts' order, whatever order the deliveries came in", () => {
    expect(placementNetworks([threads.id, sky.id, x.id], accounts)).toBe("X, Bluesky, Threads")
    expect(placementNetworks([x.id, threads.id, sky.id], accounts)).toBe("X, Bluesky, Threads")
  })

  it("tells two accounts on one network apart by handle and skips unknown ids", () => {
    const x2 = makeConnector({ platform: "x", platform_username: "ana_news" })
    expect(placementNetworks([x2.id, "gone", x.id], [x, x2])).toBe(`@${x.platform_username}, @ana_news`)
  })
})
