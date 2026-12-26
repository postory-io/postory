import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { userEvent } from "@/test/render"
import { renderWith } from "@/test/render/providers"
import { makePost, makePostSegment } from "@/test/factories/posts"
import { makeXConnector } from "@/test/factories/connectors"
import { getPost } from "@/services/posts"
import { updateSessionPost } from "@/services/sessions"
import type { SessionDetail, SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/sessions", () => ({ updateSessionPost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))
vi.mock("@/services/posts", async (original) => ({ ...await original<typeof import("@/services/posts")>(), getPost: vi.fn() }))
vi.mock("@/services/media", async (original) => ({ ...await original<typeof import("@/services/media")>(), getPostMedia: vi.fn(async () => []) }))

const account = makeXConnector({ id: "x1", platform_username: "writer" })
const card = { id: "card", post: "Root", parts: ["Root", "Reply"], partDelays: [null, 600], isThread: true,
  dbPostId: "shadow", socialConnectionId: account.id, perConnectionSettings: {}, } as SessionPost

/** The editor's autosave falls due: the clock is moved, never waited for. */
const autosave = () => act(async () => { await vi.advanceTimersByTimeAsync(1600) })

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.clearAllMocks()
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow", content: "Root", isThread: true,
    segments: [makePostSegment({ id: "part-2", content: "Reply", delaySeconds: 600 })] }))
  vi.mocked(updateSessionPost).mockResolvedValue({} as SessionDetail)
})
afterEach(() => { vi.useRealTimers() })

it("hydrates the existing clock, keeps root clock-free, and persists preset/custom/clear", async () => {
  renderWith(<SessionPostCard post={card} sessionId="chat" connectors={[account]} />, { auth: true, referenceData: true })
  await waitFor(() => expect(getPost).toHaveBeenCalledWith("shadow"))
  await userEvent.click(screen.getByText("Reply"))
  const clock = await screen.findByRole("button", { name: "Wait before part 2: 10 min" })
  const parts = screen.getAllByTestId("thread-part")
  expect(within(parts[0]).queryByTestId("part-delay-trigger")).not.toBeInTheDocument()
  await userEvent.click(clock)
  for (const seconds of [60, 300, 900, 3600]) expect(screen.getByTestId(`part-delay-preset-${seconds}`)).toBeInTheDocument()
  await userEvent.click(screen.getByTestId("part-delay-preset-300"))
  await autosave()
  expect(updateSessionPost).toHaveBeenCalledWith("chat", "card", { parts: [
    { content: "Root", mediaIds: [] }, { id: "part-2", content: "Reply", mediaIds: [], delaySeconds: 300 },
  ] })
  await userEvent.click(screen.getByRole("button", { name: "Wait before part 2: 5 min" }))
  fireEvent.change(screen.getByTestId("part-delay-custom"), { target: { value: "7" } })
  await userEvent.click(screen.getByRole("button", { name: "Set" }))
  expect(screen.getByRole("button", { name: "Wait before part 2: 7 min" })).toBeInTheDocument()
  await userEvent.click(screen.getByRole("button", { name: "Wait before part 2: 7 min" }))
  await userEvent.click(screen.getByTestId("part-delay-clear"))
  await autosave()
  expect(updateSessionPost).toHaveBeenLastCalledWith("chat", "card", { parts: [
    { content: "Root", mediaIds: [] }, { id: "part-2", content: "Reply", mediaIds: [], delaySeconds: null },
  ] })
})

it("prefers current session timing over a stale hydration response", async () => {
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow", content: "Root", isThread: true,
    segments: [makePostSegment({ id: "part-2", content: "Reply", delaySeconds: 300 })] }))
  renderWith(<SessionPostCard post={card} sessionId="chat" connectors={[account]} />, { auth: true, referenceData: true })
  await waitFor(() => expect(getPost).toHaveBeenCalled())
  await userEvent.click(screen.getByText("Reply"))
  expect(await screen.findByRole("button", { name: "Wait before part 2: 10 min" })).toBeInTheDocument()
})

it("keeps a wait selected before a new part has text", async () => {
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow", content: "Root" }))
  renderWith(<SessionPostCard post={{ ...card, parts: null, partDelays: null, isThread: false }} sessionId="chat" connectors={[account]} onRegenerate={vi.fn()} />, { auth: true, referenceData: true })
  await userEvent.click(await screen.findByTestId("post-card-add-part"))
  await userEvent.click(await screen.findByRole("button", { name: "Wait before part 2" }))
  await userEvent.click(screen.getByTestId("part-delay-preset-300"))
  expect(screen.getByPlaceholderText("Add part 2...")).toHaveValue("")
  fireEvent.change(screen.getByPlaceholderText("Add part 2..."), { target: { value: "New reply" } })
  await autosave()
  expect(updateSessionPost).toHaveBeenLastCalledWith("chat", "card", { parts: [
    { content: "Root", mediaIds: [] }, { content: "New reply", mediaIds: [], delaySeconds: 300 },
  ] })
})

it("moves and removes waits with their own parts", async () => {
  vi.mocked(getPost).mockResolvedValue(makePost({ id: "shadow", content: "Root", isThread: true,
    segments: [makePostSegment({ id: "part-2", content: "Reply", delaySeconds: 600 }),
      makePostSegment({ id: "part-3", content: "Third", delaySeconds: 900 })] }))
  renderWith(<SessionPostCard post={{ ...card, parts: ["Root", "Reply", "Third"], partDelays: [null, 600, 900] }} sessionId="chat" connectors={[account]} />, { auth: true, referenceData: true })
  await waitFor(() => expect(getPost).toHaveBeenCalled())
  await userEvent.click(screen.getByText("Reply"))
  await userEvent.click(await screen.findByRole("button", { name: "Move part 3 up" }))
  expect(screen.getByRole("button", { name: "Wait before part 2: 15 min" })).toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Wait before part 3: 10 min" })).toBeInTheDocument()
  await userEvent.click(screen.getByRole("button", { name: "Remove part 2" }))
  await userEvent.click(screen.getByTestId("part-remove-confirm-button"))
  await autosave()
  expect(updateSessionPost).toHaveBeenLastCalledWith("chat", "card", { parts: [
    { content: "Root", mediaIds: [] }, { id: "part-2", content: "Reply", mediaIds: [], delaySeconds: 600 },
  ] })
})
