/**
 * X's reconnect (a legacy OAuth 1.0a account: the queue's `requires_reauth`
 * refusal or a server 409): "Reconnect X" opens the one reconnect every
 * surface opens, and says "retry your action" once it lands. Where it opens
 * (here, or Channels in another tab under an open composer) is
 * `reconnectChannel`'s, tested in reconnect.test.ts.
 */
import { describe, expect, it, vi } from "vitest"

import { fireEvent, renderWithProviders as render, screen } from "@/test/render"

import { XReauthDialogs } from "./XReauthDialogs"

const reconnectChannel = vi.hoisted(() => vi.fn())
vi.mock("@/components/connectors/reconnect", () => ({ reconnectChannel }))

describe("Reconnect X", () => {
  it("closes the notice and opens X's reconnect", () => {
    const onOpenChange = vi.fn()
    render(<XReauthDialogs open onOpenChange={onOpenChange} />)
    fireEvent.click(screen.getByRole("button", { name: "Reconnect X" }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(reconnectChannel).toHaveBeenCalledWith({ platform: "x" }, "x_reauth", expect.any(Function))
  })
})
