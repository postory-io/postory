/** The host side of a connector's own card (MCP Apps): what it answers the frame, and that it answers nobody else. */
import { afterEach, describe, expect, it, vi } from "vitest"

import { act, render, screen, waitFor } from "@/test/render"

import { ConnectorWidget } from "./ConnectorWidget"

const data = { "socialscraper/media": { rows: [] } }

async function shown() {
  render(<ConnectorWidget name="Social Scraper" load={async () => ({ html: "<html><head></head></html>", data })} />)
  const frame = (await screen.findByTitle("Social Scraper")) as HTMLIFrameElement
  const sent = vi.spyOn(frame.contentWindow!, "postMessage").mockImplementation(() => {})
  const say = (message: object, source: Window | null = frame.contentWindow) =>
    act(async () => { window.dispatchEvent(new MessageEvent("message", { source, data: { jsonrpc: "2.0", ...message } })) })
  return { frame, sent, say }
}

describe("a connector's own card", () => {
  afterEach(() => vi.restoreAllMocks())

  it("gets the answer once it is ready, in a frame allowed scripts alone, and takes the height it asks", async () => {
    const { frame, sent, say } = await shown()
    expect(frame).toHaveAttribute("sandbox", "allow-scripts")
    await say({ id: 1, method: "ui/initialize" })
    expect(sent.mock.lastCall?.[0]).toMatchObject({ id: 1, result: { hostContext: { displayMode: "inline" } } })
    await say({ method: "ui/notifications/initialized" })
    expect(sent.mock.lastCall?.[0]).toMatchObject({ method: "ui/notifications/tool-result", params: { _meta: data } })
    await say({ method: "ui/notifications/size-changed", params: { height: 432 } })
    expect(frame).toHaveStyle({ height: "432px" })
  })

  it("opens a web link and nothing else, fills the window, and hears only its own frame", async () => {
    const { sent, say } = await shown()
    const open = vi.spyOn(window, "open").mockReturnValue(null)
    await say({ id: 1, method: "ui/open-link", params: { url: "javascript:alert(1)" } })
    expect(sent.mock.lastCall?.[0]).toHaveProperty("error")
    await say({ id: 2, method: "ui/open-link", params: { url: "https://x.com/a" } }, window)
    expect(open).not.toHaveBeenCalled()
    await say({ id: 3, method: "ui/open-link", params: { url: "https://x.com/a" } })
    expect(open).toHaveBeenCalledWith("https://x.com/a", "_blank", "noopener,noreferrer")
    await say({ id: 4, method: "ui/request-display-mode", params: { mode: "fullscreen" } })
    await waitFor(() => expect(screen.getByTestId("connector-widget")).toHaveClass("fixed"))
  })

  it("draws nothing once the answer is no longer kept", async () => {
    const load = vi.fn(async () => null)
    const { container } = render(<ConnectorWidget name="Social Scraper" load={load} />)
    await waitFor(() => expect(load).toHaveBeenCalled())
    expect(container.querySelector("iframe")).toBeNull()
  })
})
