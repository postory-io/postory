import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"
import en from "@/locales/en.json"
import { ApiError } from "@/services/api"
import { studioMutationError } from "./studioMutationError"

const coded = (status: number, detail: string, code: string) =>
  new ApiError(status, detail, { body: { detail, code } })

const enIntl = createIntl({ locale: "en", messages: en as Record<string, string> })

describe("studioMutationError", () => {
  it("reads the refusal's code", () => {
    expect(studioMutationError(coded(409, "x", "post_publishing"), "fallback", enIntl.formatMessage))
      .toBe("This post is still being published. Delete it once that finishes.")
    expect(studioMutationError(coded(409, "x", "pending_delivery"), "fallback", enIntl.formatMessage))
      .not.toBe("fallback")
  })

  it("never reads the detail's words: an uncoded refusal is the fallback", () => {
    expect(studioMutationError(new ApiError(409, "Generation in progress. Try again when it finishes."), "fallback", enIntl.formatMessage))
      .toBe("fallback")
    expect(studioMutationError(new ApiError(500, "database failed"), "Couldn't delete post", enIntl.formatMessage))
      .toBe("Couldn't delete post")
  })

  it("reads a delivery out right now apart from a scheduled one", () => {
    const publishing = coded(409, "A delivery is publishing right now.", "delivery_publishing")
    expect(studioMutationError(publishing, "fallback", enIntl.formatMessage))
      .toBe("A delivery is publishing right now. Wait for it to finish, then try again.")
    expect(studioMutationError(publishing, "fallback", enIntl.formatMessage, "scheduled", "publishing"))
      .toBe("publishing")
    expect(studioMutationError(coded(409, "x", "pending_delivery"), "fallback", enIntl.formatMessage, "scheduled", "publishing"))
      .toBe("scheduled")
  })

  it("gives the caller's next step for a scheduled-delivery remove conflict", () => {
    expect(studioMutationError(
      coded(409, "This post has a pending delivery", "pending_delivery"),
      "Couldn't delete post",
      enIntl.formatMessage,
      "Cancel the delivery in the Calendar, then delete the post.",
    )).toBe("Cancel the delivery in the Calendar, then delete the post.")
  })
})
