/**
 * A Studio card whose Publish now is still out — a delayed thread with part 1 live
 * and part 2 waiting — offers no Queue, Reschedule or posting action (
 * its footer Queue queued a second copy of the thread). The tab tracks
 * that publish (`activeConnectionIdsByPost`); after a reload the session's
 * placement reads `publishing` (`board_view._shadow_placements`).
 */
import { screen } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import type { SessionPost, SessionPostPlacingActions } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

const active = vi.hoisted(() => ({ byPost: {} as Record<string, string[]> }))
vi.mock("@/components/PublishTaskProvider", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/PublishTaskProvider")>()
  return {
    ...actual,
    usePublishTask: () => ({
      dispatchPublish: vi.fn(), dispatchBatch: vi.fn(), activeCount: 0, activeConnectionIdsByPost: active.byPost,
    }),
  }
})
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))

const x = makeXConnector({ id: "conn-x", platform_username: "me" })
const post = {
  id: "board-1", post: "Part one", parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: x.id, perConnectionSettings: {},
} as unknown as SessionPost

function renderCard(card: SessionPost = post) {
  const seen: SessionPostPlacingActions[] = []
  renderWith(<SessionPostCard
    post={card} sessionId="studio-session" connectors={[x]}
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
    renderPlacing={(actions) => { seen.push(actions); return actions.sending ? null : <button>Queue</button> }}
  />, { auth: true, referenceData: true })
  return seen
}

beforeEach(() => {
  active.byPost = {}
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

// The footer's Queue ▾ is the one placing control (it saves a draft and publishes now too);
// the header keeps Remove and a ⋮ with Edit & Schedule… only.
it("offers Queue and the posting actions while nothing is out", () => {
  const seen = renderCard()
  expect(seen.at(-1)?.sending).toBe(false)
  expect(screen.getByRole("button", { name: "Queue" })).toBeInTheDocument()
  // Open in editor and Delete are its top icons; the "⋯" only once there is more (a saved post's Duplicate).
  expect(screen.getByRole("button", { name: "Open in editor" })).toBeInTheDocument()
  expect(screen.queryByRole("button", { name: "More actions" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Post to @me" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Edit & Schedule" })).toBeNull()
})

it("hides Queue and the posting actions while this tab's Publish now of the card is out", () => {
  active.byPost = { "shadow-1": [x.id] }
  const seen = renderCard()
  expect(seen.at(-1)?.sending).toBe(true)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Post to @me" })).toBeNull()
  expect(screen.queryByRole("button", { name: "More actions" })).toBeNull()
})

// A saved card's "Post to …" now sends its saved draft, which this tab tracks under that draft's id.
it("hides them while this tab's Publish now of the card's saved draft is out", () => {
  active.byPost = { "draft-1": [x.id] }
  const seen = renderCard({ ...post, savedDraftId: "draft-1" })
  expect(seen.at(-1)?.sending).toBe(true)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Post to @me" })).toBeNull()
})

it("hides them when the session reads the card publishing (after a reload)", () => {
  const seen = renderCard({ ...post, placement: { state: "publishing", at: null, connectionIds: [x.id], postId: "shadow-1" } })
  expect(seen.at(-1)?.sending).toBe(true)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
})

// After a reload a thread that went out (2/2), or failed after part 1,
// offered Queue again — its click queued a second copy.
it("hides them when the session reads the card published", () => {
  const seen = renderCard({ ...post, placement: { state: "published", at: null, connectionIds: [x.id], postId: "shadow-1" } })
  expect(seen.at(-1)?.sending).toBe(true)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Post to @me" })).toBeNull()
})

it("hides them when the thread failed after part 1 (partial)", () => {
  const failed = { state: "failed" as const, at: null, connectionIds: [x.id], postId: "shadow-1" }
  const seen = renderCard({ ...post, placement: { ...failed, partial: true } })
  expect(seen.at(-1)?.sending).toBe(true)
  expect(screen.queryByRole("button", { name: "Queue" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Post to @me" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Edit & Schedule" })).toBeNull()
})

it("keeps them when a publish failed with nothing out", () => {
  const seen = renderCard({ ...post, placement: { state: "failed", at: null, connectionIds: [x.id], postId: "shadow-1" } })
  expect(seen.at(-1)?.sending).toBe(false)
  expect(screen.getByRole("button", { name: "Queue" })).toBeInTheDocument()
})
