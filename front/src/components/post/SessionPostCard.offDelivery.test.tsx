/**
 * "Make it shorter and only for X": the edit gives X its own one-part version and
 * the setup op cancels Threads' delivery. Its cancelled row no longer puts Threads on the card: a one-account
 * card showing X's own text, never "Shared text goes to Threads" over the shared text.
 */
import { screen, waitFor } from "@testing-library/react"
import { beforeEach, expect, it, vi } from "vitest"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { renderWith } from "@/test/render/providers"
import type { SessionPost } from "@/types/session"
import { SessionPostCard } from "./SessionPostCard"

const rows = vi.hoisted(() => ({ list: [] as Array<Record<string, unknown>> }))
vi.mock("@/services/posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/posts")>(),
  getPost: vi.fn(async () => { throw new Error("not needed") }),
}))
vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/services/scheduled-posts")>(),
  listScheduledPosts: vi.fn(async () => ({ scheduledPosts: rows.list })),
}))

const x = makeXConnector({ id: "conn-x", platform_username: "me" })
const threads = makeThreadsConnector({ id: "conn-th", platform_username: "me.th" })
const AT = "2026-12-06T09:30:00Z"
const row = (id: string, socialConnectionId: string, status: string) => ({
  id, postId: "draft-1", socialConnectionId, scheduledAt: AT, status, userId: "u1",
})
const post = {
  id: "board-1", post: "We ship small every day. One change, one check, one deploy. It keeps the risk tiny.",
  parts: null, isThread: false, model: null, savedDraftId: "draft-1", socialConnectionId: x.id,
  perConnectionSettings: { [x.id]: { partsOverride: ["We ship small every day."] } },
  placement: { state: "scheduled", at: AT, connectionIds: [x.id], postId: "draft-1" },
} as unknown as SessionPost

beforeEach(() => {
  const css = (globalThis as unknown as { CSS?: { supports?: () => boolean } }).CSS ?? {}
  css.supports ??= () => false
  ;(globalThis as { CSS?: unknown }).CSS = css
})

it("a cancelled delivery's account leaves the card: one account, showing its own one-part text", async () => {
  rows.list = [row("r-x", x.id, "pending"), row("r-th", threads.id, "cancelled")]
  renderWith(<SessionPostCard
    post={post} sessionId="studio-session" connectors={[x, threads]}
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />, { auth: true, referenceData: true })

  await waitFor(() => expect(screen.queryByText(/It keeps the risk tiny/)).toBeNull())
  expect(screen.getByText("We ship small every day.")).toBeInTheDocument()
  expect(screen.queryByText(/Shared text goes to/)).toBeNull()
})

it("a pending delivery on a second account still keeps it on the card", async () => {
  rows.list = [row("r-x", x.id, "pending"), row("r-th", threads.id, "pending")]
  renderWith(<SessionPostCard
    post={post} sessionId="studio-session" connectors={[x, threads]}
    onPostToSocial={vi.fn(async () => {})} onRegenerate={vi.fn()}
  />, { auth: true, referenceData: true })

  expect(await screen.findByText(/Shared text goes to Threads/)).toBeInTheDocument()
})
