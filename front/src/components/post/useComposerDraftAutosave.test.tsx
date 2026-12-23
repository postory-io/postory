/**
 * Text typed after a first file made the draft reaches that draft with no Save, never past a Discard and never
 * over a copy saved elsewhere.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, renderHook } from "@testing-library/react"
import { ApiError } from "@/services/apiError"
import { DRAFT_AUTOSAVE_MS, useComposerDraftAutosave } from "./useComposerDraftAutosave"

const rest = () => act(async () => { await vi.advanceTimersByTimeAsync(DRAFT_AUTOSAVE_MS) })

describe("a new post's draft keeps what is typed after it was made", () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  const open = (write: () => Promise<unknown>) => renderHook(useComposerDraftAutosave, {
    initialProps: { draftId: null as string | null, content: "", paused: true, write },
  })

  it("saves once typing rests, and once per change", async () => {
    const write = vi.fn(async () => {})
    const view = open(write)
    view.rerender({ draftId: null, content: "a", paused: false, write })
    await rest()
    expect(write).not.toHaveBeenCalled()
    view.rerender({ draftId: "d", content: "ab", paused: false, write })
    view.rerender({ draftId: "d", content: "abc", paused: false, write })
    await rest()
    await rest()
    expect(write).toHaveBeenCalledTimes(1)
  })

  it("saves at once when the page is about to go", async () => {
    const write = vi.fn(async () => {})
    const view = open(write)
    view.rerender({ draftId: "d", content: "a", paused: false, write })
    await act(async () => { window.dispatchEvent(new Event("beforeunload")) })
    expect(write).toHaveBeenCalledTimes(1)
  })

  it("waits for the save on its way, then writes nothing after a Discard", async () => {
    let done = () => {}
    const write = vi.fn(() => new Promise<void>((resolve) => { done = resolve }))
    const view = open(write)
    view.rerender({ draftId: "d", content: "a", paused: false, write })
    await rest()
    view.rerender({ draftId: "d", content: "ab", paused: false, write })
    const stopped = vi.fn()
    const stop = view.result.current.stopAutosave().then(stopped)
    await rest()
    expect(stopped).not.toHaveBeenCalled()
    await act(async () => { done(); await stop })
    await rest()
    expect(write).toHaveBeenCalledTimes(1)
  })

  it("stops for good once the draft was changed or scheduled elsewhere", async () => {
    const write = vi.fn(async () => { throw new ApiError(409, "changed") })
    const view = open(write)
    view.rerender({ draftId: "d", content: "a", paused: false, write })
    await rest()
    view.rerender({ draftId: "d", content: "ab", paused: false, write })
    await rest()
    expect(write).toHaveBeenCalledTimes(1)
  })
})
