import { act, renderHook } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { toast } from "sonner"
import { IntlWrapper } from "@/test/render/providers"
import { assistantEdit } from "@/services/assistant"
import { updatePost } from "@/services/posts"
import { makePost } from "@/test/factories/posts"
import { usePostCardBody } from "./usePostCardBody"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ refreshUser: vi.fn(async () => undefined) }) }))
vi.mock("@/services/assistant", () => ({ assistantEdit: vi.fn() }))
vi.mock("@/services/posts", () => ({ updatePost: vi.fn() }))

beforeEach(() => vi.clearAllMocks())

it("keeps formatted copy retryable after a failed Drafts save", async () => {
  const post = makePost({ id: "draft", content: "Old copy" })
  vi.mocked(assistantEdit).mockResolvedValue({ new_post_text: "Formatted copy" } as never)
  vi.mocked(updatePost)
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce({ ...post, content: "Formatted copy" })
  const setEditedContent = vi.fn()
  const lastSavedContentRef = { current: "Old copy" }
  const { result } = renderHook(() => usePostCardBody({
    post, isArchived: false, displayPlatform: "threads", editedContent: "Old copy",
    setEditedContent, lastSavedContentRef,
    singleDeliveryConnectionId: null, singleDeliveryPartsOverride: null,
    effectiveConnectionId: null, setXLinkBlockOpen: vi.fn(),
    setIsSaving: vi.fn(), mergeSettingsFromServer: vi.fn(),
  }), { wrapper: IntlWrapper })

  await act(async () => { await result.current.handleFixFormat() })
  // The assistant's own Fix & format: its key, the rules the server's (post_format).
  expect(assistantEdit).toHaveBeenCalledWith(expect.objectContaining({
    post_text: "Old copy", quick_action: "fix-format", caller: "drafts_card", ai_source: "api",
  }))
  expect(vi.mocked(assistantEdit).mock.calls[0][0].instruction).not.toContain("Formatting:")
  expect(setEditedContent).toHaveBeenCalledWith("Formatted copy")
  expect(updatePost).toHaveBeenCalledWith("draft", { content: "Formatted copy" })
  expect(lastSavedContentRef.current).toBe("Old copy")
  expect(toast.error).toHaveBeenCalledWith("Couldn't save post. Try again.")

  await act(async () => { expect(await result.current.flushBody()).toBe(true) })
  expect(updatePost).toHaveBeenCalledTimes(2)
  expect(updatePost).toHaveBeenLastCalledWith("draft", { content: "Formatted copy" })
  expect(lastSavedContentRef.current).toBe("Formatted copy")
})

it("sends the copy the card last read or wrote, and keeps the text on a stale tab's 409", async () => {
  const { ApiError } = await import("@/services/api")
  const post = makePost({ id: "draft", content: "Old copy", editVersion: "v1" })
  const editVersionRef = { current: "v1" as string | undefined }
  const lastSavedContentRef = { current: "Old copy" }
  const mergeSettingsFromServer = vi.fn((next) => { editVersionRef.current = next.editVersion })
  const onReload = vi.fn()
  let text = "Tab B text"
  const { result, rerender } = renderHook(() => usePostCardBody({
    post, isArchived: false, displayPlatform: "threads", editedContent: text,
    setEditedContent: vi.fn(), lastSavedContentRef,
    singleDeliveryConnectionId: null, singleDeliveryPartsOverride: null,
    effectiveConnectionId: null, setXLinkBlockOpen: vi.fn(),
    setIsSaving: vi.fn(), mergeSettingsFromServer, editVersionRef, onReload,
  }), { wrapper: IntlWrapper })

  vi.mocked(updatePost).mockRejectedValueOnce(new ApiError(409, "changed", {
    method: "PUT", endpoint: "/api/posts/draft", body: { detail: "changed", code: "post_changed", status: "draft" },
  }))
  await act(async () => { expect(await result.current.flushBody()).toBe(false) })
  expect(updatePost).toHaveBeenLastCalledWith("draft", { content: "Tab B text", expectEditVersion: "v1" })
  expect(lastSavedContentRef.current).toBe("Old copy")
  expect(toast.error).toHaveBeenLastCalledWith(
    "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
    expect.objectContaining({ action: expect.objectContaining({ label: "Reload", onClick: onReload }) }),
  )

  // After a fresh read the next saves carry each answer's version.
  editVersionRef.current = "v2"
  vi.mocked(updatePost).mockResolvedValueOnce({ ...post, content: "Tab B text", editVersion: "v3" })
  await act(async () => { expect(await result.current.flushBody()).toBe(true) })
  expect(updatePost).toHaveBeenLastCalledWith("draft", { content: "Tab B text", expectEditVersion: "v2" })
  text = "Again"
  rerender()
  vi.mocked(updatePost).mockResolvedValueOnce({ ...post, content: "Again", editVersion: "v4" })
  await act(async () => { expect(await result.current.flushBody()).toBe(true) })
  expect(updatePost).toHaveBeenLastCalledWith("draft", { content: "Again", expectEditVersion: "v3" })
})

it("drops Fix & format's answer when the post was saved elsewhere while the model ran", async () => {
  const post = makePost({ id: "draft", content: "Old copy", editVersion: "v1" })
  const editVersionRef = { current: "v1" as string | undefined }
  const setEditedContent = vi.fn()
  let answer!: (value: { reply: string; new_post_text: string }) => void
  vi.mocked(assistantEdit).mockReturnValue(new Promise((resolve) => { answer = resolve }))
  const { result } = renderHook(() => usePostCardBody({
    post, isArchived: false, displayPlatform: "threads", editedContent: "Old copy",
    setEditedContent, lastSavedContentRef: { current: "Old copy" },
    singleDeliveryConnectionId: null, singleDeliveryPartsOverride: null,
    effectiveConnectionId: null, setXLinkBlockOpen: vi.fn(),
    setIsSaving: vi.fn(), mergeSettingsFromServer: vi.fn(), editVersionRef, onReload: vi.fn(),
  }), { wrapper: IntlWrapper })

  let run!: Promise<void>
  act(() => { run = result.current.handleFixFormat() })
  // The composer saved newer text meanwhile; the card read its version (a list reload).
  editVersionRef.current = "v2"
  await act(async () => { answer({ reply: "", new_post_text: "Formatted old copy" }); await run })

  expect(updatePost).not.toHaveBeenCalled()
  expect(setEditedContent).not.toHaveBeenCalled()
  expect(toast.error).toHaveBeenCalledWith(
    "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
    expect.objectContaining({ action: expect.objectContaining({ label: "Reload" }) }),
  )
})

it("saves Fix & format's answer against the copy it formatted", async () => {
  const post = makePost({ id: "draft", content: "Old copy", editVersion: "v1" })
  vi.mocked(assistantEdit).mockResolvedValue({ reply: "", new_post_text: "Formatted copy" })
  vi.mocked(updatePost).mockResolvedValue({ ...post, content: "Formatted copy", editVersion: "v2" })
  const { result } = renderHook(() => usePostCardBody({
    post, isArchived: false, displayPlatform: "threads", editedContent: "Old copy",
    setEditedContent: vi.fn(), lastSavedContentRef: { current: "Old copy" },
    singleDeliveryConnectionId: null, singleDeliveryPartsOverride: null,
    effectiveConnectionId: null, setXLinkBlockOpen: vi.fn(),
    setIsSaving: vi.fn(), mergeSettingsFromServer: vi.fn(), editVersionRef: { current: "v1" },
  }), { wrapper: IntlWrapper })
  await act(async () => { await result.current.handleFixFormat() })
  expect(updatePost).toHaveBeenCalledWith("draft", { content: "Formatted copy", expectEditVersion: "v1" })
})

it("allows an acknowledged X root URL save", async () => {
  const post = makePost({ content: "Old copy", socialConnectionPlatform: "x" })
  vi.mocked(updatePost).mockResolvedValue({ ...post, content: "Read example.pl" })
  const setXLinkBlockOpen = vi.fn()
  let needsAcknowledgement = true
  const options = {
    post, isArchived: false, displayPlatform: "x", editedContent: "Read example.pl",
    setEditedContent: vi.fn(), lastSavedContentRef: { current: "Old copy" },
    singleDeliveryConnectionId: null, singleDeliveryPartsOverride: null,
    effectiveConnectionId: null, setXLinkBlockOpen,
    xLinkNeedsAcknowledgement: () => needsAcknowledgement,
    setIsSaving: vi.fn(), mergeSettingsFromServer: vi.fn(),
  }
  const { result } = renderHook(() => usePostCardBody(options), { wrapper: IntlWrapper })
  await act(async () => { expect(await result.current.flushBody()).toBe(false) })
  expect(setXLinkBlockOpen).toHaveBeenCalledWith(true)
  expect(updatePost).not.toHaveBeenCalled()
  needsAcknowledgement = false
  await act(async () => { expect(await result.current.flushBody()).toBe(true) })
  expect(updatePost).toHaveBeenCalledWith(post.id, { content: "Read example.pl" })
})
