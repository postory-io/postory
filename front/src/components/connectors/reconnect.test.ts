/**
 * The one reconnect every surface opens: the account's connect
 * flow over the page, through ReconnectHost; Channels in another tab, straight
 * into that account's reconnect, only where the flow cannot run here.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { holdComposerOpen } from "@/components/post/composerChannels"

import { accountTarget, reconnectChannel, setReconnectHandler } from "./reconnect"

const sameTab = vi.hoisted(() => ({ value: false }))
vi.mock("@/components/connectors/connectLaunch", () => ({ launchesInSameTab: () => sameTab.value }))

describe("reconnectChannel", () => {
  let openSpy: ReturnType<typeof vi.spyOn>
  const handler = vi.fn()
  beforeEach(() => {
    openSpy = vi.spyOn(window, "open").mockReturnValue(null)
    handler.mockReset()
    setReconnectHandler(handler)
    sameTab.value = false
  })
  afterEach(() => {
    openSpy.mockRestore()
    setReconnectHandler(null)
  })

  it("opens the account's own flow here, with its row and the surface", () => {
    const done = vi.fn()
    reconnectChannel(accountTarget({ id: "c1", platform: "threads", auth_variant: null }), "chat_card", done)
    expect(handler).toHaveBeenCalledWith({ tile: "threads", connectionId: "c1", entryPoint: "chat_card", onConnected: done })
    expect(openSpy).not.toHaveBeenCalled()
  })

  it("opens Instagram's own way in from the row's variant", () => {
    reconnectChannel({ platform: "instagram", authVariant: "instagram_login", connectionId: "ig" }, "composer")
    expect(handler).toHaveBeenCalledWith(expect.objectContaining({ tile: "instagram_standalone", connectionId: "ig" }))
  })

  it("with an open composer, a flow that leaves the page goes to that account in a Channels tab", () => {
    sameTab.value = true
    const release = holdComposerOpen()
    try {
      reconnectChannel({ platform: "x", connectionId: "c2" }, "composer")
      expect(handler).not.toHaveBeenCalled()
      expect(openSpy).toHaveBeenCalledWith("/settings/channels?connect=x&reconnect=1&account=c2", "_blank", "noopener")
    } finally {
      release()
    }
  })

  it("a same-tab flow with no composer open still runs here", () => {
    sameTab.value = true
    reconnectChannel({ platform: "x" }, "x_reauth")
    expect(handler).toHaveBeenCalledWith(expect.objectContaining({ tile: "x", connectionId: null }))
  })

  it("no account named, or a network with no connect flow: Channels in another tab", () => {
    reconnectChannel(null, "studio_toast")
    reconnectChannel({ platform: "myspace", connectionId: "old" }, "publish_failures")
    expect(handler).not.toHaveBeenCalled()
    expect(openSpy.mock.calls.map((call: unknown[]) => call[0])).toEqual(["/settings/channels", "/settings/channels"])
  })
})
