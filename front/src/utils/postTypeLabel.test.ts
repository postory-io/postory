import { createIntl } from "react-intl"
import { describe, expect, it } from "vitest"

import en from "@/locales/en.json"

import { POST_TYPE_MESSAGE_IDS, listedPostType, postTypeName } from "./postTypeLabel"

// Another language reads the catalogue (here the English one; no wording is tested).
const intlFor = (locale: "en" | "de") => createIntl({ locale, messages: en })

describe("postTypeLabel", () => {
  it("the catalogue carries every id it emits", () => {
    expect(POST_TYPE_MESSAGE_IDS.length).toBe(3)
    for (const id of POST_TYPE_MESSAGE_IDS) {
      expect(en).toHaveProperty([id])
    }
  })

  it("English shows the backend's text as is", () => {
    expect(postTypeName(intlFor("en"), "one_liner", "One-Liner (backend)")).toBe("One-Liner (backend)")
  })

  it("Another language reads the catalogue by slug; an unknown slug keeps the backend name", () => {
    expect(postTypeName(intlFor("de"), "thread", "Thread")).toBe(en["post_types.thread.name"])
    expect(postTypeName(intlFor("de"), "brand_new_type", "Brand New")).toBe("Brand New")
    expect(postTypeName(intlFor("de"), "constructor", "Ctor")).toBe("Ctor")
  })

  it("keeps a format only while the backend lists it, as its slug and name alone", () => {
    const listed = [{ slug: "thread", name: "Thread", description: "the server's text" }]
    expect(listedPostType({ slug: "thread", name: "Old name", description: "old text" }, listed)).toEqual({ slug: "thread", name: "Thread" })
    expect(listedPostType({ slug: "hot_take", name: "Hot Take" }, listed)).toBeNull()
    expect(listedPostType(null, listed)).toBeNull()
  })
})
