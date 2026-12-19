/**
 * A Studio card on no account — "Write a post for Threads" when the user has two
 * Threads accounts — never borrows the chat's X account: QA saw
 * the chat's @handle with its X badge and X's "+ Community" on it; its header says "No account".
 */
import { screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { makeBlueskyConnector, makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { cancelledScheduledPost, makeScheduledPost } from "@/test/factories/scheduling"
import { listScheduledPosts } from "@/services/scheduled-posts"
import userEvent from "@testing-library/user-event"
import { renderWith } from "@/test/render/providers"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(async () => ({ scheduledPosts: [] })) }))

const x = makeXConnector({ id: "conn-x", platform_username: "chat_x_handle" })
const post = {
  id: "board-1", post: "Written for Threads", parts: null, isThread: false, model: null,
  dbPostId: "shadow-1", socialConnectionId: null, perConnectionSettings: {}, contentPlatform: "threads",
} as unknown as SessionPost

function renderCard(card: SessionPost, connectors = [x]) {
  renderWith(<SessionPostCard
    post={card} sessionId="studio-session" connectors={connectors} boundConnectionId={x.id} platform="x"
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />, { auth: true, referenceData: true })
}

beforeEach(() => {
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("shows the chat's X account and its X settings on a card that has no account of its own", () => {
  renderCard(post)
  expect(screen.getAllByText(/chat_x_handle/).length).toBeGreaterThan(0)
  // A Community lives in the card's settings strip, not its header.
  expect(screen.getByTestId("network-settings-panel")).toHaveAttribute("data-platform", "x")
  expect(screen.queryByText("+ Community")).toBeNull()
})

it("shows neither on a card left on no account", () => {
  renderCard({ ...post, accountsCleared: true })
  expect(screen.queryAllByText(/chat_x_handle/)).toHaveLength(0)
  expect(screen.queryByTestId("network-settings-panel")).toBeNull()
  expect(screen.getAllByText("No channel").length).toBeGreaterThan(0)
})

// The server writes each post's main account out (a post written for Bluesky in a chat
// whose main account moved stays on Bluesky); the card shows and places on it, its versions beside it.
it("keeps a post with network versions on the main account the server wrote out", async () => {
  const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "own_bsky_handle" })
  const threads = makeThreadsConnector({ id: "conn-threads", platform_username: "threads_handle" })
  const renderPlacing = vi.fn(() => null)
  renderWith(<SessionPostCard
    post={{ ...post, socialConnectionId: bsky.id, contentPlatform: "bluesky", perConnectionSettings: { [threads.id]: { target: true, contentOverride: "Threads version" } } } as unknown as SessionPost}
    sessionId="studio-session" connectors={[x, bsky, threads]} boundConnectionId={x.id} platform="x"
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()} renderPlacing={renderPlacing}
  />, { auth: true, referenceData: true })
  expect(screen.queryAllByText(/chat_x_handle/)).toHaveLength(0)
  // Its main tab (after All) is the Bluesky account; the Threads version is a tab beside it.
  const tabs = screen.getAllByRole("tab")
  expect(tabs.map((tab) => tab.getAttribute("aria-label"))).toEqual(["All channels", "@own_bsky_handle version, draft", "@threads_handle version, draft"])
  await userEvent.click(tabs[1])
  expect(renderPlacing).toHaveBeenLastCalledWith(expect.objectContaining({ accountId: bsky.id }))
})

// Every post owns its accounts, so no card is marked apart.
it("shows no own-accounts mark", () => {
  renderCard({ ...post, socialConnectionId: x.id })
  expect(screen.queryByTestId("session-post-own-accounts")).toBeNull()
})

it("shows the account pinned on the post, not the chat's", () => {
  const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "own_bsky_handle" })
  renderCard({ ...post, socialConnectionId: bsky.id, contentPlatform: "bluesky" }, [x, bsky])
  expect(screen.getAllByText(/own_bsky_handle/).length).toBeGreaterThan(0)
  expect(screen.queryAllByText(/chat_x_handle/)).toHaveLength(0)
})

// A card on no account (three X accounts, a chat on another network) scheduled or published by
// naming one: its header read "No channel" and its Queue placed on the first X account, not the placed one.
it("names the account a card on no account was placed on, and places there", () => {
  const first = makeXConnector({ id: "conn-x1", platform_username: "first_x_handle" })
  const named = makeXConnector({ id: "conn-x2", platform_username: "named_x_handle" })
  const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "chat_bsky_handle" })
  const renderPlacing = vi.fn(() => null)
  for (const placement of [
    { state: "scheduled", at: "2026-11-27T09:00:00Z", connectionIds: [named.id], postId: "draft-1" },
    { state: "published", at: "2026-11-24T00:23:00Z", connectionIds: [named.id], postId: "draft-1" },
  ] as const) {
    renderPlacing.mockClear()
    const { unmount } = renderWith(<SessionPostCard
      post={{ ...post, contentPlatform: "x", accountsCleared: true, savedDraftId: "draft-1", placement } as unknown as SessionPost}
      sessionId="studio-session" connectors={[bsky, first, named]} boundConnectionId={bsky.id} platform="bluesky"
      onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()} renderPlacing={renderPlacing}
    />, { auth: true, referenceData: true })
    expect(screen.getAllByText(/named_x_handle/).length).toBeGreaterThan(0)
    expect(screen.queryAllByText(/first_x_handle/)).toHaveLength(0)
    expect(screen.queryAllByText("No channel")).toHaveLength(0)
    // The card's whole placement, never the first X account's (none: "not placed", a Queue).
    expect(renderPlacing).toHaveBeenCalledWith(expect.objectContaining({ accountId: null }))
    unmount()
  }
})

it("keeps a card on no account that nobody placed on no account", () => {
  const first = makeXConnector({ id: "conn-x1", platform_username: "first_x_handle" })
  const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "chat_bsky_handle" })
  renderCard({ ...post, contentPlatform: "x", accountsCleared: true,
    placement: { state: "draft_saved", at: null, connectionIds: [], postId: "draft-1" } } as unknown as SessionPost, [bsky, first])
  expect(screen.getAllByText("No channel").length).toBeGreaterThan(0)
  expect(screen.queryAllByText(/first_x_handle/)).toHaveLength(0)
})

// (qa): Cancel on the receipt left the cancelled delivery's account in the header until a reload —
// the card's delivery rows were read only when its draft changed, not when its placement did.
it("reads its deliveries again when its placement goes back to a draft", async () => {
  const named = makeXConnector({ id: "conn-x2", platform_username: "named_x_handle" })
  const bsky = makeBlueskyConnector({ id: "conn-bsky", platform_username: "chat_bsky_handle" })
  const rows = vi.mocked(listScheduledPosts)
  const row = { postId: "draft-1", socialConnectionId: named.id, scheduledAt: "2026-11-27T09:00:00Z" }
  rows.mockResolvedValue({ scheduledPosts: [makeScheduledPost({ ...row, status: "pending" })] } as never)
  const card = (placement: object) => <SessionPostCard
    post={{ ...post, contentPlatform: "x", accountsCleared: true, savedDraftId: "draft-1", placement } as unknown as SessionPost}
    sessionId="studio-session" connectors={[bsky, named]} boundConnectionId={bsky.id} platform="bluesky"
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />
  const { rerender } = renderWith(card({ state: "scheduled", at: row.scheduledAt, connectionIds: [named.id], postId: "draft-1" }),
    { auth: true, referenceData: true })
  await waitFor(() => expect(rows).toHaveBeenCalled())
  expect(screen.getAllByText(/named_x_handle/).length).toBeGreaterThan(0)

  rows.mockResolvedValue({ scheduledPosts: [cancelledScheduledPost(row)] } as never)
  rerender(card({ state: "draft_saved", at: null, connectionIds: [], postId: "draft-1" }))
  await waitFor(() => expect(screen.getAllByText("No channel").length).toBeGreaterThan(0))
  expect(screen.queryAllByText(/named_x_handle/)).toHaveLength(0)
  rows.mockResolvedValue({ scheduledPosts: [] } as never)
})
