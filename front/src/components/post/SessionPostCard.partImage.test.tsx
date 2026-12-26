/**
 * An AI image drawn on a thread card's part 2 lands on part 1 until the editor's background save places
 * it, so the chat's image cards (which say where each image is) are read again once that save is done — the messages
 * alone, the open editor never rebuilt — and a read it overtook never brings the old place back.
 */
import { afterEach, beforeEach, expect, test, vi } from "vitest"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn(), getSession: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  createSessionShadow: vi.fn(),
  getPost: vi.fn(),
}))
vi.mock("@/services/media", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/media")>(),
  getPostMedia: vi.fn(async () => []),
}))
vi.mock("@/components/media/AiImageButton", () => ({
  AiImageButton: ({ onGenerated }: { onGenerated: (media: unknown, replacedId: string | null) => void }) => (
    <button type="button" onClick={() => onGenerated({
      id: "drawn", public_url: "https://cdn.test/d.jpg", media_type: "image", mime_type: "image/jpeg", file_size: 1,
      file_name: "ai-image.jpg", status: "uploaded", position: 0, uploaded_at: null, expires_at: null,
    }, null)}>Draw</button>
  ),
}))

import { getPost } from "@/services/posts"
import { getSession, updateSessionPost } from "@/services/sessions"
import { makeConnector } from "@/test/factories"
import { renderWith } from "@/test/render/providers"
import { act, screen, userEvent, waitFor, within } from "@/test/render"
import type { SessionDetail, SessionPost } from "@/types/session"

import { SessionPostCard } from "./SessionPostCard"
import type { SessionPostUpdateOptions } from "./useSessionPostSchedule"

const account = makeConnector({ id: "conn-x", platform: "x", platform_username: "studio" })
const card = {
  id: "post-one", post: "one", parts: ["one", "two"], isThread: true, model: null,
  dbPostId: "shadow-1", socialConnectionId: account.id, perConnectionSettings: {},
} as unknown as SessionPost
const read = (id: string) => ({ id } as unknown as SessionDetail)

const updates = () => vi.fn<(session: SessionDetail, options?: SessionPostUpdateOptions) => void>()

async function drawOnPart2(onPostUpdate: ReturnType<typeof updates>) {
  renderWith(
    <SessionPostCard post={card} sessionId="studio-session" connectors={[account]} onRegenerate={vi.fn()} onPostUpdate={onPostUpdate} />,
    { auth: true, referenceData: true },
  )
  await waitFor(() => expect(getPost).toHaveBeenCalledWith("shadow-1"))
  await userEvent.click(await screen.findByText("two"))
  const parts = await screen.findAllByTestId("thread-part")
  await userEvent.click(within(parts[1]).getByRole("button", { name: "Draw" }))
  return parts[1]
}

/** The editor's background save falls due: the clock is moved, never waited for. */
const autosave = () => act(async () => { await vi.advanceTimersByTimeAsync(1600) })

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.clearAllMocks()
  vi.mocked(getPost).mockImplementation(async (id: string) => ({
    id, content: "one", media: [], segments: [{ id: "seg-2", content: "two", media: [] }],
  }) as never)
})
afterEach(() => { vi.useRealTimers() })

test("the chat's image cards are read again once the background save put the image on its part", async () => {
  const order: string[] = []
  vi.mocked(updateSessionPost).mockImplementation(async () => { order.push("saved"); return read("put") })
  vi.mocked(getSession).mockImplementation(async () => { order.push("read"); return read(`get-${order.length}`) })
  const onPostUpdate = updates()
  const part = await drawOnPart2(onPostUpdate)

  await autosave()
  await waitFor(() => expect(order).toEqual(["read", "saved", "read"]))
  expect(vi.mocked(updateSessionPost).mock.calls[0][2].parts?.map((p) => p.mediaIds)).toEqual([[], ["drawn"]])
  await waitFor(() => expect(onPostUpdate).toHaveBeenLastCalledWith(read("get-3"), { messages: true, posts: false }))
  // The editor stays open as it was: nothing put the board's posts over it.
  expect(onPostUpdate.mock.calls.every(([, options]) => options?.posts === false)).toBe(true)
  expect(part).toBeInTheDocument()
})

test("a read asked before the save that answers after it changes nothing", async () => {
  let answerFirst: (session: SessionDetail) => void = () => {}
  vi.mocked(updateSessionPost).mockResolvedValue(read("put"))
  vi.mocked(getSession)
    .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve }))
    .mockResolvedValue(read("after-save"))
  const onPostUpdate = updates()
  await drawOnPart2(onPostUpdate)

  await autosave()
  await waitFor(() => expect(onPostUpdate).toHaveBeenCalledWith(read("after-save"), { messages: true, posts: false }))
  await act(async () => { answerFirst(read("before-save")) })
  expect(onPostUpdate.mock.calls.map(([session]) => session.id)).not.toContain("before-save")
})
