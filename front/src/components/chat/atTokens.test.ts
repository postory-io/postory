import { describe, expect, it } from "vitest"

import { atQueryAt, atTokens } from "./atTokens"
import cases from "./atTokenCases.json"

/** The text with every token of `slugs` as ⟦slug⟧ — the shape `atTokenCases.json` and the server's test share. */
function marked(text: string, slugs: ReadonlySet<string>): string {
  let out = ""
  let at = 0
  for (const token of atTokens(text)) {
    if (!slugs.has(token.slug)) continue
    out += `${text.slice(at, token.start)}⟦${token.slug}⟧`
    at = token.start + 1 + token.slug.length
  }
  return out + text.slice(at)
}

describe("the @slug token, as the server reads it (atTokenCases.json)", () => {
  const slugs = new Set(cases.slugs)
  it.each(cases.cases.map((one) => [one.text, one.marked]))("%s", (text, want) => {
    expect(marked(text, slugs)).toBe(want)
  })
})

describe("atQueryAt", () => {
  const at = (value: string, letter = false) => atQueryAt(value, value.length, { letter })
  it("opens on @ at the start, after a space, an opening bracket or a quote; `@` alone too unless a letter is asked", () => {
    expect(at("@")).toEqual({ start: 0, end: 1, query: "" })
    expect(at("@", true)).toBeNull()
    expect(at("@b")).toEqual({ start: 0, end: 2, query: "b" })
    expect(at("write (@brand-na")).toEqual({ start: 7, end: 16, query: "brand-na" })
    expect(at("про «@лог")).toEqual({ start: 5, end: 9, query: "лог" })
    for (const text of ["@5", "me@", "me@notion", "@@br", "@br ", "@br,", "@br/x", "$br"]) expect(at(text)).toBeNull()
  })
})
