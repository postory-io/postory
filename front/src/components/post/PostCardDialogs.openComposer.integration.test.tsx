/**
 * The composer a list card opens keeps its post while the list repaints under
 * it.
 *
 * On the calendar's List mode the composer is drawn inside the card
 * (`PostCardDialogs`). A client review change announced from the composer (a
 * link made, revoked or re-read), a publish batch or a delivery settling
 * replaces the list's post object; handed on as the composer's `initialPost`,
 * it re-ran the hydrate — the typed text and versions went back to the saved
 * post — and dropped the last save's `editVersion`, so Schedule on an edited,
 * approved draft saved once and then 409'd. Here the host does what the list
 * does: every review change and reload hands the card a new post object.
 */
import { vi } from "vitest"

// A full composer mount plus a user flow runs past the 5 s default.
vi.setConfig({ testTimeout: 30_000 })

vi.mock("@/services/scheduled-posts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/scheduled-posts")>()),
  listPostRows: vi.fn(async () => []),
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/components/PublishTaskProvider", () => ({
  usePublishTask: () => ({
    dispatchPublish: vi.fn(async () => true),
    dispatchBatch: vi.fn(async () => true),
    activeCount: 0,
    activeConnectionIdsByPost: {},
  }),
  PublishTaskProvider: ({ children }: { children: React.ReactNode }) => children,
  PUBLISH_BATCH_FINISHED_EVENT: "postory:publish-batch-finished",
}))

vi.mock("@/components/post/CustomizeDrawer", () => ({ CustomizeDrawer: () => null }))
vi.mock("@/components/calendar/cards/useCancelSchedule", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/calendar/cards/useCancelSchedule")>()),
  CancelScheduleDialog: () => null,
}))
vi.mock("@/components/post/ScheduleWarningDialogs", () => ({ ArchiveScheduleWarning: () => null, PostNowScheduleWarning: () => null }))
vi.mock("@/components/post/PostDestructiveWarnings", () => ({ DeletePostWarning: () => null }))

import { useCallback, useEffect, useState } from "react"
import { http, HttpResponse } from "msw"
import { describe, expect, it } from "vitest"
import { toast } from "sonner"

import { announceClientReview, useClientReviewChanged } from "@/lib/calendarFeedEvents"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import type { ClientReviewSummary } from "@/services/postReview"
import { makeThreadsConnector, makeXConnector } from "@/test/factories/connectors"
import { makePost } from "@/test/factories/posts"
import { backendPost, type WirePost } from "@/test/factories/backend"
import { api } from "@/test/msw/base"
import { captureRequests } from "@/test/msw/record"
import { server } from "@/test/msw/server"
import { renderWith } from "@/test/render/providers"
import { act, fireEvent, screen, waitFor, within, userEvent } from "@/test/render"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"

import { makeScheduledPost } from "@/test/factories/scheduling"
import type { ScheduledPost } from "@/types/scheduled-post"

import { PostCardDialogs } from "./PostCardDialogs"
import { ScheduleIndicator } from "./ScheduleIndicator"

// A publish batch finishing reloads the list (useDraftsFeed): every post a new object.
const LIST_RELOAD = "postory:publish-batch-finished"

/** The list card as `useDraftsFeed` feeds it: a review change or a reload is a new post object. */
function ListCard({ opened, connectors }: { opened: Post; connectors: ConnectorResponse[] }) {
  const [post, setPost] = useState(opened)
  const [isScheduleOpen, setIsScheduleOpen] = useState(true)
  useClientReviewChanged(useCallback(({ postId, review }) => {
    setPost((p) => (p.id === postId ? { ...p, clientReview: review ?? undefined } : p))
  }, []))
  useEffect(() => {
    const reload = () => setPost((p) => ({ ...p }))
    window.addEventListener(LIST_RELOAD, reload)
    return () => window.removeEventListener(LIST_RELOAD, reload)
  }, [])
  const actions: Partial<PostCardActions> = { activeSchedules: [], otherSchedules: [], confirmConnector: null, isScheduleOpen, setIsScheduleOpen }
  return (
    <>
      <span data-testid="card-review">{post.clientReview?.status ?? "none"}</span>
      <PostCardDialogs
        post={post}
        connectors={connectors}
        effectiveConnectionId={null}
        onPostChange={() => {}}
        actions={actions as PostCardActions}
        xLinkBlockOpen={false}
        setXLinkBlockOpen={() => {}}
        assistantCaller="calendar"
      />
    </>
  )
}

/** The same card's schedule chips: the composer opened from a row chip (`ScheduleIndicator`). */
function ChipCard({ opened, connectors, rows }: { opened: Post; connectors: ConnectorResponse[]; rows: ScheduledPost[] }) {
  const [post, setPost] = useState(opened)
  useEffect(() => {
    const reload = () => setPost((p) => ({ ...p }))
    window.addEventListener(LIST_RELOAD, reload)
    return () => window.removeEventListener(LIST_RELOAD, reload)
  }, [])
  return <ScheduleIndicator scheduledPosts={rows} onUpdated={() => {}} post={post} connectors={connectors} />
}

const open = (post: Post, connectors: ConnectorResponse[]) =>
  renderWith(<ListCard opened={post} connectors={connectors} />, { auth: true, referenceData: true })
const composer = () => screen.getByPlaceholderText("Write your post...")
const typeInto = (el: HTMLElement, value: string) => fireEvent.change(el, { target: { value } })
const versionTab = (name: RegExp) => screen.getByRole("tab", { name })
const setup = () => userEvent.setup({ delay: null })
const repaint = (review: ClientReviewSummary | null) => act(async () => {
  announceClientReview("p1", review)
  window.dispatchEvent(new Event(LIST_RELOAD))
})

function futureSlot(hoursOut: number) {
  const d = new Date(Date.now() + hoursOut * 3_600_000)
  d.setMinutes(0, 0, 0)
  const pad = (n: number) => String(n).padStart(2, "0")
  return { date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, time: `${pad(d.getHours())}:${pad(d.getMinutes())}` }
}

describe("a list repaint under an open composer", () => {
  it("keeps the typed text and each version; the card itself repaints", async () => {
    const user = setup()
    const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
    const bob = makeThreadsConnector({ id: "conn-b", platform_username: "bob" })
    const post = makePost({
      id: "p1", status: "draft", content: "saved shared", socialConnectionId: alice.id,
      perConnectionSettings: { [alice.id]: {}, [bob.id]: { contentOverride: "saved bob" } },
    })
    open(post, [alice, bob])
    await act(async () => {})

    const bobAvatar = screen.getByRole("button", { name: /^@bob · / })
    if (bobAvatar.getAttribute("aria-pressed") !== "true") await user.click(bobAvatar)
    await user.click(await screen.findByRole("tab", { name: /All channels/ }))
    typeInto(composer(), "shared TYPED-NOT-SAVED")
    await user.click(versionTab(/@bob/))
    expect(composer()).toHaveValue("saved bob")
    typeInto(composer(), "bob TYPED-NOT-SAVED")

    // Request approval → the composer announces the link; a delivery settles → the list reloads.
    await repaint({ status: "waiting", changed_since: false, decided_at: null })
    expect(screen.getByTestId("card-review")).toHaveTextContent("waiting")
    await repaint(null)
    expect(screen.getByTestId("card-review")).toHaveTextContent("none")

    expect(composer()).toHaveValue("bob TYPED-NOT-SAVED")
    await user.click(versionTab(/All channels/))
    expect(composer()).toHaveValue("shared TYPED-NOT-SAVED")
  })

  it("keeps the typed text in a composer opened from a schedule chip", async () => {
    const user = setup()
    const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
    const post = makePost({ id: "p1", status: "scheduled", content: "saved copy", socialConnectionId: alice.id })
    const row = makeScheduledPost({
      postId: "p1", socialConnectionId: alice.id, socialConnectionUsername: "alice",
      scheduledAt: new Date(Date.now() + 86_400_000).toISOString().replace(/\.\d{3}Z$/, "Z"),
    })
    renderWith(<ChipCard opened={post} connectors={[alice]} rows={[row]} />, { auth: true, referenceData: true })

    await user.click(screen.getByRole("button", { name: /Scheduled/ }))
    await act(async () => {})
    typeInto(composer(), "saved copy TYPED-NOT-SAVED")

    await act(async () => { window.dispatchEvent(new Event(LIST_RELOAD)) })

    expect(composer()).toHaveValue("saved copy TYPED-NOT-SAVED")
  })

  it("Schedule on an edited, approved draft saves once over the copy it opened, then over its own save, and schedules", async () => {
    const user = setup()
    const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })
    const approved = { status: "approved" as const, changed_since: false, decided_at: "2026-11-27T08:00:00Z" }
    const post = makePost({ id: "p1", status: "draft", content: "approved copy", socialConnectionId: alice.id, editVersion: "v1", clientReview: approved })

    // The server's copy: each save is refused unless it names the copy it edits.
    let current = "v1"
    let edited = false
    server.use(
      http.put(api("/api/posts/:id"), async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>
        if (body.expect_edit_version !== undefined && body.expect_edit_version !== current) {
          return HttpResponse.json({ detail: { code: "post_edit_conflict" } }, { status: 409 })
        }
        current = `v${Number(current.slice(1)) + 1}`
        edited = true
        return HttpResponse.json(backendPost({ ...body, id: "p1", edit_version: current } as Partial<WirePost>))
      }),
      http.get(api("/api/posts/:id/review-request"), () => HttpResponse.json({
        request: {
          status: "approved", changed_since: edited, decided_at: approved.decided_at, comments: [],
          created_at: "2026-11-27T07:00:00Z", expires_at: "2026-12-27T07:00:00Z", revoked_at: null, url: null,
        },
      })),
    )
    const requests = captureRequests()
    open(post, [alice])
    await act(async () => {})

    typeInto(composer(), "approved copy SECOND-VERSION")
    const slot = futureSlot(5)
    await user.click(screen.getByRole("button", { name: /^When: / }))
    const popover = await screen.findByTestId("composer-when-popover")
    typeInto(within(popover).getByLabelText("Date"), slot.date)
    typeInto(within(popover).getByLabelText("Time"), slot.time)
    await user.click(screen.getByRole("button", { name: "Schedule" }))

    // The save before the read went through; the read says the copy changed since.
    const confirm = await screen.findByTestId("client-review-confirm")
    expect(confirm).toHaveTextContent("Your edit is saved.")
    // The re-read is announced and the list reloads while the confirm is open.
    await repaint({ ...approved, changed_since: true })
    expect(composer()).toHaveValue("approved copy SECOND-VERSION")

    await user.click(screen.getByTestId("client-review-confirm-continue"))
    await waitFor(async () => expect(await requests.count("/api/v1/scheduled-posts/plans/p1")).toBe(1))

    const puts = (await requests.all()).filter((r) => r.method === "PUT" && r.path === "/api/posts/p1")
    const versions = puts.map((r) => (r.jsonBody as { expect_edit_version?: string }).expect_edit_version)
    // Each save names the copy before it: the opened one, then its own save's — never a 409.
    expect(versions[0]).toBe("v1")
    expect(versions.slice(1).every((v, i) => v === `v${i + 2}`)).toBe(true)
    expect(puts.every((r) => (r.jsonBody as { content: string }).content === "approved copy SECOND-VERSION")).toBe(true)
    expect(toast.error).not.toHaveBeenCalled()
  })
})
