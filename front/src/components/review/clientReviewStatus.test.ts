import { describe, expect, it } from "vitest"
import { createIntl } from "react-intl"
import en from "@/locales/en.json"
import { reviewConfirmReason, reviewStatusLabel } from "./clientReviewStatus"

const intl = createIntl({ locale: "en", messages: en as Record<string, string> })

describe("reviewConfirmReason", () => {
  it.each([
    [null, null],
    [{ status: "approved", changed_since: false }, null],
    [{ status: "revoked", changed_since: false }, null],
    [{ status: "approved", changed_since: true }, "The client approved an earlier version"],
    [{ status: "waiting", changed_since: false }, "The client hasn't approved this yet"],
    [{ status: "expired", changed_since: false }, "The client hasn't approved this yet"],
    [{ status: "changes_requested", changed_since: false }, "The client asked for changes"],
  ] as const)("%o → %s", (review, reason) => {
    expect(reviewConfirmReason(intl, review ? { ...review, decided_at: null } : null)).toBe(reason)
  })
})

describe("reviewStatusLabel", () => {
  it("names a draft changed since the request", () => {
    expect(reviewStatusLabel(intl, "approved", true)).toBe("Approved — draft changed since")
    expect(reviewStatusLabel(intl, "waiting", true)).toBe("Sent — draft changed since")
    expect(reviewStatusLabel(intl, "waiting", false)).toBe("Waiting for approval")
  })
})
