import { beforeEach, describe, expect, it } from "vitest"

import { clearHomePrefill, peekHomePrefill, peekHomePrefillEntry, stashHomePrefill } from "./homePrefill"

beforeEach(() => localStorage.clear())

describe("Home prefill", () => {
  it("stays for every tab until a send clears it", () => {
    stashHomePrefill("my post")
    expect(peekHomePrefill()).toBe("my post")
    expect(peekHomePrefill()).toBe("my post")
    clearHomePrefill()
    expect(peekHomePrefill()).toBeNull()
  })

  it("is dropped after a day, and an empty stash clears an old one", () => {
    stashHomePrefill("old")
    expect(peekHomePrefill(Date.now() + 25 * 60 * 60 * 1000)).toBeNull()
    expect(localStorage.getItem("postory.homePrefill")).toBeNull()

    stashHomePrefill("old")
    stashHomePrefill("   ")
    expect(peekHomePrefill()).toBeNull()
  })

  it("keeps 25,000 characters", () => {
    stashHomePrefill("x".repeat(30_000))
    expect(peekHomePrefill()).toHaveLength(25_000)
  })

  it("survives junk in storage", () => {
    localStorage.setItem("postory.homePrefill", "{not json")
    expect(peekHomePrefill()).toBeNull()
  })

  it("still reads a stash made for the Formatter before it went, and a send clears it", () => {
    localStorage.setItem("postory.formatterPrefill", JSON.stringify({ text: "from before", at: Date.now() }))
    expect(peekHomePrefill()).toBe("from before")
    clearHomePrefill()
    expect(localStorage.getItem("postory.formatterPrefill")).toBeNull()
  })

  it("carries a site example's mode; a stash without one is a free tool's", () => {
    stashHomePrefill("A 10 s vertical video of a coffee pour", "video")
    expect(peekHomePrefillEntry()).toEqual({ text: "A 10 s vertical video of a coffee pour", mode: "video" })
    stashHomePrefill("my post")
    expect(peekHomePrefillEntry()?.mode).toBe("format")
    localStorage.setItem("postory.homePrefill", JSON.stringify({ text: "old", at: Date.now() }))
    expect(peekHomePrefillEntry()).toEqual({ text: "old", mode: "format" })
    localStorage.setItem("postory.homePrefill", JSON.stringify({ text: "odd", mode: "nope", at: Date.now() }))
    expect(peekHomePrefillEntry()?.mode).toBe("format")
  })
})
