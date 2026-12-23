/** The one reconnect dialog: the account's row read first, then its flow; once connected, every list re-reads and its failed deliveries are offered again. */
import { describe, expect, it, vi } from "vitest"

import { renderWithProviders as render, screen, waitFor } from "@/test/render"
import { makeConnector } from "@/test/factories"
import type { ConnectorResponse } from "@/types/connector"

import { ReconnectDialog } from "./ReconnectDialog"

const modal = vi.hoisted(() => ({ props: null as null | { platform: string; initialHandle?: string; entryPoint?: string; onConnected?: (c: ConnectorResponse) => void } }))
vi.mock("@/components/connectors/PlatformConnectModal", () => ({
  PlatformConnectModal: (props: NonNullable<typeof modal.props>) => { modal.props = props; return <div role="dialog">{props.platform}</div> },
}))
const listConnectors = vi.hoisted(() => vi.fn())
const notifyConnectorsChanged = vi.hoisted(() => vi.fn())
vi.mock("@/services/connectors", async (original) => ({
  ...await original<typeof import("@/services/connectors")>(),
  listConnectors,
  notifyConnectorsChanged,
}))
const offerFailedDeliveryRetry = vi.hoisted(() => vi.fn())
vi.mock("@/components/connectors/failedDeliveryRetry", () => ({ offerFailedDeliveryRetry }))

describe("ReconnectDialog", () => {
  it("opens the row's own way in with its server (Mastodon), and after the connect re-reads, offers the retry and calls the surface", async () => {
    const row = makeConnector({ id: "m1", platform: "mastodon", platform_username: "me@mastodon.social" })
    listConnectors.mockResolvedValue({ connectors: [row] })
    const onConnected = vi.fn()
    render(<ReconnectDialog request={{ tile: "mastodon", connectionId: "m1", entryPoint: "chat_card", onConnected }} onClose={() => {}} />)

    expect(await screen.findByRole("dialog")).toHaveTextContent("mastodon")
    expect(modal.props).toMatchObject({ platform: "mastodon", initialHandle: "mastodon.social", entryPoint: "chat_card", reconnecting: { id: "m1" } })

    modal.props!.onConnected!(row)
    expect(notifyConnectorsChanged).toHaveBeenCalled()
    expect(offerFailedDeliveryRetry).toHaveBeenCalledWith(row, expect.anything())
    expect(onConnected).toHaveBeenCalledWith(row)
  })

  it("still opens the network's flow when the row cannot be read", async () => {
    listConnectors.mockRejectedValue(new Error("offline"))
    render(<ReconnectDialog request={{ tile: "threads", connectionId: "gone", entryPoint: "composer" }} onClose={() => {}} />)
    await waitFor(() => expect(screen.getByRole("dialog")).toHaveTextContent("threads"))
  })
})
