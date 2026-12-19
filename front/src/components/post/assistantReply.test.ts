import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"
import { ApiError } from "@/services/apiError"

import { assistantErrorReply, assistantReplyLanguage, assistantShortfall } from "./assistantReply"

describe("assistantErrorReply", () => {
  const request = { endpoint: "/api/assistant/edit", method: "POST" }
  const { formatMessage } = createIntl({ locale: "en", messages: en })

  it("tells an unverified user to verify their email, never to try again — by the code", () => {
    const unverified = new ApiError(401, "Email not verified", {
      ...request,
      body: { detail: "Email not verified", code: "email_not_verified" },
    })
    expect(assistantErrorReply(formatMessage, unverified)).toBe(en["composer.assistant.email_not_verified"])
  })


  it("keeps out of credits and the plain failure", () => {
    const limit = new ApiError(429, { detail: "No credits", code: "credit_limit" }, request)
    expect(assistantErrorReply(formatMessage, limit)).toBe(en["composer.assistant.out_of_credits"])
    // A 401 whose text says "not verified" but carries no code is a plain failure.
    const textOnly = new ApiError(401, "Email not verified", request)
    expect(assistantErrorReply(formatMessage, textOnly)).toBe(en["composer.assistant.failed"])
    expect(assistantErrorReply(formatMessage, new Error("network"))).toBe(en["composer.assistant.failed"])
  })

  it("says a local subscription's own line by its code, and only by its code", () => {
    const line = "The local AI service isn't running. Start it with `docker compose -f local_ai/compose.yml up -d`, then send again."
    const refused = new ApiError(503, line, {
      ...request,
      body: { detail: line, code: "local_subscription_refused", provider: "claude", state: "unavailable" },
    })
    expect(assistantErrorReply(formatMessage, refused)).toBe(line)
    // The same words with no code, or another code, stay the plain failure.
    expect(assistantErrorReply(formatMessage, new ApiError(503, line, request))).toBe(en["composer.assistant.failed"])
    const other = new ApiError(503, line, { ...request, body: { detail: line, code: "save_unavailable" } })
    expect(assistantErrorReply(formatMessage, other)).toBe(en["composer.assistant.failed"])
  })
})

describe("assistantReplyLanguage", () => {
  it("names the UI language in English, and sends nothing for English", () => {
    expect(assistantReplyLanguage("de")).toBe("German")
    expect(assistantReplyLanguage("en")).toBeUndefined()
    expect(assistantReplyLanguage("en-US")).toBeUndefined()
  })
})
