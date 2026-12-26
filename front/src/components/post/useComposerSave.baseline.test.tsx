/**
 * A clear is against what the server holds.
 *
 * An existing draft gets a new version and a first comment of its own for X,
 * and Schedule writes the post — then its delivery request fails and the
 * composer stays open. The user takes the version and the comment off and
 * saves again: the save clears both, though the post as it opened had neither
 * (the server merges only the keys it is given, so an omitted clear kept them).
 */
import { act, renderHook } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { toast } from "sonner"
import { ApiError } from "@/services/api"
import { getPost, updatePost } from "@/services/posts"
import { deleteMedia, reorderMedia } from "@/services/media"
import { MediaEditsNotSavedError } from "@/components/post/composerApiMessage"
import { makePost, makePostMedia } from "@/test/factories/posts"
import { networksCatalog } from "@/test/factories/networks"
import { setNetworksCatalog } from "@/lib/networkLimits"
import { IntlWrapper } from "@/test/render"
import type { ComposerValidationStage } from "@/components/post/composerContext"

import { useComposerSave } from "./useComposerSave"

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/posts", () => ({
  createPost: vi.fn(), updatePost: vi.fn(), getPost: vi.fn(),
}))
vi.mock("@/services/media", () => ({ deleteMedia: vi.fn(), reorderMedia: vi.fn() }))

const opened = makePost({ id: "p1", socialConnectionId: "x", perConnectionSettings: {} })

function mount(initialPost = opened, extra: Record<string, unknown> = {}) {
  const given: Record<string, unknown> = {
    connectors: [{ id: "x", platform: "x" }],
    initialPost,
    sessionId: undefined,
    newPostContent: "Shared",
    newPostConnectionId: "x",
    isThread: false,
    newPostIsGhost: false,
    newPostMedia: [],
    threadMedia: [],
    threadInitialParts: [],
    threadPartsRef: { current: [] },
    serverIsThreadRef: { current: false },
    draftPostIdRef: { current: "p1" },
    ensureDraftPostPromiseRef: { current: null },
    pendingMediaRemovalsRef: { current: new Set<string>() },
    eventDate: { date: "2030-01-07", time: "10:00" },
    selectedScheduleAccounts: new Set(["x"]),
    postConnectionIds: new Set(["x"]),
    variantConnectionIds: new Set(["x"]),
    heldPostAccounts: new Set(),
    schedules: {},
    contentOverrides: { x: "X's own" },
    partsOverrides: {},
    commentOverrides: { x: "X's comment" },
    firstComment: "",
    firstCommentDelaySeconds: null,
    autoPlug: null,
    connectionPlatformSettingsPayload: {},
    planResolved: true,
    membershipEdited: false,
    // The X root-link price: closed composer, no publish targets, no links.
    open: false,
    selectedPublishAccounts: new Set(),
    scheduleModeForAccount: () => "auto",
    effectivePartsFor: () => [],
    ...extra,
  }
  const ctx = new Proxy(given, {
    get(target, key: string) {
      if (key in target) return target[key]
      return (target[key] = vi.fn())
    },
  }) as unknown as ComposerValidationStage
  const view = renderHook(() => useComposerSave(ctx), { wrapper: IntlWrapper })
  return { view, given }
}

describe("a save after a later step failed", () => {
  it("Clears the version and comment the earlier save wrote", async () => {
    // The first save stores X's version and comment.
    vi.mocked(updatePost).mockResolvedValueOnce(makePost({
      id: "p1", socialConnectionId: "x",
      perConnectionSettings: { x: { contentOverride: "X's own", commentOverride: "X's comment" } },
    }))
    vi.mocked(getPost).mockResolvedValue(opened)
    const { view, given } = mount()
    await act(async () => { await view.result.current.writeContentToServer(false) })

    // (Its delivery request failed; the composer is still open.) Both are taken off.
    given.contentOverrides = {}
    given.commentOverrides = {}
    view.rerender()
    vi.mocked(updatePost).mockResolvedValueOnce(opened)
    await act(async () => { await view.result.current.writeContentToServer(false) })

    const second = vi.mocked(updatePost).mock.calls[1][1]
    expect(second.connectionContentOverrides).toEqual({ x: null })
    expect(second.connectionCommentOverrides).toEqual({ x: null })
  })
})

// A file the user took off the saved post leaves it only once
// the save went through, and only when the media being saved no longer holds
// it; a single post's new order goes with the save; a step that fails throws
// so the composer stays open and no delivery step runs.
describe("files taken off the saved post", () => {
  const savedWith = (...ids: string[]) => makePost({
    id: "p1", socialConnectionId: "x", perConnectionSettings: {},
    media: ids.map((id, position) => makePostMedia({ id, position })),
  })

  it("are deleted after the save, never before it; a refused one stays marked and the save throws", async () => {
    const order: string[] = []
    const marked = new Set(["gone", "already", "stuck"])
    vi.mocked(updatePost).mockImplementationOnce(async () => {
      order.push("save")
      return savedWith("gone", "kept", "stuck")
    })
    vi.mocked(deleteMedia).mockImplementation(async (_post, id) => {
      order.push(`delete ${id}`)
      if (id === "already") throw new ApiError(404, "Media not found", { method: "DELETE", endpoint: "/m", body: {} })
      if (id === "stuck") throw new ApiError(500, "boom", { method: "DELETE", endpoint: "/m", body: {} })
    })
    const { view } = mount(opened, {
      pendingMediaRemovalsRef: { current: marked },
      newPostMedia: [makePostMedia({ id: "kept" })],
    })
    let failure: unknown
    await act(async () => { await view.result.current.writeContentToServer(false).catch((err) => { failure = err }) })

    expect(order).toEqual(["save", "delete gone", "delete already", "delete stuck"])
    expect(vi.mocked(deleteMedia).mock.calls.every(([post]) => post === "p1")).toBe(true)
    expect([...marked]).toEqual(["stuck"])
    expect(failure).toBeInstanceOf(MediaEditsNotSavedError)
    expect(reorderMedia).not.toHaveBeenCalled()
  })

  it("all gone: the answer no longer lists them", async () => {
    vi.mocked(updatePost).mockResolvedValueOnce(savedWith("gone", "kept"))
    vi.mocked(deleteMedia).mockResolvedValue(undefined)
    const { view } = mount(opened, {
      pendingMediaRemovalsRef: { current: new Set(["gone"]) },
      newPostMedia: [makePostMedia({ id: "kept" })],
    })
    let saved: Awaited<ReturnType<typeof view.result.current.writeContentToServer>> | undefined
    await act(async () => { saved = await view.result.current.writeContentToServer(false) })
    expect(saved?.media.map((m) => m.id)).toEqual(["kept"])
  })

  it("stay on the post when the save fails", async () => {
    const marked = new Set(["m1"])
    vi.mocked(updatePost).mockRejectedValueOnce(new ApiError(500, "boom", { method: "PUT", endpoint: "/p", body: {} }))
    const { view } = mount(opened, { pendingMediaRemovalsRef: { current: marked } })
    await act(async () => { await view.result.current.writeContentToServer(false).catch(() => null) })

    expect(deleteMedia).not.toHaveBeenCalled()
    expect(reorderMedia).not.toHaveBeenCalled()
    expect([...marked]).toEqual(["m1"])
  })

  it("a marked file the editor holds again (the assistant's Undo) is kept and unmarked — single post and thread", async () => {
    const single = new Set(["back", "off"])
    vi.mocked(updatePost).mockResolvedValueOnce(savedWith("back", "off"))
    const one = mount(opened, {
      pendingMediaRemovalsRef: { current: single },
      newPostMedia: [makePostMedia({ id: "back" })],
    })
    await act(async () => { await one.view.result.current.writeContentToServer(false) })
    expect(vi.mocked(deleteMedia).mock.calls.map(([, id]) => id)).toEqual(["off"])
    expect([...single]).toEqual([])

    vi.mocked(deleteMedia).mockClear()
    const thread = new Set(["t-back"])
    vi.mocked(updatePost).mockResolvedValueOnce(savedWith())
    const two = mount(opened, {
      isThread: true,
      pendingMediaRemovalsRef: { current: thread },
      threadPartsRef: { current: [{ content: "one", mediaIds: [] }, { content: "two", mediaIds: ["t-back"] }] },
    })
    await act(async () => { await two.view.result.current.writeContentToServer(false) })
    expect(deleteMedia).not.toHaveBeenCalled()
    expect([...thread]).toEqual([])
  })

  it("a single post's new order goes after the save, the files still to go last; the same order sends nothing", async () => {
    const calls: string[] = []
    vi.mocked(updatePost).mockImplementationOnce(async () => { calls.push("save"); return savedWith("i1", "i2", "i3") })
    vi.mocked(reorderMedia).mockImplementationOnce(async (_post, ids) => { calls.push(`reorder ${ids.join(",")}`); return [] })
    vi.mocked(deleteMedia).mockImplementation(async (_post, id) => { calls.push(`delete ${id}`) })
    const { view } = mount(opened, {
      pendingMediaRemovalsRef: { current: new Set(["i1"]) },
      newPostMedia: [makePostMedia({ id: "i3" }), makePostMedia({ id: "i2" })],
    })
    let saved: Awaited<ReturnType<typeof view.result.current.writeContentToServer>> | undefined
    await act(async () => { saved = await view.result.current.writeContentToServer(false) })
    expect(calls).toEqual(["save", "reorder i3,i2,i1", "delete i1"])
    expect(saved?.media.map((m) => m.id)).toEqual(["i3", "i2"])

    vi.mocked(reorderMedia).mockClear()
    vi.mocked(updatePost).mockResolvedValueOnce(savedWith("i3", "i2"))
    const same = mount(opened, { newPostMedia: [makePostMedia({ id: "i3" }), makePostMedia({ id: "i2" })] })
    await act(async () => { await same.view.result.current.writeContentToServer(false) })
    expect(reorderMedia).not.toHaveBeenCalled()
  })

  it("a refused reorder throws after the save, the marks kept for the next one", async () => {
    vi.mocked(updatePost).mockResolvedValueOnce(savedWith("i1", "i2"))
    vi.mocked(reorderMedia).mockRejectedValueOnce(new ApiError(500, "boom", { method: "PUT", endpoint: "/r", body: {} }))
    const marked = new Set(["i0"])
    const { view } = mount(opened, {
      pendingMediaRemovalsRef: { current: marked },
      newPostMedia: [makePostMedia({ id: "i2" }), makePostMedia({ id: "i1" })],
    })
    let failure: unknown
    await act(async () => { await view.result.current.writeContentToServer(false).catch((err) => { failure = err }) })
    expect(failure).toBeInstanceOf(MediaEditsNotSavedError)
    expect(deleteMedia).not.toHaveBeenCalled()
    expect([...marked]).toEqual(["i0"])
  })

  it("the text the failed save wrote becomes the saved post Discard keeps", async () => {
    const written = savedWith("i1", "i2")
    vi.mocked(updatePost).mockResolvedValueOnce(written)
    vi.mocked(reorderMedia).mockRejectedValueOnce(new ApiError(500, "boom", { method: "PUT", endpoint: "/r", body: {} }))
    const { view, given } = mount(opened, {
      newPostMedia: [makePostMedia({ id: "i2" }), makePostMedia({ id: "i1" })],
    })
    await act(async () => { await view.result.current.writeContentToServer(false).catch(() => null) })
    expect(given.setSavedPost).toHaveBeenCalledWith(written)
  })
})

describe("a save edited from an older copy", () => {
  it("sends the copy it opened on, then each save's answer", async () => {
    vi.mocked(updatePost).mockReset()
    const openedVersion = { ...opened, editVersion: "v-open" }
    const { view } = mount(openedVersion)
    vi.mocked(updatePost).mockResolvedValueOnce({ ...openedVersion, editVersion: "v-saved" })
    await act(async () => { await view.result.current.writeContentToServer(false) })
    vi.mocked(updatePost).mockResolvedValueOnce({ ...openedVersion, editVersion: "v-saved-2" })
    await act(async () => { await view.result.current.writeContentToServer(false) })

    expect(vi.mocked(updatePost).mock.calls[0][1].expectEditVersion).toBe("v-open")
    expect(vi.mocked(updatePost).mock.calls[1][1].expectEditVersion).toBe("v-saved")
  })

  it("keeps the composer open with a reload offer on post_changed, and words a 500 without its raw text", async () => {
    vi.mocked(updatePost).mockReset()
    const { view, given } = mount()
    Object.assign(given, { mediaIsUploading: false, contentValid: true, selectedConnector: { id: "x", platform: "x" } })
    view.rerender()
    vi.mocked(updatePost).mockRejectedValueOnce(new ApiError(409, "This post changed in the meantime. Reload to see it.", {
      method: "PUT", endpoint: "/api/posts/p1", body: { detail: "x", code: "post_changed", status: "draft" },
    }))
    await act(async () => { await view.result.current.handleSaveDraft() })
    expect(given.onOpenChange).not.toHaveBeenCalled()
    expect(given.resetState).not.toHaveBeenCalled()
    expect(toast.error).toHaveBeenLastCalledWith(
      "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Reload" }) }),
    )

    vi.mocked(updatePost).mockRejectedValueOnce(new ApiError(500, "Internal Server Error", {
      method: "PUT", endpoint: "/api/posts/p1", body: "Internal Server Error",
    }))
    await act(async () => { await view.result.current.handleSaveDraft() })
    expect(toast.error).toHaveBeenLastCalledWith("Couldn't save — your text is still here. Try again.")
    expect(given.onOpenChange).not.toHaveBeenCalled()
  })
})

describe("a date this opening did not change", () => {
  // The composer's own inputs are local wall time; the post's date is an instant.
  const at = (date: string, time: string) => new Date(`${date}T${time}:00`).toISOString()

  it("is left out of a text save, so a tab left open never moves the post back", async () => {
    vi.mocked(updatePost).mockReset()
    const dated = { ...opened, eventDate: at("2030-01-07", "10:00") }
    const { view } = mount(dated)
    vi.mocked(updatePost).mockResolvedValue(dated)
    await act(async () => { await view.result.current.writeContentToServer(false) })
    expect(vi.mocked(updatePost).mock.calls[0][1].eventDate).toBeUndefined()
  })

  it("is left out when Schedule or Update derives it from untouched delivery times", async () => {
    vi.mocked(updatePost).mockReset()
    const dated = { ...opened, eventDate: at("2030-01-07", "10:00") }
    const { view, given } = mount(dated)
    given.schedules = { x: { date: "2030-01-07", time: "10:00" } }
    view.rerender()
    vi.mocked(updatePost).mockResolvedValue(dated)
    await act(async () => { await view.result.current.writeContentToServer(true) })
    expect(vi.mocked(updatePost).mock.calls[0][1].eventDate).toBeUndefined()
  })

  it("is sent once the user picks another date or time here", async () => {
    vi.mocked(updatePost).mockReset()
    const dated = { ...opened, eventDate: at("2030-01-07", "10:00") }
    const { view, given } = mount(dated)
    given.eventDate = { date: "2030-01-08", time: "10:00" }
    view.rerender()
    vi.mocked(updatePost).mockResolvedValue(dated)
    await act(async () => { await view.result.current.writeContentToServer(false) })
    expect(vi.mocked(updatePost).mock.calls[0][1].eventDate).toBe(at("2030-01-08", "10:00"))

    // Schedule's own re-time: the delivery's new time is the post's date.
    given.schedules = { x: { date: "2030-01-09", time: "12:30" } }
    view.rerender()
    await act(async () => { await view.result.current.writeContentToServer(true) })
    expect(vi.mocked(updatePost).mock.calls[1][1].eventDate).toBe(at("2030-01-09", "12:30"))
  })
})

describe("the save's toast for Schedule / Update", () => {
  it("offers Reload for a delivery moved in another tab, and keeps the text on a 500", () => {
    const { view } = mount()
    view.result.current.showSaveError(new ApiError(409, "This delivery changed in the meantime. Reload to see it.", {
      method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1", body: { detail: "x", code: "delivery_changed" },
    }), "Failed to save schedule")
    expect(toast.error).toHaveBeenLastCalledWith(
      "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Reload" }) }),
    )
    view.result.current.showSaveError(new TypeError("Failed to fetch"), "Failed to save schedule")
    expect(toast.error).toHaveBeenLastCalledWith("Couldn't save — your text is still here. Try again.")
  })

  it("after the text went through, never says the text is only in the editor", () => {
    const { view } = mount()
    const title = "Your text was saved, but the schedule wasn't"
    view.result.current.showSaveError(new ApiError(409, "changed", {
      method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1", body: { detail: "x", code: "delivery_changed" },
    }), title, title, true)
    expect(toast.error).toHaveBeenLastCalledWith(title, expect.objectContaining({
      description: "This post's deliveries were changed in another tab or app. Reload to see them.",
      action: expect.objectContaining({ label: "Reload" }),
    }))
    view.result.current.showSaveError(new ApiError(500, "Internal Server Error", {
      method: "PUT", endpoint: "/api/v1/scheduled-posts/plans/p1", body: "Internal Server Error",
    }), title, title, true)
    expect(toast.error).toHaveBeenLastCalledWith(title, { description: "Something went wrong on our side. Try again in a minute." })
  })
})

describe("an emptied own caption (blank_root_allowed)", () => {
  // Instagram and Facebook (`caption_optional_with_media`, like X) are preview networks,
  // outside the default test catalog; setup.ts's afterEach resets it.
  beforeEach(() => setNetworksCatalog(networksCatalog()))
  const photo = makePostMedia({ id: "photo", mimeType: "image/jpeg" })
  const pending = makePostMedia({ id: "pending", mimeType: "image/jpeg", status: "pending" })
  const connectors = [{ id: "x", platform: "x" }, { id: "ig", platform: "instagram" }, { id: "fb", platform: "facebook" }]

  async function saveWith(contentOverrides: Record<string, string>, extra: Record<string, unknown> = {}, initialPost = opened) {
    vi.mocked(updatePost).mockReset()
    vi.mocked(updatePost).mockResolvedValue(initialPost)
    const { view, given } = mount(initialPost, {
      connectors, newPostMedia: [photo], contentOverrides, commentOverrides: {},
      postConnectionIds: new Set(Object.keys(contentOverrides)), variantConnectionIds: new Set(Object.keys(contentOverrides)), ...extra,
    })
    await act(async () => { await view.result.current.writeContentToServer(false) })
    const setContentOverrides = given.setContentOverrides as ReturnType<typeof vi.fn>
    const update = setContentOverrides.mock.calls[0]?.[0] as ((previous: Record<string, string>) => Record<string, string>) | undefined
    return update ? update(contentOverrides) : contentOverrides
  }

  // X is caption_optional_with_media too.
  it("keeps an X, Instagram or Facebook tab's blank caption on a plain media post", async () => {
    expect(await saveWith({ ig: "", fb: "  " })).toEqual({ ig: "", fb: "  " })
    expect(await saveWith({ x: "", ig: "" })).toEqual({ x: "", ig: "" })
  })

  it("still drops a blank X or Instagram tab with no uploaded media, in a thread or answering a comment", async () => {
    expect(await saveWith({ x: "", ig: "" }, { newPostMedia: [pending] })).toEqual({})
    expect(await saveWith({ x: "", ig: "" }, { newPostMedia: [] })).toEqual({})
    expect(await saveWith({ x: "", ig: "" }, { isThread: true, threadPartsRef: { current: [{ content: "Shared", mediaIds: ["photo"] }] } })).toEqual({})
    const answer = makePost({ id: "p1", socialConnectionId: "x", perConnectionSettings: {}, replyTo: { id: "c1", url: "https://instagram.com/p/c1" } })
    expect(await saveWith({ x: "", ig: "" }, {}, answer)).toEqual({})
  })

  it("still drops a caption equal to the shared text", async () => {
    expect(await saveWith({ ig: "Shared", fb: "Own" })).toEqual({ fb: "Own" })
  })
})

describe("an autosave in a tab left open while the draft moved elsewhere", () => {
  it("leaves the date and the Auto-plug out until they change here", async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(updatePost).mockReset()
      const day = (date: string) => new Date(`${date}T10:00:00`).toISOString()
      const created = makePost({ id: "p1", socialConnectionId: "x", perConnectionSettings: {}, eventDate: day("2030-01-07") })
      vi.mocked(updatePost).mockResolvedValue({ ...created, eventDate: day("2030-02-01") })
      const { view, given } = mount(undefined, {
        initialPost: null, createdDraftRef: { current: created }, open: true, isEditMode: false, draftPostId: "p1",
        isBusy: false, savedPost: null, mediaIsUploading: false,
      })
      const rest = async () => {
        view.rerender()
        await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
        return vi.mocked(updatePost).mock.lastCall![1]
      }
      const typed = await rest()
      expect(typed.content).toBe("Shared")
      expect(typed.eventDate).toBeUndefined()
      expect(typed.autoPlug).toBeUndefined()

      given.eventDate = { date: "2030-01-09", time: "10:00" }
      given.autoPlug = { reply: "More here", minLikes: 5, repost: false }
      const changed = await rest()
      expect(changed.eventDate).toBe(day("2030-01-09"))
      expect(changed.autoPlug).toMatchObject({ reply: "More here" })

      given.newPostContent = "Shared, longer"
      const later = await rest()
      expect(later.content).toBe("Shared, longer")
      expect(later.eventDate).toBeUndefined()
      expect(later.autoPlug).toBeUndefined()
    } finally {
      vi.useRealTimers()
    }
  })
})
