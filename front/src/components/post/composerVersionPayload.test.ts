/**
 * What a save sends for each account's own version (/R3-07),
 * one rule for the post writer and the Studio writer.
 *
 * A version stored as parts that the user turned back into text ("Use shared
 * text again", then "Edit only for…") is written as a one-part parts version:
 * the server merges texts first and parts after, and a parts null with a new
 * text dropped the new text — the account got the shared copy. A version is
 * cleared against what the server holds now (the last successful write), not
 * against the post as it opened.
 */
import { describe, expect, it } from "vitest"

import { versionPayload } from "./composerVersionPayload"

const live = [{ id: "x" }, { id: "b" }]

describe("versionPayload", () => {
  it("Text written over a stored parts version is one part, never text beside a parts clear", () => {
    const payload = versionPayload({
      contentOverrides: { x: "new X text" },
      partsOverrides: {},
      stored: { x: { partsOverride: [{ content: "old X text" }] } },
      connectors: live,
    })
    expect(payload.connectionPartsOverrides).toEqual({ x: [{ content: "new X text" }] })
    expect(payload.connectionContentOverrides).not.toHaveProperty("x")
  })

  it("clears only what the server holds and the composer dropped", () => {
    const payload = versionPayload({
      contentOverrides: {},
      partsOverrides: { b: [{ content: "B one", mediaIds: [] }, { content: "B two", mediaIds: [] }] },
      stored: { x: { contentOverride: "X text" }, b: { contentOverride: "B text" }, gone: { contentOverride: "dead" } },
      connectors: live,
    })
    expect(payload.connectionContentOverrides).toEqual({ x: null, b: null })
    expect(payload.connectionPartsOverrides).toEqual({ b: [{ content: "B one" }, { content: "B two" }] })
  })

  it("An own blank caption is sent as text beside a parts clear, and a stored blank is cleared", () => {
    const overStoredParts = versionPayload({
      contentOverrides: { x: "" },
      partsOverrides: {},
      stored: { x: { partsOverride: [{ content: "old" }] } },
      connectors: live,
    })
    expect(overStoredParts.connectionContentOverrides).toEqual({ x: "" })
    expect(overStoredParts.connectionPartsOverrides).toEqual({ x: null })
    const dropped = versionPayload({
      contentOverrides: {},
      partsOverrides: {},
      stored: { x: { contentOverride: "" } },
      connectors: live,
    })
    expect(dropped.connectionContentOverrides).toEqual({ x: null })
  })
})
