import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"
import en from "@/locales/en.json"
import { ApiError } from "@/services/api"
import { chatSendErrorMessage, isChatTurnRefusal, isMessageRefusal } from "./chatSendError"

const coded = (detail: string, code: string) => new ApiError(409, detail, { body: { detail, code } })

const enIntl = createIntl({ locale: "en", messages: en as Record<string, string> })

describe("chatSendErrorMessage", () => {
  it("words each chat-turn 409 by its code, never one sentence for all", () => {
    expect(chatSendErrorMessage(coded("x", "chat_generating"), enIntl.formatMessage))
      .toBe("This chat is still finishing its last reply. Try again in a moment.")
    expect(chatSendErrorMessage(coded("x", "chat_limit_reached"), enIntl.formatMessage))
      .toBe("You have 3 chats working at once. Send this when one finishes.")
    expect(chatSendErrorMessage(coded("x", "save_in_progress"), enIntl.formatMessage))
      .toBe("Saving your last change. Try again in a moment.")
  })

  it("says a switched-off subscription model is why a send was refused, never the generic error", () => {
    const off = new ApiError(422, "Enable your Grok subscription in Settings > General before using it.",
      { body: { detail: "x", code: "local_subscription_disabled" } })
    expect(chatSendErrorMessage(off, enIntl.formatMessage))
      .toBe("This chat's model runs on a subscription that's switched off. Turn it on in Settings > General, or pick another model.")
  })

  it("says which file is gone: a photo or a document", () => {
    const gone = (code: string) => new ApiError(422, "x", { body: { detail: "x", code } })
    expect(chatSendErrorMessage(gone("chat_photo_unavailable"), enIntl.formatMessage))
      .toBe("A photo in this message is no longer available. Remove it and try again.")
    expect(chatSendErrorMessage(gone("chat_document_unavailable"), enIntl.formatMessage))
      .toBe("A document in this message is no longer available. Remove it and try again.")
    expect(isMessageRefusal(gone("chat_document_unavailable"))).toBe(true)
  })

  it.each([
    ["element_message_too_long", "With its elements this message is over 50,000 characters. Use fewer items or shorten it."],
    ["skill_limit_reached", "Up to 5 skills per message, counting those your elements add. Remove some to send it."],
    ["element_too_many_photos", "Up to 10 photos per message, counting element images (this one has 12). Remove photos or name fewer items."],
  ])("%s refuses the message itself, by its code", (code, words) => {
    const err = new ApiError(422, "No.", { body: { detail: "No.", code, limit: 10, count: 12 } })
    expect(chatSendErrorMessage(err, enIntl.formatMessage)).toBe(words)
    expect(isMessageRefusal(err)).toBe(true)
  })

  it("never reads the detail's words: an uncoded 409 is the generic error", () => {
    const uncoded = new ApiError(409, "This chat is already generating. Please wait for it to finish.")
    expect(chatSendErrorMessage(uncoded, enIntl.formatMessage)).toBe("Something went wrong, please try again.")
    expect(chatSendErrorMessage(new Error("boom"), enIntl.formatMessage)).toBe("Something went wrong, please try again.")
    expect(isChatTurnRefusal(uncoded)).toBe(false)
    expect(isChatTurnRefusal(coded("x", "chat_generating"))).toBe(true)
    expect(isChatTurnRefusal(coded("x", "case_closed"))).toBe(false)
  })
})
