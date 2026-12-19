/**
 * A saved Studio card's "Post to …" publishes its saved draft itself:
 * it published the card's shadow, a copy without the draft's part delays,
 * and the draft stayed a plain draft in Drafts — publishable a second time. Saved in
 * place first (the card's edits on it), then that draft's id goes to the publish; an
 * unsaved card still publishes its shadow. A card for several accounts stays on the
 * board after one account went out (its other tabs offer their own Queue).
 */
import { act, renderHook } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { makeXConnector } from "@/test/factories/connectors"
import { IntlWrapper } from "@/test/render/providers"
import type { SessionDetail, SessionPost } from "@/types/session"
import { createPostFromSession } from "@/services/posts"
import { deleteSessionPost, getSession } from "@/services/sessions"
import { useStudioPostActions } from "./useStudioPostActions"

const publish = vi.hoisted(() => ({ dispatch: vi.fn(async () => true) }))
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({ dispatchPublish: publish.dispatch, dispatchBatch: vi.fn(), activeCount: 0, activeConnectionIdsByPost: {} }),
}))
vi.mock("@/services/sessions", () => ({
  getSession: vi.fn(), deleteSessionPost: vi.fn(async () => ({})), restoreSessionPost: vi.fn(),
}))
vi.mock("@/services/posts", () => ({ createPostFromSession: vi.fn() }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const x = makeXConnector({ id: "conn-x", platform_username: "me" })
const card = {
  id: "p1", post: "Tea, brewed slowly.", parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: x.id, perConnectionSettings: {},
} as unknown as SessionPost

function session(post: SessionPost): SessionDetail {
  return { id: "sess-1", posts: [post], messages: [] } as unknown as SessionDetail
}

async function postTo(post: SessionPost) {
  vi.mocked(getSession).mockResolvedValue(session(post))
  const setSession = vi.fn()
  const { result } = renderHook(
    () => useStudioPostActions({ sessionId: "sess-1", session: session(post), setSession, connectors: [x] }),
    { wrapper: IntlWrapper },
  )
  await act(() => result.current.handlePostToSocial("p1", x.id, { text: post.post, parts: null }))
  return publish.dispatch.mock.calls.at(-1) as unknown as unknown[]
}

beforeEach(() => {
  publish.dispatch.mockClear()
  vi.mocked(createPostFromSession).mockReset()
  vi.mocked(deleteSessionPost).mockClear()
})

it("publishes a saved card's draft, saved in place first — never its shadow", async () => {
  vi.mocked(createPostFromSession).mockResolvedValue({ post: { id: "d1" } } as never)

  const call = await postTo({ ...card, savedDraftId: "d1" })

  expect(createPostFromSession).toHaveBeenCalledWith("sess-1", "p1")
  expect(call[0]).toBe("d1")
  expect(call[1]).toBe(x.id)
})

it("refuses when the saved draft is gone, and publishes nothing", async () => {
  vi.mocked(createPostFromSession).mockRejectedValue(new Error("409"))

  await postTo({ ...card, savedDraftId: "d1" })

  expect(publish.dispatch).not.toHaveBeenCalled()
})

it("publishes an unsaved card's shadow, as before", async () => {
  const call = await postTo(card)

  expect(createPostFromSession).not.toHaveBeenCalled()
  expect(call[0]).toBe("shadow-1")
})

it("keeps a card for several accounts on the board once one went out; a one-account card leaves", async () => {
  const several = { ...card, perConnectionSettings: { "conn-bsky": { target: true } } } as SessionPost
  const onSuccess = (await postTo(several))[7] as () => Promise<void>
  await act(() => onSuccess())
  expect(deleteSessionPost).not.toHaveBeenCalled()

  const single = (await postTo(card))[7] as () => Promise<void>
  await act(() => single())
  expect(deleteSessionPost).toHaveBeenCalledWith("sess-1", "p1", true)
})
