import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"

import { formatBytes, formatShortage } from "./useMediaLibrary"

const MB = 1024 * 1024

describe("formatBytes", () => {
  const enIntl = createIntl({ locale: "en", messages: en })
  const deIntl = createIntl({ locale: "de", messages: en })

  it("keeps the English sizes as they were", () => {
    expect(formatBytes(enIntl, 512)).toBe("512 B")
    expect(formatBytes(enIntl, 4 * 1024)).toBe("4 KB")
    expect(formatBytes(enIntl, 1023 * 1024)).toBe("1023 KB")
    expect(formatBytes(enIntl, 200 * MB)).toBe("200 MB")
    expect(formatBytes(enIntl, 1.25 * 1024 * MB)).toBe("1.3 GB")
    expect(formatBytes(enIntl, 20 * 1024 * MB)).toBe("20 GB")
  })

  it("writes the number in the interface language's format", () => {
    expect(formatBytes(deIntl, 1.25 * 1024 * MB)).toBe(`${new Intl.NumberFormat("de").format(1.3)} GB`)
  })
})

describe("formatShortage", () => {
  const enIntl = createIntl({ locale: "en", messages: en })

  it("rounds the file up and the room down, so size minus room is what is missing", () => {
    expect(formatShortage(enIntl, 150 * MB, 59.6 * MB)).toEqual({ size: "150 MB", available: "59 MB", missing: "91 MB" })
    expect(formatShortage(enIntl, 150.4 * MB, 59.6 * MB)).toEqual({ size: "151 MB", available: "59 MB", missing: "92 MB" })
    expect(formatShortage(enIntl, 1.25 * 1024 * MB, 0.33 * 1024 * MB)).toEqual({ size: "1.3 GB", available: "0.3 GB", missing: "1 GB" })
  })
})
