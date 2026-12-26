/**
 * The posts list's cards speak the calendar card's words:
 * a top line — who wrote the post, quiet (instead of the header's "via" chip),
 * the labels, the day and time and the status as a word —
 * and the accounts of a post on several as the calendar's stacked avatars with
 * their network badges (not a generic people glyph). The card is a preview
 * (#14): a click opens the composer; "Edit & Schedule" and one "⋯".
 */
import { describe, expect, test, vi } from "vitest"
import userEvent from "@testing-library/user-event"
import { toast } from "sonner"

import {
  failedScheduledPost,
  makePost,
  makeScheduledPost,
  makeThreadsConnector,
  makeXConnector,
  publishedScheduledPost,
} from "@/test/factories"
import { renderWithProviders, screen, waitFor, within } from "@/test/render"
import { PostCard } from "@/components/post/PostCard"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { listCardAccounts, listCardStatus, listCardStatusInput, listCardVocabulary, type ListTab } from "./listCardVocabulary"
import { hintOf } from "@/test/support/hint"
import { scheduleDeliveries, updateScheduledPost } from "@/services/scheduled-posts"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1", name: "Tester", avatar_url: null }, refreshUser: vi.fn() }),
}))
vi.mock("@/hooks/useReferenceData", () => ({ useReferenceData: () => ({ data: undefined }) }))
vi.mock("@/services/posts", () => ({
  getPost: vi.fn(),
  updatePost: vi.fn(),
  updatePostStatus: vi.fn(),
  unschedulePost: vi.fn(),
  deletePost: vi.fn(),
}))
vi.mock("@/services/scheduled-posts", () => ({
  cancelScheduledPost: vi.fn(),
  updateScheduledPost: vi.fn(async () => ({})),
  updateDeliveryPlan: vi.fn(async () => ({})),
  deleteScheduledPost: vi.fn(),
  scheduleDeliveries: vi.fn(async () => ({ scheduledPosts: [], paceWarnings: [] })),
}))
vi.mock("@/components/calendar/queueSlots", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/calendar/queueSlots")>()),
  nextFreeSlot: vi.fn(async () => null),
  useNextFreeSlots: () => ({}),
}))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
const bob = makeThreadsConnector({ id: "conn-b", platform_username: "bob" })
const connectors = [alice, bob]
const soon = () => new Date(Date.now() + 86_400_000).toISOString()

function Card({ post, rows, tab, roster = connectors }: { post: Post; rows?: ScheduledPost[]; tab: ListTab; roster?: ConnectorResponse[] }) {
  return (
    <PostCard
      post={post}
      currentStatus={tab === "published" ? post.status : tab}
      onPostChange={() => {}}
      connectors={roster}
      scheduledPosts={rows}
      vocabulary={listCardVocabulary(post, rows, roster, tab)}
    />
  )
}

const row = (o: Partial<ScheduledPost>) =>
  makeScheduledPost({ postId: "p1", scheduledAt: soon(), socialConnectionId: alice.id, socialConnectionPlatform: "x", socialConnectionUsername: "alice", ...o })

describe("a posts-list card in the calendar's words", () => {
  test("an AI app's draft reads Draft as a word and names the app, quietly, and the header drops its via chip", () => {
    const post = makePost({ id: "p1", status: "draft", createdVia: "mcp", mcpClientKind: "ai_app", mcpClientLabel: "Claude" })
    renderWithProviders(<Card post={post} tab="draft" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "draft")
    expect(screen.getByTestId("card-status-pill")).toHaveTextContent(/^Draft$/)
    expect(screen.getByTestId("card-source-chip")).toHaveAttribute("data-source", "ai_app")
    expect(screen.getByTestId("card-source-chip")).toHaveTextContent(/^Claude$/)
    expect(screen.queryByText(/^via /i)).toBeNull()
  })

  test("a post the user wrote reads its status and names no source: no You pill", () => {
    renderWithProviders(<Card post={makePost({ id: "p1", status: "draft" })} tab="draft" />)
    expect(screen.getByTestId("card-status-pill")).toHaveAttribute("data-status", "draft")
    expect(screen.queryByTestId("card-source-chip")).toBeNull()
  })

  test("a tagged post shows its labels as dots, named on hover", () => {
    const labels = [{ id: "l1", name: "Launch", color: "run" }, { id: "l2", name: "Q3", color: "spot" }]
    renderWithProviders(<Card post={makePost({ id: "p1", status: "draft", labels })} tab="draft" />)
    expect(hintOf(screen.getByTestId("list-card-labels"))).toBe("Launch, Q3")
  })

  test("a post on two accounts shows both avatars with their network badges, and no network logos repeated up top", () => {
    const post = makePost({ id: "p1", status: "scheduled", socialConnectionId: alice.id })
    const rows = [row({ id: "r1" }), row({ id: "r2", socialConnectionId: bob.id, socialConnectionPlatform: "threads", socialConnectionUsername: "bob" })]
    const { container } = renderWithProviders(<Card post={post} rows={rows} tab="scheduled" />)
    const stack = screen.getByTestId("card-avatars")
    expect(hintOf(stack)).toContain("alice")
    expect(hintOf(stack)).toContain("bob")
    expect(Array.from(container.querySelectorAll("[data-testid='card-avatars'] [data-platform]")).map((b) => b.getAttribute("data-platform"))).toEqual(["x", "threads"])
    expect(screen.getByTestId("list-card-top").querySelector("[data-testid='card-networks']")).toBeNull()
  })

  test("a Publish now copy deleted from its platform reads Deleted, as the calendar tile does", () => {
    const copy = {
      kind: "direct" as const, id: "t1", socialConnectionId: alice.id, platform: "x", username: "alice", avatarUrl: null,
      publishedAt: new Date().toISOString(), platformPostUrl: null, createdVia: "chat", publishedPartCount: 1, clientKind: null, clientLabel: null,
    }
    const live = makePost({ id: "p1", status: "archived", publishedDeliveries: [copy] })
    const { unmount } = renderWithProviders(<Card post={live} tab="published" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "published")
    unmount()
    // A comment added to it since still waits: published all the same, and the card says when it goes.
    const commented = makePost({ id: "p1", status: "archived", publishedDeliveries: [
      { ...copy, nextPart: { published: 1, parts: 2, at: new Date(Date.now() + 29 * 60_000).toISOString() } }] })
    const second = renderWithProviders(<Card post={commented} tab="published" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "published")
    expect(screen.getByTestId("card-status-pill")).toHaveTextContent("Published")
    expect(screen.getByTestId("list-card-time")).toHaveTextContent("comment in 29 min")
    second.unmount()
    const gone = makePost({ id: "p1", status: "archived", publishedDeliveries: [{ ...copy, platformDeleted: true }] })
    renderWithProviders(<Card post={gone} tab="published" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "deleted")
  })

  test("a post on one account keeps the card's own avatar", () => {
    const post = makePost({ id: "p1", status: "scheduled", socialConnectionId: alice.id })
    renderWithProviders(<Card post={post} rows={[row({ id: "r1" })]} tab="scheduled" />)
    expect(screen.queryByTestId("card-avatars")).toBeNull()
  })

  test("the Scheduled tab's status is the worst delivery's, with its day and time", () => {
    const post = makePost({ id: "p1", status: "scheduled", socialConnectionId: alice.id })
    const rows = [row({ id: "r1" }), failedScheduledPost(undefined, { id: "r2", postId: "p1", socialConnectionId: bob.id, socialConnectionPlatform: "threads" })]
    renderWithProviders(<Card post={post} rows={rows} tab="scheduled" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "failed")
    expect(screen.getByTestId("list-card-time")).not.toBeEmptyDOMElement()
    expect(screen.getAllByTestId("card-status-pill")).toHaveLength(1)
    expect(screen.getByTestId("card-status-pill")).toHaveTextContent(/^Failed$/)
    expect(screen.getByTestId("card-status-pill").getAttribute("aria-label")).toMatch(/^Failed · /)
  })

  test("a Drafts card reads Draft whatever deliveries it lists", () => {
    const post = makePost({ id: "p1", status: "draft" })
    renderWithProviders(<Card post={post} rows={[row({ id: "r1" })]} tab="draft" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "draft")
    expect(screen.queryByTestId("list-card-time")).toBeNull()
  })

  test("an Archive card that never went out reads Archived, not Draft", () => {
    const post = makePost({ id: "p1", status: "archived" })
    renderWithProviders(<Card post={post} rows={[]} tab="archived" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "archived")
    expect(screen.getByTestId("card-status-pill")).toHaveTextContent(/^Archived$/)
    expect(screen.queryByTestId("list-card-time")).toBeNull()
  })

  test("an Archive card whose deliveries went out still reads their status", () => {
    const post = makePost({ id: "p1", status: "archived", socialConnectionId: alice.id })
    renderWithProviders(<Card post={post} rows={[publishedScheduledPost({ id: "r1", postId: "p1", socialConnectionId: alice.id })]} tab="archived" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "published")
  })

  test("a Publish now post on the Published tab reads Published at when it went out, not Draft", () => {
    const post = makePost({
      id: "p1",
      status: "scheduled",
      publishedDeliveries: [
        { kind: "direct", id: "d1", socialConnectionId: alice.id, platform: "x", username: "alice", avatarUrl: null, publishedAt: "2026-07-15T09:30:00Z", platformPostUrl: null, createdVia: null, clientKind: null, clientLabel: null },
      ],
    })
    renderWithProviders(<Card post={post} rows={[]} tab="published" />)
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "published")
    expect(screen.getByTestId("list-card-time")).toHaveTextContent(/Jul 15/)
  })
})

describe("the list card is a preview, with the chat card's actions", () => {
  test("a draft edits nothing in place; its quick buttons in order, Queue its one primary, no Edit & Schedule", () => {
    const post = makePost({ id: "p1", status: "draft", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Hello" })
    renderWithProviders(<Card post={post} tab="draft" />)
    expect(screen.queryByRole("textbox")).toBeNull()
    const quick = [...screen.getByTestId("post-card-quick-bar").querySelectorAll("[data-quick]")].map((el) => el.getAttribute("data-quick"))
    expect(quick).toEqual(["media", "recreate", "format", "copy", "add_part"])
    expect(screen.getByTestId("post-card-add-part")).toHaveAccessibleName("Add post to thread")
    expect(screen.getByTestId("post-card-primary")).toHaveTextContent("Queue")
    expect(screen.queryByTestId("post-card-edit")).toBeNull()
    expect(screen.getByTestId("list-card-top")).toHaveAttribute("data-status", "draft")
  })

  // Open in editor and the remove are icons at the card's top; the "⋯" only for the rest.
  test("a draft: Open in editor and Move to Archive as top icons, Publish now, Open in chat, Duplicate and Copy link in its menu", async () => {
    const user = userEvent.setup()
    const post = makePost({ id: "p1", status: "draft", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Hello" })
    renderWithProviders(<Card post={post} tab="draft" />)
    expect(screen.getByTestId("post-card-top-open")).toHaveAccessibleName("Open in editor")
    expect(screen.getByTestId("post-card-top-archive")).toHaveAccessibleName("Move to Archive")
    await user.click(screen.getByTestId("post-card-menu"))
    const rows = [...screen.getByTestId("post-card-menu-content").querySelectorAll("[data-testid^=post-card-menu-]")].map((el) => el.getAttribute("data-testid"))
    expect(rows).toEqual(["post-card-menu-publish_now", "post-card-menu-open_in_chat", "post-card-menu-duplicate", "post-card-menu-copy_link"])
    // Copy and Customize are quick buttons now, Ghost only on Threads.
    expect(screen.queryByTestId("post-card-menu-ghost")).toBeNull()
  })

  test("in the Archive: Delete permanently a top icon, Back to Draft in the menu; no primary", async () => {
    const user = userEvent.setup()
    renderWithProviders(<Card post={makePost({ id: "p1", status: "archived" })} rows={[]} tab="archived" />)
    expect(screen.queryByTestId("post-card-primary")).toBeNull()
    expect(screen.getByTestId("post-card-top-delete_permanently")).toHaveAccessibleName("Delete permanently")
    expect(screen.queryByTestId("post-card-top-archive")).toBeNull()
    await user.click(screen.getByTestId("post-card-menu"))
    expect(screen.getByTestId("post-card-menu-restore")).toHaveTextContent("Back to Draft")
    expect(screen.queryByTestId("post-card-menu-delete_permanently")).toBeNull()
  })

  test("a scheduled post: Reschedule its primary, Move to Drafts in its menu, Archive on top", async () => {
    const user = userEvent.setup()
    const post = makePost({ id: "p1", status: "scheduled", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Hello" })
    renderWithProviders(<Card post={post} rows={[row({ postId: "p1", socialConnectionId: alice.id, status: "pending", scheduledAt: soon() })]} tab="scheduled" />)
    expect(screen.getByTestId("post-card-primary")).toHaveTextContent("Reschedule")
    expect(screen.getByTestId("post-card-top-archive")).toBeInTheDocument()
    await user.click(screen.getByTestId("post-card-menu"))
    expect(screen.getByTestId("post-card-menu-to_drafts")).toBeInTheDocument()
    expect(screen.queryByTestId("post-card-menu-archive")).toBeNull()
  })
})

describe("the list card's primary acts in place", () => {
  test("Reschedule opens the calendar's quick time pick; Move retimes the pending row, its approved copy kept", async () => {
    const user = userEvent.setup()
    const at = soon()
    const post = makePost({ id: "p1", status: "scheduled", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Hello" })
    renderWithProviders(<Card post={post} rows={[row({ id: "r1", postId: "p1", status: "pending", scheduledAt: at })]} tab="scheduled" />)
    await user.click(screen.getByTestId("queue-main"))
    expect(await screen.findByTestId("quick-reschedule")).toBeInTheDocument()
    expect(screen.queryByTestId("composer-modal")).toBeNull()
    const time = screen.getByTestId("quick-reschedule-time")
    await user.clear(time)
    await user.type(time, "23:45")
    await user.click(screen.getByTestId("quick-reschedule-submit"))
    expect(updateScheduledPost).toHaveBeenCalledWith("r1", expect.objectContaining({
      keepApprovedCopy: true, expectStatus: "pending", expectScheduledAt: at,
    }))
  })

  test("Queue checks each X account's own main post: a link the X version moved to a reply passes", async () => {
    const user = userEvent.setup()
    vi.mocked(scheduleDeliveries).mockClear()
    const post = makePost({
      id: "p1", status: "draft", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Read at example.com",
      perConnectionSettings: { [alice.id]: { partsOverride: ["Read today", "example.com"] } } as Post["perConnectionSettings"],
    })
    renderWithProviders(<Card post={post} tab="draft" />)
    await user.click(screen.getByTestId("queue-main"))
    expect(scheduleDeliveries).toHaveBeenCalledWith("p1", [{ socialConnectionId: alice.id, when: "next_slot" }], "manual", "auto")
    expect(screen.queryByText("This link costs extra on X")).toBeNull()
  })

  // A root link is priced, not refused: Queue asks for the X link fee first.
  test("Queue refuses up front, as the composer's Queue, when a channel is paused over the plan's slots", async () => {
    const user = userEvent.setup()
    vi.mocked(scheduleDeliveries).mockClear()
    const error = vi.spyOn(toast, "error").mockImplementation(() => "t")
    const paused = makeThreadsConnector({ id: "conn-b", platform_username: "bob", suspended: true })
    const post = makePost({
      id: "p1", status: "draft", socialConnectionId: alice.id, socialConnectionPlatform: "x", content: "Hello",
      perConnectionSettings: { [paused.id]: { target: true } } as Post["perConnectionSettings"],
    })
    renderWithProviders(<Card post={post} tab="draft" roster={[alice, paused]} />)
    await user.click(screen.getByTestId("queue-main"))
    expect(error).toHaveBeenCalledWith(
      "This channel is paused: it is past the ones you have included. Get more channels to bring it back, or disconnect another one.",
      expect.objectContaining({ description: "Threads @bob", action: expect.objectContaining({ label: "Manage channels" }) }),
    )
    expect(scheduleDeliveries).not.toHaveBeenCalled()
    error.mockRestore()
  })

  test("…and when a channel needs reconnecting, with Reconnect now", async () => {
    const user = userEvent.setup()
    vi.mocked(scheduleDeliveries).mockClear()
    const error = vi.spyOn(toast, "error").mockImplementation(() => "t")
    const dead = makeXConnector({ id: "conn-a", platform_username: "alice", token_status: "expired" })
    const post = makePost({ id: "p1", status: "draft", socialConnectionId: dead.id, socialConnectionPlatform: "x", content: "Hello" })
    renderWithProviders(<Card post={post} tab="draft" roster={[dead, bob]} />)
    await user.click(screen.getByTestId("queue-main"))
    expect(error).toHaveBeenCalledWith(
      "Reconnect every selected channel before scheduling.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Reconnect now" }) }),
    )
    expect(scheduleDeliveries).not.toHaveBeenCalled()
    error.mockRestore()
  })
})

describe("listCardAccounts", () => {
  test("reads the deliveries, then what went out, one per account", () => {
    const post = makePost({
      id: "p1",
      publishedDeliveries: [
        { kind: "direct", id: "d1", socialConnectionId: bob.id, platform: "threads", username: "bob", avatarUrl: null, publishedAt: soon(), platformPostUrl: null, createdVia: null, clientKind: null, clientLabel: null },
      ],
    })
    const accounts = listCardAccounts(post, [row({ id: "r1" }), publishedScheduledPost({ id: "r2", postId: "p1", socialConnectionId: alice.id })], connectors)
    expect(accounts.map((a) => a.socialConnectionUsername)).toEqual(["alice", "bob"])
  })

  test("a draft for several accounts reads its targets", () => {
    const post = makePost({
      id: "p1",
      status: "draft",
      socialConnectionId: alice.id,
      perConnectionSettings: { [bob.id]: { target: true } } as Post["perConnectionSettings"],
    })
    expect(listCardAccounts(post, undefined, connectors).map((a) => a.socialConnectionPlatform)).toEqual(["x", "threads"])
  })
})

describe("a failure the account got later", () => {
  const superseded = failedScheduledPost(undefined, { id: "sp-old", status: "superseded", socialConnectionId: "conn-a" })

  test("reads as the delivery that went out, not failed", () => {
    const later = publishedScheduledPost({ id: "sp-new", socialConnectionId: "conn-a" })
    expect(listCardStatus([superseded, later], null, new Date()).kind).toBe("published")
  })

  test("reads the moment it went out, not its plan (review CALENDAR-03)", () => {
    const early = publishedScheduledPost({ scheduledAt: "2026-07-20T15:00:00Z", publishedAt: "2026-07-12T09:05:00Z" })
    expect(listCardStatus([early], null, new Date()).at).toEqual(new Date("2026-07-12T09:05:00Z"))
    expect(listCardStatus([{ ...early, status: "failed" }], null, new Date()).at).toEqual(new Date("2026-07-20T15:00:00Z"))
  })

  test("after a Publish now reads Published at that moment", () => {
    const at = new Date(Date.now() - 60_000).toISOString()
    expect(listCardStatus([superseded], at, new Date())).toEqual({ kind: "published", at: new Date(at) })
  })

  test("a live failure on the account still reads failed", () => {
    const failed = failedScheduledPost()
    const other = publishedScheduledPost({ socialConnectionId: "conn-b" })
    expect(listCardStatus([failed, other], null, new Date()).kind).toBe("failed")
  })
})

describe("a failed Publish now on the Failed tab", () => {
  const failedAt = new Date(Date.now() - 3_600_000).toISOString()
  const missed = {
    id: "task-1", socialConnectionId: bob.id, platform: "threads", username: "bob", displayName: null, avatarUrl: null,
    failedAt, failureCode: "client_error", mediaReason: null, publishedPartCount: 0,
  }

  test("a post its other accounts got reads Failed, on the account it missed, as a record", () => {
    const post = makePost({ id: "p1", status: "archived", deliveredConnectionIds: [alice.id], failedDeliveries: [missed] })
    const input = listCardStatusInput(post, [], "scheduled")
    expect(listCardStatus(input.rows, input.publishedAt, new Date(), input.archived)).toEqual({
      kind: "failed", at: new Date(failedAt), failureCode: "client_error",
    })
    expect(listCardAccounts(post, [], connectors).map((a) => a.socialConnectionUsername)).toEqual(["bob"])
    // It went out: no Back to Draft, no schedule Retry (its strip retries it).
    expect(listCardVocabulary(post, [], connectors, "scheduled").phase).toBe("published")
  })

  test("a draft none of whose accounts got it reads Failed and stays a draft to act on", () => {
    const post = makePost({ id: "p2", status: "draft", failedDeliveries: [missed] })
    const input = listCardStatusInput(post, [], "scheduled")
    expect(listCardStatus(input.rows, input.publishedAt, new Date(), input.archived).kind).toBe("failed")
    expect(listCardVocabulary(post, [], connectors, "scheduled").phase).toBe("draft")
  })

  test("on another tab a post carries none and reads as before", () => {
    const post = makePost({ id: "p3", status: "draft" })
    const input = listCardStatusInput(post, [], "scheduled")
    expect(listCardStatus(input.rows, input.publishedAt, new Date(), input.archived).kind).toBe("draft")
  })
})

describe("a repeating post", () => {
  const series = [
    row({ id: "r1", repeatInterval: "1w", repeatUntil: "2026-12-30T10:00:00Z" }),
    row({ id: "r2", socialConnectionId: bob.id, repeatInterval: "1w", repeatUntil: "2026-12-30T10:00:00Z" }),
  ]

  const strip = (post: Parameters<typeof listCardVocabulary>[0], rows: Parameters<typeof listCardVocabulary>[1]) => {
    const { topStrip } = listCardVocabulary(post, rows, connectors, "scheduled")
    return <>{typeof topStrip === "function" ? topStrip({ ghost: false }) : topStrip}</>
  }

  test("its card says so once, however many accounts it goes to", () => {
    renderWithProviders(strip(makePost({ id: "p1", status: "scheduled" }), series))
    expect(screen.getAllByTestId("repeat-note")).toHaveLength(1)
    expect(screen.getByTestId("repeat-note")).toHaveTextContent("Repeats weekly · until Dec 30")
  })

  test("a copy the series made carries no repeat of its own", () => {
    renderWithProviders(strip(makePost({ id: "p2", status: "scheduled", createdVia: "repeat" }), [row({ id: "r3" })]))
    expect(screen.queryByTestId("repeat-note")).toBeNull()
  })
})
