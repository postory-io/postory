/**
 * A version keyed by a connection id that no longer exists is not cosmetic: the
 * API validates every supplied variant id and rejects the whole save with 400
 * "One or more variant accounts are unavailable", so the post can no longer be
 * saved, scheduled or published at all.
 */
import { describe, expect, test } from "vitest"

import {
  isSendableVariantId,
  scopeForVariantPayload,
  scopeToLiveConnectors,
} from "./composerVariantScope"

const live = [{ id: "conn-a" }, { id: "conn-b" }]

describe("scopeToLiveConnectors (hydration)", () => {
  test("drops versions for accounts that are no longer connected", () => {
    expect(
      scopeToLiveConnectors({ "conn-a": "A", "conn-gone": "dead" }, live),
    ).toEqual({ "conn-a": "A" })
  })

  test("keeps every live account, including falsy values", () => {
    expect(scopeToLiveConnectors({ "conn-a": "", "conn-b": "B" }, live)).toEqual({
      "conn-a": "",
      "conn-b": "B",
    })
  })

  test("passes through untouched while the connector list is still empty", () => {
    // Filtering composer STATE against a not-yet-loaded list would show the user
    // the Original as though their version were gone.
    expect(scopeToLiveConnectors({ "conn-a": "A" }, [])).toEqual({ "conn-a": "A" })
  })

  test("accepts a set of ids as well as connector objects", () => {
    expect(
      scopeToLiveConnectors({ "conn-a": "A", "conn-gone": "dead" }, new Set(["conn-a"])),
    ).toEqual({ "conn-a": "A" })
  })

  test("returns a copy, so composer state is never mutated in place", () => {
    const source = { "conn-a": "A" }
    expect(scopeToLiveConnectors(source, live)).not.toBe(source)
  })
})

describe("scopeForVariantPayload (send)", () => {
  test("drops versions for accounts that are no longer connected", () => {
    expect(
      scopeForVariantPayload({ "conn-a": "A", "conn-gone": "dead" }, live),
    ).toEqual({ "conn-a": "A" })
  })

  test("a user who disconnected EVERY account can still save the draft", () => {
    // The lenient rule was fine for hydration and fatal here: with no connectors
    // it sent the dead ids and the save 400d, so the post could not be saved at
    // all. An empty map is a server-side no-op — merge only touches given keys.
    expect(scopeForVariantPayload({ "conn-gone": "dead" }, [])).toEqual({})
  })

  test("returns a fresh object the caller may mutate", () => {
    const source = { "conn-a": "A" }
    expect(scopeForVariantPayload(source, live)).not.toBe(source)
  })
})

describe("isSendableVariantId", () => {
  test("names only ids the API will accept", () => {
    expect(isSendableVariantId("conn-a", live)).toBe(true)
    expect(isSendableVariantId("conn-gone", live)).toBe(false)
    // Strict: the `null` clear path must not name a dead id either.
    expect(isSendableVariantId("conn-gone", [])).toBe(false)
  })
})
