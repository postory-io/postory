/**
 * The Translate quick action's sentence in the message box, in the UI language.
 * Shown only: the server reads the send's "translate" intent, never these words.
 */
import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import enMessages from "@/locales/en.json"

import { quickTranslateSentence } from "./quickTranslateSentence"

const UK = { slug: "uk", name: "Ukrainian" }
const EN = { slug: "en", name: "English" }

describe("quickTranslateSentence", () => {
  it("en keeps the English sentence", () => {
    const intl = createIntl({ locale: "en", messages: enMessages })
    expect(quickTranslateSentence(intl, [UK])).toBe("Add Ukrainian translation.")
    expect(quickTranslateSentence(intl, [UK, EN])).toBe("Add Ukrainian, English translations.")
    expect(quickTranslateSentence(intl, [])).toBe("")
  })
})
