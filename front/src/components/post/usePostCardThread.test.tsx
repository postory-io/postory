import { act, renderHook, waitFor } from "@testing-library/react"
import type { FocusEvent } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { IntlWrapper } from "@/test/render/providers"

import { ApiError } from "@/services/api"
import type { PartInput } from "@/types/post"
import { usePostCardThread } from "./usePostCardThread"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

beforeEach(() => vi.clearAllMocks())

describe("thread save retry", () => {
  it("waits for an in-flight blur save before a second action reads the thread", async () => {
    const parts: PartInput[] = [
      { content: "First", mediaIds: [] },
      { content: "Changed second", mediaIds: [] },
    ]
    let rejectSave!: (reason: Error) => void
    const saveParts = vi.fn(() => new Promise<{ id: string }>((_resolve, reject) => {
      rejectSave = reject
    }))
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => result.current.handleComposerChange(parts))

    let first!: Promise<boolean>
    let second!: Promise<boolean>
    act(() => {
      first = result.current.saveThread()
      second = result.current.saveThread()
    })
    expect(saveParts).toHaveBeenCalledTimes(1)
    expect(second).not.toBe(first)
    await act(async () => { rejectSave(new ApiError(409, "Generation in progress.")) })
    expect(await first).toBe(false)
    expect(await second).toBe(false)
    expect(result.current.pendingPartsRef.current).toEqual(parts)
  })

  it("saves parts typed during an in-flight save before a dependent action proceeds", async () => {
    const firstParts: PartInput[] = [
      { content: "First", mediaIds: [] },
      { content: "Old second", mediaIds: [] },
    ]
    const latestParts: PartInput[] = [
      { content: "First", mediaIds: [] },
      { content: "New second", mediaIds: [] },
    ]
    let resolveFirst!: (value: { id: string }) => void
    let resolveSecond!: (value: { id: string }) => void
    const saveParts = vi.fn()
      .mockImplementationOnce(() => new Promise<{ id: string }>((resolve) => { resolveFirst = resolve }))
      .mockImplementationOnce(() => new Promise<{ id: string }>((resolve) => { resolveSecond = resolve }))
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => result.current.handleComposerChange(firstParts))
    let first!: Promise<boolean>
    act(() => { first = result.current.saveThread() })
    act(() => result.current.handleComposerChange(latestParts))
    let dependent!: Promise<boolean>
    act(() => { dependent = result.current.saveThread() })
    expect(saveParts).toHaveBeenCalledTimes(1)

    await act(async () => { resolveFirst({ id: "first" }); await first })
    await waitFor(() => expect(saveParts).toHaveBeenCalledTimes(2))
    expect(saveParts).toHaveBeenNthCalledWith(2, latestParts)
    await act(async () => { resolveSecond({ id: "second" }); await dependent })
    expect(await dependent).toBe(true)
    expect(result.current.pendingPartsRef.current).toBeNull()
  })

  it("blocks actions for an empty pending part and does not toast on blur", async () => {
    const parts: PartInput[] = [
      { content: "Revised first part", mediaIds: [] },
      { content: "", mediaIds: [] },
    ]
    const saveParts = vi.fn()
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
      result.current.setThreadValid(false)
    })

    const inside = document.createElement("div")
    const outside = document.createElement("button")
    act(() => result.current.onCardBlur?.({
      currentTarget: inside, relatedTarget: outside,
    } as unknown as FocusEvent<HTMLDivElement>))
    expect(saveParts).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()

    let saved = true
    await act(async () => { saved = await result.current.saveThread() })
    expect(saved).toBe(false)
    expect(saveParts).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenCalledWith("Fill in or remove the empty post in the thread.")
    expect(result.current.pendingPartsRef.current).toEqual(parts)
    expect(result.current.threadEditing).toBe(true)
  })

  it("keeps unsaved text and media after a 409, then saves the same parts on retry", async () => {
    const parts: PartInput[] = [
      { content: "Revised first part", mediaIds: ["image-1"] },
      { id: "part-2", content: "Revised second part", mediaIds: ["video-2"] },
    ]
    const saveParts = vi.fn()
      .mockRejectedValueOnce(new ApiError(409, "Generation in progress. Try again when it finishes.", { body: { code: "generation_in_progress" } }))
      .mockResolvedValueOnce({ id: "saved-thread" })
    const onSaved = vi.fn()
    const { result } = renderHook(() => usePostCardThread({
      isThread: true,
      editable: true,
      saveParts,
      onSaved,
    }), { wrapper: IntlWrapper })

    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
    })
    let firstSaved = true
    await act(async () => { firstSaved = await result.current.saveThread() })

    expect(firstSaved).toBe(false)
    expect(toast.error).toHaveBeenCalledWith("Generation in progress. Try again when it finishes.")
    expect(result.current.pendingPartsRef.current).toEqual(parts)
    expect(result.current.threadEditing).toBe(true)
    expect(onSaved).not.toHaveBeenCalled()

    let retrySaved = false
    await act(async () => { retrySaved = await result.current.saveThread() })

    expect(retrySaved).toBe(true)
    expect(saveParts).toHaveBeenNthCalledWith(1, parts)
    expect(saveParts).toHaveBeenNthCalledWith(2, parts)
    expect(onSaved).toHaveBeenCalledExactlyOnceWith({ id: "saved-thread" })
    expect(result.current.pendingPartsRef.current).toBeNull()
    expect(result.current.isEditingThread).toBe(false)
  })

  it("keeps pending parts and reports a failed unthread before the next action", async () => {
    const parts: PartInput[] = [
      { content: "Unsaved first", mediaIds: [] },
      { content: "", mediaIds: [] },
    ]
    const saveParts = vi.fn()
      .mockRejectedValueOnce(new ApiError(409, "Generation in progress. Try again when it finishes.", { body: { code: "generation_in_progress" } }))
      .mockResolvedValueOnce({ id: "saved-thread" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
    })

    await act(async () => { await result.current.handleUnthread(parts[0]) })
    expect(toast.error).toHaveBeenCalledWith("Generation in progress. Try again when it finishes.")
    expect(result.current.pendingPartsRef.current).toEqual(parts)
    expect(result.current.threadEditing).toBe(true)

    await act(async () => { await result.current.saveThread() })
    expect(saveParts).toHaveBeenNthCalledWith(2, [parts[0]])
  })
})

describe("thread save on leave (the Studio posts sheet closing unmounts the card)", () => {
  it("saves the other parts and drops an empty one, with no toast", async () => {
    const parts: PartInput[] = [
      { content: "First", mediaIds: [] },
      { id: "part-2", content: "Edited second", mediaIds: ["file-2"] },
      { content: "", mediaIds: [] },
    ]
    const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
      result.current.setThreadValid(false)
    })

    let saved = false
    await act(async () => { saved = await result.current.saveThreadOnLeave() })
    expect(saved).toBe(true)
    expect(saveParts).toHaveBeenCalledExactlyOnceWith(parts.slice(0, 2))
    expect(toast.error).not.toHaveBeenCalled()
  })

  it("is quiet when the post is gone (404), and still toasts any other failure", async () => {
    const parts: PartInput[] = [
      { content: "First", mediaIds: [] },
      { content: "Second", mediaIds: [] },
    ]
    const saveParts = vi.fn()
      .mockRejectedValueOnce(new ApiError(404, "Not found"))
      .mockRejectedValueOnce(new ApiError(500, "Server error"))
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => result.current.handleComposerChange(parts))
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(toast.error).not.toHaveBeenCalled()

    act(() => result.current.handleComposerChange(parts))
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(toast.error).toHaveBeenCalledWith("Couldn't save the thread. Try again.")
  })

  it("writes nothing when the open composer still holds its seed, and saves once it is edited", async () => {
    const seed: PartInput[] = [
      { content: "First", mediaIds: [] },
      { id: "part-2", content: "Second", mediaIds: [] },
    ]
    const edited: PartInput[] = [seed[0], { id: "part-2", content: "Second", mediaIds: ["file-2"] }]
    const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(seed, "text:post-1")
    })
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(saveParts).not.toHaveBeenCalled()

    act(() => result.current.handleComposerChange(edited, "text:post-1"))
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(saveParts).toHaveBeenCalledExactlyOnceWith(edited)
  })

  it("takes a remounted composer's first report as its new seed", async () => {
    const textSeed: PartInput[] = [{ content: "First", mediaIds: [] }, { content: "Second", mediaIds: [] }]
    const hydratedSeed: PartInput[] = [
      { content: "First", mediaIds: ["file-1"] },
      { id: "part-2", content: "Second", mediaIds: [] },
    ]
    const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(),
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(textSeed, "text:post-1")
      result.current.handleComposerChange(hydratedSeed, "hydrated:post-1:1,part-2")
    })
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(saveParts).not.toHaveBeenCalled()
  })
})

describe("blur save inside the dialog that holds the card (the Studio posts sheet below 2xl)", () => {
  const parts: PartInput[] = [
    { content: "First", mediaIds: [] },
    { content: "Edited second", mediaIds: [] },
  ]

  function setup(hostedInDialog?: boolean) {
    const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(), hostedInDialog,
    }), { wrapper: IntlWrapper })
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
    })
    // The sheet: a dialog holding this card, another card and a header button.
    const sheet = document.createElement("div")
    sheet.setAttribute("role", "dialog")
    const card = document.createElement("div")
    const otherCard = document.createElement("button")
    const header = document.createElement("button")
    sheet.append(header, card, otherCard)
    // A modal opened from the card: its own dialog, portalled to the body.
    const modal = document.createElement("div")
    modal.setAttribute("role", "dialog")
    const modalButton = document.createElement("button")
    modal.append(modalButton)
    document.body.append(sheet, modal)
    const blurTo = (next: HTMLElement) => act(() => result.current.onCardBlur?.({
      currentTarget: card, relatedTarget: next,
    } as unknown as FocusEvent<HTMLDivElement>))
    return { result, saveParts, sheet, otherCard, header, modalButton, blurTo }
  }

  it("saves when focus moves to another card or the sheet header", async () => {
    const { result, saveParts, otherCard, header, sheet, blurTo } = setup(true)
    blurTo(otherCard)
    await waitFor(() => expect(saveParts).toHaveBeenCalledExactlyOnceWith(parts))
    await waitFor(() => expect(result.current.isEditingThread).toBe(false))

    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
    })
    blurTo(header)
    await waitFor(() => expect(saveParts).toHaveBeenCalledTimes(2))
    // A click on the sheet's own background focuses the sheet itself.
    act(() => {
      result.current.expandThread()
      result.current.handleComposerChange(parts)
    })
    blurTo(sheet)
    await waitFor(() => expect(saveParts).toHaveBeenCalledTimes(3))
  })

  it("keeps editing when focus moves into a modal opened from the card", () => {
    const { result, saveParts, modalButton, blurTo } = setup(true)
    blurTo(modalButton)
    expect(saveParts).not.toHaveBeenCalled()
    expect(result.current.threadEditing).toBe(true)
  })

  it("without the option (PostCard) skips any focus inside a dialog, as before", () => {
    const { result, saveParts, otherCard, modalButton, blurTo } = setup()
    blurTo(otherCard)
    blurTo(modalButton)
    expect(saveParts).not.toHaveBeenCalled()
    expect(result.current.threadEditing).toBe(true)
  })
})

describe("unthread after an autosave", () => {
  it("waits for the in-flight autosave, so the survivor is the last write", async () => {
    vi.useFakeTimers()
    try {
      const two: PartInput[] = [
        { content: "Keep", mediaIds: [] },
        { content: "Drop me", mediaIds: [] },
      ]
      let resolveAutosave!: (value: { id: string }) => void
      const saveParts = vi.fn()
        .mockImplementationOnce(() => new Promise<{ id: string }>((resolve) => { resolveAutosave = resolve }))
        .mockResolvedValueOnce({ id: "single" })
      const onSaved = vi.fn()
      const { result } = renderHook(() => usePostCardThread({
        isThread: true, editable: true, saveParts, onSaved, autosaveMs: 1500,
      }), { wrapper: IntlWrapper })
      act(() => {
        result.current.expandThread()
        result.current.handleComposerChange([{ content: "Keep", mediaIds: [] }, { content: "", mediaIds: [] }])
      })
      act(() => result.current.handleComposerChange(two))
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(saveParts).toHaveBeenCalledTimes(1)

      let unthread!: Promise<boolean>
      act(() => { unthread = result.current.handleUnthread(two[0]) })
      await act(async () => { await Promise.resolve() })
      // The survivor waits for the older two-part write to land first.
      expect(saveParts).toHaveBeenCalledTimes(1)

      await act(async () => { resolveAutosave({ id: "two" }) })
      expect(await unthread).toBe(true)
      expect(saveParts).toHaveBeenNthCalledWith(2, [two[0]])
      expect(onSaved).toHaveBeenLastCalledWith({ id: "single" })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe("thread idle autosave", () => {
  const shown: PartInput[] = [
    { content: "First", mediaIds: [] },
    { content: "Second", mediaIds: [] },
  ]
  const typed: PartInput[] = [
    { content: "First", mediaIds: [] },
    { content: "Second, edited", mediaIds: ["image-2"] },
  ]

  it("saves parts 2+ after the idle window, keeps editing, and the blur writes nothing again", async () => {
    vi.useFakeTimers()
    try {
      const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
      const onSaved = vi.fn()
      const { result } = renderHook(() => usePostCardThread({
        isThread: true, editable: true, saveParts, onSaved, autosaveMs: 1500,
      }), { wrapper: IntlWrapper })
      act(() => {
        result.current.expandThread()
        result.current.handleComposerChange(shown) // the composer's mount report
      })
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(saveParts).not.toHaveBeenCalled()

      act(() => result.current.handleComposerChange(typed))
      await act(async () => { await vi.advanceTimersByTimeAsync(1400) })
      expect(saveParts).not.toHaveBeenCalled()
      await act(async () => { await vi.advanceTimersByTimeAsync(200) })
      expect(saveParts).toHaveBeenCalledExactlyOnceWith(typed)
      expect(result.current.threadEditing).toBe(true)
      expect(onSaved).not.toHaveBeenCalled()

      let saved = false
      await act(async () => { saved = await result.current.saveThread() })
      expect(saved).toBe(true)
      expect(saveParts).toHaveBeenCalledTimes(1)
      expect(onSaved).toHaveBeenCalledExactlyOnceWith({ id: "saved" })
      expect(result.current.isEditingThread).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it("restarts the window on each change and skips an invalid thread silently", async () => {
    vi.useFakeTimers()
    try {
      const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
      const { result } = renderHook(() => usePostCardThread({
        isThread: true, editable: true, saveParts, onSaved: vi.fn(), autosaveMs: 1500,
      }), { wrapper: IntlWrapper })
      act(() => {
        result.current.expandThread()
        result.current.handleComposerChange(shown)
      })
      act(() => result.current.handleComposerChange([shown[0], { content: "Sec", mediaIds: [] }]))
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      act(() => result.current.handleComposerChange(typed))
      await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
      expect(saveParts).not.toHaveBeenCalled()
      await act(async () => { await vi.advanceTimersByTimeAsync(600) })
      expect(saveParts).toHaveBeenCalledExactlyOnceWith(typed)

      act(() => {
        result.current.handleComposerChange([typed[0], { content: "", mediaIds: [] }])
        result.current.setThreadValid(false)
      })
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(saveParts).toHaveBeenCalledTimes(1)
      expect(toast.error).not.toHaveBeenCalled()
      expect(result.current.threadEditing).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it("checks a part-1 block silently in the background and leaves it to the blur", async () => {
    vi.useFakeTimers()
    try {
      const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
      const blocksFirstPart = vi.fn((content: string | undefined) => (content ?? "").includes("http"))
      const { result } = renderHook(() => usePostCardThread({
        isThread: true, editable: true, saveParts, onSaved: vi.fn(), blocksFirstPart, autosaveMs: 1500,
      }), { wrapper: IntlWrapper })
      act(() => {
        result.current.expandThread()
        result.current.handleComposerChange(shown)
      })
      act(() => result.current.handleComposerChange(typed))
      await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
      expect(blocksFirstPart).toHaveBeenLastCalledWith("First", { silent: true })
      expect(saveParts).toHaveBeenCalledExactlyOnceWith(typed)

      const linked: PartInput[] = [{ content: "See http://x.co", mediaIds: [] }, typed[1]]
      act(() => result.current.handleComposerChange(linked))
      await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
      expect(saveParts).toHaveBeenCalledTimes(1)
      expect(result.current.pendingPartsRef.current).toEqual(linked)

      let saved = true
      await act(async () => { saved = await result.current.saveThread() })
      expect(saved).toBe(false)
      expect(blocksFirstPart).toHaveBeenLastCalledWith("See http://x.co", { silent: false })
    } finally {
      vi.useRealTimers()
    }
  })

  it("leaves a background refusal for the next save, which reports it and retries", async () => {
    vi.useFakeTimers()
    try {
      const saveParts = vi.fn()
        .mockRejectedValueOnce(new ApiError(409, "Generation in progress. Try again when it finishes."))
        .mockRejectedValueOnce(new ApiError(409, "Generation in progress. Try again when it finishes."))
      const { result } = renderHook(() => usePostCardThread({
        isThread: true, editable: true, saveParts, onSaved: vi.fn(), autosaveMs: 1500,
      }), { wrapper: IntlWrapper })
      act(() => {
        result.current.expandThread()
        result.current.handleComposerChange(shown)
      })
      act(() => result.current.handleComposerChange(typed))
      await act(async () => { await vi.advanceTimersByTimeAsync(1600) })
      expect(saveParts).toHaveBeenCalledTimes(1)
      expect(toast.error).not.toHaveBeenCalled()
      expect(result.current.pendingPartsRef.current).toEqual(typed)

      let saved = true
      await act(async () => { saved = await result.current.saveThread() })
      expect(saved).toBe(false)
      expect(saveParts).toHaveBeenNthCalledWith(2, typed)
      expect(toast.error).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })
})

it("flushes a timing-only change on fast leave and autosaves a later clear", async () => {
  vi.useFakeTimers()
  try {
    const seed: PartInput[] = [{ content: "Root", mediaIds: [] }, { id: "part-2", content: "Reply", mediaIds: [], delaySeconds: 300 }]
    const saveParts = vi.fn().mockResolvedValue({ id: "saved" })
    const { result } = renderHook(() => usePostCardThread({
      isThread: true, editable: true, saveParts, onSaved: vi.fn(), autosaveMs: 1500,
    }), { wrapper: IntlWrapper })
    act(() => { result.current.expandThread(); result.current.handleComposerChange(seed, "seed") })
    const delayed = [seed[0], { ...seed[1], delaySeconds: 600 }]
    act(() => result.current.handleComposerChange(delayed, "seed"))
    await act(async () => { await result.current.saveThreadOnLeave() })
    expect(saveParts).toHaveBeenCalledExactlyOnceWith(delayed)
    act(() => { result.current.expandThread(); result.current.handleComposerChange(delayed, "reopened") })
    const cleared = [seed[0], { ...seed[1], delaySeconds: null }]
    act(() => result.current.handleComposerChange(cleared, "reopened"))
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(saveParts).toHaveBeenLastCalledWith(cleared)
    expect(saveParts).toHaveBeenCalledTimes(2)
  } finally { vi.useRealTimers() }
})
