import { createIntl } from "react-intl"
import { beforeEach, describe, expect, it, vi } from "vitest"

const toast = vi.hoisted(() => ({ error: vi.fn() }))
vi.mock("sonner", () => ({ toast }))

import { toastReconnectRequired } from "@/components/post/composerReconnectToast"
import en from "@/locales/en.json"
import { ApiError } from "@/services/api"

const intlFor = (locale: "en") => createIntl({ locale, messages: en, onError: () => {} })

const reconnectError = (platform: string) =>
  new ApiError(409, "Reconnect @janet before publishing", {
    method: "PUT",
    endpoint: "/api/v1/scheduled-posts/plans/p1",
    body: { detail: "Reconnect @janet before publishing", code: "reconnect_required", handle: "janet", platform },
  })

describe("toastReconnectRequired", () => {
  beforeEach(() => toast.error.mockClear())

  it("names the network and the handle, and offers Reconnect", () => {
    const handled = toastReconnectRequired(reconnectError("threads"), intlFor("en").formatMessage)

    expect(handled).toBe(true)
    const [message, options] = toast.error.mock.calls[0]
    expect(message).toBe("Your Threads channel @janet needs reconnecting before we can publish to it.")
    expect(options.action.label).toBe("Reconnect now")
  })

  it("leaves every other error to the caller", () => {
    const other = new ApiError(409, "conflict", { body: { detail: "conflict", code: "delivery_claimed" } })

    expect(toastReconnectRequired(other, intlFor("en").formatMessage)).toBe(false)
    expect(toastReconnectRequired(new Error("boom"), intlFor("en").formatMessage)).toBe(false)
    expect(toast.error).not.toHaveBeenCalled()
  })
})
