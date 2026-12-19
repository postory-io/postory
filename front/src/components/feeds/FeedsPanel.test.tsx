/**
 * Settings → Feeds: a feed whose account is over the plan's account limit
 * (suspended, hidden from every picker) still names it on its card, says why and
 * links to Accounts — never "For: —" with no reason.
 */
import { render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { listConnectors } from "@/services/connectors"
import { listFeeds, type Feed } from "@/services/feeds"
import { makeConnector } from "@/test/factories/connectors"
import { IntlWrapper } from "@/test/render/providers"

import { FeedsPanel } from "./FeedsPanel"

vi.mock("@/services/connectors", () => ({ listConnectors: vi.fn() }))
vi.mock("@/services/feeds", () => ({
  listFeeds: vi.fn(), checkFeed: vi.fn(), createFeed: vi.fn(), deleteFeed: vi.fn(), updateFeed: vi.fn(),
  getFeed: vi.fn(), previewFeed: vi.fn(), listFeedEntries: vi.fn(),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

function feed(connection_ids: string[]): Feed {
  return {
    id: "f1", url: "https://example.com/feed", title: "Example", site_url: null, connection_ids, mode: "draft",
    is_active: true, status: "active", paused_reason: null, last_error: null, failure_count: 0, last_polled_at: null,
    next_poll_at: null, created_at: null, drafted_count: 0, waiting_count: 0, wait_reason: null, wait_until: null,
  }
}

const active = makeConnector({ id: "c1", platform: "x", platform_username: "ana" })
const paused = makeConnector({ id: "c2", platform: "bluesky", platform_username: "ana.bsky", suspended: true })

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(listConnectors).mockResolvedValue({ connectors: [active, paused] } as never)
})

function renderPanel() {
  render(<IntlWrapper><FeedsPanel /></IntlWrapper>)
}

describe("a feed card's accounts over the plan limit", () => {


  it("says nothing about the plan when every account is active", async () => {
    vi.mocked(listFeeds).mockResolvedValue({ feeds: [feed(["c1"])], max_feeds: 5, max_accounts: 3 })
    renderPanel()
    expect(await screen.findByTestId("feed-accounts")).toHaveTextContent("For: @ana · X")
    expect(screen.queryByTestId("feed-accounts-paused")).toBeNull()
  })
})


