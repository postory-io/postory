import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { createPostFromSession, getPost } from "@/services/posts"
import { setChatAccounts, updateSessionPost } from "@/services/sessions"
import { ApiError } from "@/services/api"
import { makePost } from "@/test/factories/posts"
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors"
import type { SessionPost } from "@/types/session"
import { toast } from "sonner"

import { useSessionPostSchedule } from "./useSessionPostSchedule"

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock("react-intl", () => ({ useIntl: () => ({ formatMessage: ({ defaultMessage }: { defaultMessage: string }) => defaultMessage }) }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/posts", () => ({
  createPostFromSession: vi.fn(),
  getPost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/sessions", () => ({
  updateSessionPost: vi.fn(), setChatAccounts: vi.fn(),
  getSession: vi.fn(async () => ({ id: "studio-session" })),
}))

const post = {
  id: "session-post",
  post: "Original Studio text",
  dbPostId: null,
  perConnectionSettings: {},
} as SessionPost

beforeEach(() => {
  vi.clearAllMocks()
})

describe("Edit & Schedule on a generated post", () => {
  it("keeps one opening flight while the card's draft is saved", async () => {
    const draft = makePost({ id: "saved-draft" })
    let resolveSave!: (value: { post: typeof draft; session: never }) => void
    vi.mocked(createPostFromSession).mockReturnValue(new Promise((resolve) => { resolveSave = resolve }) as never)
    vi.mocked(getPost).mockResolvedValue(draft)
    const firstStart = vi.fn()
    const secondStart = vi.fn()
    const secondFailure = vi.fn()
    const { result } = renderHook(() => useSessionPostSchedule({ sessionId: "studio-session", post }))

    let first!: Promise<boolean>
    await act(async () => {
      first = result.current.openSchedule(async () => true, async () => true, () => draft, firstStart)
      await Promise.resolve()
    })
    expect(result.current.isCreatingForSchedule).toBe(true)
    let second: boolean | undefined
    await act(async () => {
      second = await result.current.openSchedule(async () => true, async () => true, () => draft, secondStart, secondFailure)
    })
    expect(second).toBe(false)
    expect(secondStart).not.toHaveBeenCalled()
    expect(secondFailure).not.toHaveBeenCalled()
    expect(createPostFromSession).toHaveBeenCalledTimes(1)

    resolveSave({ post: draft, session: undefined as never })
    let opened: boolean | undefined
    await act(async () => { opened = await first })
    expect(opened).toBe(true)
    expect(firstStart).toHaveBeenCalledOnce()
    expect(result.current.isScheduleOpen).toBe(true)
    expect(result.current.isCreatingForSchedule).toBe(false)
  })

  it.each([null, "existing-shadow"])("does not open or save a draft after a blocked thread save (%s)", async (dbPostId) => {
    const candidate = { ...post, dbPostId }
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post: candidate,
    }))

    await act(async () => result.current.openSchedule(async () => false, async () => true, () => makePost()))

    expect(createPostFromSession).not.toHaveBeenCalled()
    expect(getPost).not.toHaveBeenCalled()
    expect(result.current.isScheduleOpen).toBe(false)
  })

  it("opens the editor on the card's saved draft (saved first), never on a separate shadow", async () => {
    const draft = makePost({ id: "saved-draft", content: post.post })
    vi.mocked(createPostFromSession).mockResolvedValue({ post: draft, session: {} as never })
    vi.mocked(getPost).mockResolvedValue(draft)
    const onPostUpdate = vi.fn()
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post: { ...post, dbPostId: "media-shadow" }, onPostUpdate,
    }))

    await act(async () => result.current.openSchedule(async () => true, async () => true, () => draft))

    expect(createPostFromSession).toHaveBeenCalledExactlyOnceWith("studio-session", post.id)
    expect(getPost).toHaveBeenCalledExactlyOnceWith("saved-draft")
    expect(result.current.schedulePost).toEqual(draft)
    expect(result.current.isScheduleOpen).toBe(true)
    await waitFor(() => expect(onPostUpdate).toHaveBeenCalledWith({ id: "studio-session" }, { messages: true }))
  })

  it("writes the modal's edit onto the saved draft in place", async () => {
    const draft = makePost({ id: "saved-draft" })
    vi.mocked(createPostFromSession).mockResolvedValue({ post: draft, session: {} as never })
    vi.mocked(getPost).mockResolvedValue(draft)
    vi.mocked(updateSessionPost).mockResolvedValue({} as never)
    const onPostUpdate = vi.fn()
    const { result } = renderHook(() => useSessionPostSchedule({ sessionId: "studio-session", post, onPostUpdate }))
    await act(async () => result.current.openSchedule(async () => true, async () => true, () => draft))
    vi.mocked(createPostFromSession).mockClear()

    await act(async () => result.current.applyContent("edited", null, {}, {}))

    expect(updateSessionPost).toHaveBeenCalledOnce()
    expect(createPostFromSession).toHaveBeenCalledExactlyOnceWith("studio-session", post.id)
    expect(onPostUpdate).toHaveBeenLastCalledWith({ id: "studio-session" }, { messages: true })
  })

  // An Update Schedule's old receipt kept "Queued · Cancel" until a reload: the GET's
  // receipts (messages) are applied too, also once the modal closes.
  it("re-reads the whole session, receipts included, when the modal closes", async () => {
    const draft = makePost({ id: "saved-draft" })
    vi.mocked(createPostFromSession).mockResolvedValue({ post: draft, session: {} as never })
    vi.mocked(getPost).mockResolvedValue(draft)
    const onPostUpdate = vi.fn()
    const { result } = renderHook(() => useSessionPostSchedule({ sessionId: "studio-session", post, onPostUpdate }))
    await act(async () => result.current.openSchedule(async () => true, async () => true, () => draft))
    await waitFor(() => expect(onPostUpdate).toHaveBeenCalledOnce())
    onPostUpdate.mockClear()

    const closedBefore = result.current.closedCount
    act(() => result.current.setIsScheduleOpen(false))

    expect(result.current.isScheduleOpen).toBe(false)
    // The card re-reads its media too: what the modal added stays on the draft, a Discard included.
    expect(result.current.closedCount).toBe(closedBefore + 1)
    await waitFor(() => expect(onPostUpdate).toHaveBeenCalledExactlyOnceWith({ id: "studio-session" }, { messages: true }))
  })

  it("does not open or save a draft when the inline text flush is refused", async () => {
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post,
    }))
    await act(async () => result.current.openSchedule(async () => true, async () => false, () => makePost()))
    expect(createPostFromSession).not.toHaveBeenCalled()
    expect(getPost).not.toHaveBeenCalled()
    expect(result.current.isScheduleOpen).toBe(false)
  })

  it("shows a retry message and opens nothing when generation owns the session", async () => {
    vi.mocked(createPostFromSession).mockRejectedValue(new ApiError(409, "Generation in progress. Try again when it finishes.", { body: { code: "generation_in_progress" } }))
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post,
    }))

    await act(async () => result.current.openSchedule(async () => true, async () => true, () => makePost()))

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Generation in progress. Try again when it finishes."))
    expect(getPost).not.toHaveBeenCalled()
    expect(result.current.isScheduleOpen).toBe(false)
  })

  it("omits disconnected variants and preserves the primary when no new account is picked", async () => {
    const live = makeXConnector({ platform_username: "live" })
    const dead = makeXConnector({ platform_username: "gone" })
    const candidate = {
      ...post,
      socialConnectionId: live.id,
      perConnectionSettings: {
        [dead.id]: { contentOverride: "old dead", partsOverride: ["old dead"] },
      },
    } as SessionPost
    vi.mocked(updateSessionPost).mockResolvedValue({} as never)
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post: candidate, connectors: [live],
    }))

    await act(async () => result.current.applyContent(
      "updated", null,
      { [live.id]: "live version", [dead.id]: "dead version" },
      { [dead.id]: [{ content: "dead part", mediaIds: [] }] },
      {
        topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
        socialConnectionId: null, connectionPlatformSettings: { [dead.id]: { communityId: null } },
      },
    ))

    expect(updateSessionPost).toHaveBeenCalledOnce()
    const payload = vi.mocked(updateSessionPost).mock.calls[0][2]
    expect(payload.connectionContentOverrides).toEqual({ [live.id]: "live version" })
    expect(payload.connectionPartsOverrides).toEqual({})
    expect(payload.connectionPlatformSettings).toEqual({})
    expect(payload).not.toHaveProperty("socialConnectionId")
  })

  describe("a card for X and Bluesky, published or scheduled from the modal to one of them", () => {
    const x = makeXConnector({ platform_username: "main" })
    const bluesky = makeBlueskyConnector({ platform_username: "other.bsky.social" })
    const card = {
      ...post,
      socialConnectionId: null, // the chat's main account (X) is the card's
      perConnectionSettings: { [bluesky.id]: { target: true, partsOverride: ["Bluesky version"] } },
    } as SessionPost
    const apply = async (modalMainId: string) => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post: card, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent(
        "Original Studio text", null, {}, { [bluesky.id]: [{ content: "Bluesky version", mediaIds: [] }] },
        {
          topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
          socialConnectionId: modalMainId,
          connectionPlatformSettings: { [x.id]: { communityId: "community-1", shareWithFollowers: false } },
        },
      ))
      return vi.mocked(updateSessionPost).mock.calls[0][2]
    }

    it("Bluesky alone: keeps X as the card's main account and its own settings", async () => {
      const payload = await apply(bluesky.id)

      expect(payload).not.toHaveProperty("socialConnectionId")
      expect(payload).toMatchObject({ communityId: "community-1", shareWithFollowers: false })
      expect(payload).not.toHaveProperty("topicTag")
      expect(payload).not.toHaveProperty("isGhost")
      expect(payload.connectionPartsOverrides).toEqual({ [bluesky.id]: [{ content: "Bluesky version" }] })
    })

    it("X alone: writes the modal's main account and settings as before", async () => {
      const payload = await apply(x.id)

      expect(payload).toMatchObject({ socialConnectionId: x.id, communityId: null, shareWithFollowers: true, isGhost: false })
    })

    it("the modal's account change is the post's own save, never the chat's default", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post: { ...post, perConnectionSettings: {} } as SessionPost, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent("text", null, {}, {}, {
        topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
        socialConnectionId: x.id, connectionPlatformSettings: {}, targetConnectionIds: [x.id, bluesky.id],
      }))

      expect(setChatAccounts).not.toHaveBeenCalled()
      expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toMatchObject({ post: "text", targetConnectionIds: [x.id, bluesky.id] })
    })

    it("a card for one account moves to the account the user swapped it to in the modal", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent("text", null, {}, {}, {
        topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
        socialConnectionId: bluesky.id, connectionPlatformSettings: {}, targetConnectionIds: [bluesky.id],
      }))

      expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toMatchObject({
        socialConnectionId: bluesky.id, targetConnectionIds: [bluesky.id],
      })
    })

    it("A review of Bluesky on a one-account X card keeps X as the card's account", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent("text", null, {}, {}, {
        topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
        socialConnectionId: bluesky.id, connectionPlatformSettings: {},
      }))

      const payload = vi.mocked(updateSessionPost).mock.calls[0][2]
      expect(payload).not.toHaveProperty("socialConnectionId")
      expect(payload).not.toHaveProperty("targetConnectionIds")
    })

    it("A channel removed in the modal leaves the card: its accounts go with the save", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent("text", null, {}, {}, {
        topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
        socialConnectionId: x.id, connectionPlatformSettings: {}, targetConnectionIds: [x.id],
      }))

      expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toMatchObject({ targetConnectionIds: [x.id] })
    })

    it("An account's text written over its stored parts version reaches the card as one part", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      const card = { ...post, perConnectionSettings: { [bluesky.id]: { target: true, partsOverride: ["Old Bluesky"] } } } as SessionPost
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post: card, connectors: [x, bluesky], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent("text", null, { [bluesky.id]: "New Bluesky" }, {}))

      const payload = vi.mocked(updateSessionPost).mock.calls[0][2]
      expect(payload.connectionPartsOverrides).toEqual({ [bluesky.id]: [{ content: "New Bluesky" }] })
      expect(payload.connectionContentOverrides ?? {}).not.toHaveProperty(bluesky.id)
    })

    it("R2-06: the modal's own accounts scope the save, not the card's older read of them", async () => {
      vi.mocked(updateSessionPost).mockResolvedValue({} as never)
      // The card read its accounts before Bluesky was connected; the modal knows it.
      const { result } = renderHook(() => useSessionPostSchedule({
        sessionId: "studio-session", post, connectors: [x], primaryId: x.id,
      }))
      await act(async () => result.current.applyContent(
        "text", null, {}, { [bluesky.id]: [{ content: "Bluesky version", mediaIds: [] }] },
        {
          topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false,
          socialConnectionId: x.id, connectionPlatformSettings: {}, targetConnectionIds: [x.id, bluesky.id],
          connectors: [x, bluesky],
        },
      ))

      expect(vi.mocked(updateSessionPost).mock.calls[0][2]).toMatchObject({
        targetConnectionIds: [x.id, bluesky.id],
        connectionPartsOverrides: { [bluesky.id]: [{ content: "Bluesky version" }] },
      })
    })
  })

  it("reports a completed publish without a misleading Calendar hint", () => {
    const { result } = renderHook(() => useSessionPostSchedule({
      sessionId: "studio-session", post,
    }))

    act(() => result.current.handleScheduledChange("shadow", { title: "Post published", kind: "published" }))

    expect(toast.success).not.toHaveBeenCalled()
  })
})
