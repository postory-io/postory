import { describe, expect, test } from "vitest"
import { invalidSetting, refusedCharacters } from "./networkSettingsSchema"

/** YouTube's title as `GET /api/networks` sends it: nullable, a "none of these" pattern, a cap. */
const SCHEMA = {
  properties: {
    title: { anyOf: [{ type: "string", maxLength: 100, pattern: "^[^<>]*$" }, { type: "null" }], "x-postory-no-default": true },
    link: { anyOf: [{ type: "string", pattern: "^https?://\\S+$" }, { type: "null" }] },
  },
}
const POST = { isThread: false, hasMedia: true }

describe("a text setting's pattern, read from the schema", () => {
  test("a refused character names the rule in words", () => {
    const found = invalidSetting("youtube", SCHEMA, { title: "a <b>" }, POST)
    expect(found?.field.name).toBe("title")
    expect(found?.field.maxLength).toBe(100)
    expect(found?.refused).toEqual(["<", ">"])
  })

  test("a value that fits, or an empty one, is no issue", () => {
    expect(invalidSetting("youtube", SCHEMA, { title: "A title", link: "https://a.b/c" }, POST)).toBeNull()
    expect(invalidSetting("youtube", SCHEMA, { title: "" }, POST)).toBeNull()
  })

  test("another pattern is named without words for its rule", () => {
    const found = invalidSetting("pinterest", SCHEMA, { link: "a.b/c" }, POST)
    expect(found?.field.name).toBe("link")
    expect(found?.refused).toBeNull()
  })

  test("only a none-of-these pattern reads as characters", () => {
    expect(refusedCharacters("^[^<>]*$")).toEqual(["<", ">"])
    expect(refusedCharacters("^\\d+$")).toBeNull()
    expect(refusedCharacters(null)).toBeNull()
  })
})
