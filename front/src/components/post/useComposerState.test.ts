/**
 * A channel's version has one form: once it becomes parts,
 * the text it was made from goes, so dropping the parts later never brings the
 * old text back as the version.
 */
import { act, renderHook } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import type { ComposerBase } from "@/components/post/composerContext"

import { useComposerState } from "./useComposerState"

describe("a channel's version", () => {
  it("made parts loses its text form", () => {
    const { result } = renderHook(() => useComposerState({ connectors: [] } as unknown as ComposerBase))
    act(() => result.current.setContentOverrides({ x: "X text", bsky: "Bluesky text" }))
    act(() => result.current.setPartsOverrides({ x: [{ content: "X text", mediaIds: [] }, { content: "two", mediaIds: [] }] }))
    expect(result.current.contentOverrides).toEqual({ bsky: "Bluesky text" })

    act(() => result.current.setPartsOverrides({}))
    expect(result.current.contentOverrides).toEqual({ bsky: "Bluesky text" })
  })
})
