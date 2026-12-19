/**
 * A Plan card moves whole: one write naming every delivery with
 * what the plan read, only to a slot free on all its channels; a mixed group, an
 * unread channel and a stale read write nothing.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { toast } from "sonner"
import analytics from "@/lib/analytics"
import { IntlWrapper } from "@/test/render/providers"

import { ApiError } from "@/services/api"
import { getAccountSlots } from "@/services/accountSlots"
import { updatePost } from "@/services/posts"
import { updateDeliveryPlan } from "@/services/scheduled-posts"
import { fetchSessionPlan, type SessionPlan, type SessionPlanItem } from "@/services/studioPlan"
import { useOptionalCalendarGate } from "@/contexts/CalendarGateContext"

import { dayStartOf } from "./planDates"
import { StudioPlanTab, type StudioPlanTabProps } from "./StudioPlanTab"

vi.mock("@/services/studioPlan", () => ({ fetchSessionPlan: vi.fn() }))
vi.mock("@/services/accountSlots", () => ({ getAccountSlots: vi.fn() }))
vi.mock("@/services/posts", () => ({ getPost: vi.fn(), updatePost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(), updateScheduledPost: vi.fn(), updateDeliveryPlan: vi.fn() }))
vi.mock("@/services/connectors", () => ({ listConnectors: vi.fn() }))
vi.mock("@/components/post/CreatePostModal", () => ({ CreatePostModal: () => null }))
vi.mock("@/contexts/CalendarGateContext", async (original) => ({
  ...(await original<typeof import("@/contexts/CalendarGateContext")>()), useOptionalCalendarGate: vi.fn(() => null),
}))
vi.mock("@/lib/analytics", () => ({ default: { capture: vi.fn() } }))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const TODAY = new Date()
const at = (day: number, hour: number) => new Date(TODAY.getFullYear(), TODAY.getMonth(), TODAY.getDate() + day, hour).toISOString()
const FROM = at(1, 9)
const TO = at(2, 15)
const account = (id: string, platform: string) => ({ id, platform, platform_username: id, platform_display_name: null, platform_avatar_url: null })

const row = (o: Partial<SessionPlanItem>): SessionPlanItem => ({
  id: "d-x", kind: "scheduled", accountId: "x", at: FROM, text: "Hello", postId: "p1", scheduledPostId: "d-x", status: "pending", ...o,
})
const slot = (accountId: string, time = TO): SessionPlanItem =>
  ({ id: `slot:${accountId}:${time}`, kind: "slot", accountId, at: time, scheduledPostId: null, status: null })
const plan = (items: SessionPlanItem[], o: Partial<SessionPlan> = {}): SessionPlan => ({
  start: dayStartOf(TODAY), end: at(8, 0), accounts: [account("x", "x")], items, groupItems: [], groupAccounts: [],
  chatFirstAt: null, nextAt: null, ...o,
})

const onChanged = vi.fn()
async function open(value: SessionPlan, props: Partial<StudioPlanTabProps> = {}) {
  vi.mocked(fetchSessionPlan).mockResolvedValue(value)
  const result = render(
    <IntlWrapper>
      <StudioPlanTab
        active sessionId="s1" weekStart={dayStartOf(TODAY)} onWeekStartChange={noop} view="week" onViewChange={noop}
        day={dayStartOf(TODAY)} onDayChange={noop} channels={[]} onChannelsChange={noop} refreshKey={0} onChanged={onChanged} {...props}
      />
    </IntlWrapper>,
  )
  await screen.findAllByText("Hello")
  return result
}
const noop = () => {}
const dataTransfer = { effectAllowed: "", dropEffect: "", setData: () => {}, getData: () => "" }
async function drag(slotIndex = 0): Promise<boolean> {
  const card = screen.getAllByText("Hello")[0].closest<HTMLElement>("[data-plan-item]")!
  const started = fireEvent.dragStart(card, { dataTransfer })
  if (!started) return false
  const target = screen.getAllByTestId("studio-plan-slot")[slotIndex]
  fireEvent.dragOver(target, { dataTransfer })
  await act(async () => { fireEvent.drop(target, { dataTransfer }) })
  return true
}
const said = () => [...vi.mocked(toast).mock.calls, ...vi.mocked(toast.error).mock.calls].map(([text]) => text)
const undoOf = () => (vi.mocked(toast.success).mock.calls.at(-1)![1] as { action?: { onClick: () => void } }).action

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(useOptionalCalendarGate).mockReturnValue(null)
  vi.mocked(getAccountSlots).mockResolvedValue({ free: [TO] } as never)
  vi.mocked(updateDeliveryPlan).mockResolvedValue({ scheduledPosts: [], removedIds: [] })
})

describe("a whole-group move", () => {
  const group = plan([row({}), slot("x")], {
    groupItems: [row({ id: "d-t", accountId: "t", scheduledPostId: "d-t", at: FROM.replace(".000Z", ".000400Z") })],
    groupAccounts: [account("t", "threads")],
  })

  it("names every delivery as it was read, the channel outside the chat too, and checks that channel's slots", async () => {
    await open(group)
    await drag()
    expect(getAccountSlots).toHaveBeenCalledExactlyOnceWith("t", { from: TO, to: new Date(new Date(TO).getTime() + 60_000).toISOString() })
    expect(updateDeliveryPlan).toHaveBeenCalledExactlyOnceWith("p1", {
      create: [], removeIds: [], keepApprovedCopy: true, expectWholeGroup: true,
      update: [
        { scheduledPostId: "d-x", scheduledAt: TO, expectStatus: "pending", expectScheduledAt: FROM },
        { scheduledPostId: "d-t", scheduledAt: TO, expectStatus: "pending", expectScheduledAt: FROM.replace(".000Z", ".000400Z") },
      ],
    })
    expect(analytics.capture).toHaveBeenCalledExactlyOnceWith("studio_plan_post_moved", { kind: "scheduled", channel_count: 2, undo: false })
    expect(onChanged).toHaveBeenCalled()
    expect(fetchSessionPlan).toHaveBeenCalledTimes(2)
  })

  it("undoes by the same guarded write, each row back to its own time", async () => {
    await open(group)
    await drag()
    vi.mocked(updateDeliveryPlan).mockClear()
    await act(async () => { undoOf()!.onClick() })
    expect(updateDeliveryPlan).toHaveBeenCalledExactlyOnceWith("p1", expect.objectContaining({
      expectWholeGroup: true,
      update: [
        { scheduledPostId: "d-x", scheduledAt: FROM, expectStatus: "pending", expectScheduledAt: TO },
        { scheduledPostId: "d-t", scheduledAt: FROM.replace(".000Z", ".000400Z"), expectStatus: "pending", expectScheduledAt: TO },
      ],
    }))
  })

  it("is refused when the slot is taken on a channel outside the chat, or that channel cannot be read", async () => {
    await open(group)
    vi.mocked(getAccountSlots).mockResolvedValueOnce({ free: [] } as never)
    await drag()
    expect(said()).toEqual(["That slot isn't free on all of this post's channels."])
    vi.mocked(getAccountSlots).mockRejectedValueOnce(new Error("offline"))
    await drag()
    expect(said().at(-1)).toBe("Couldn't check all of this post's channels. Try again.")
    expect(updateDeliveryPlan).not.toHaveBeenCalled()
  })

  it("is refused on an X-only slot for an X and Threads post of the chat", async () => {
    await open(plan([row({}), row({ id: "d-t", accountId: "t", scheduledPostId: "d-t" }), slot("x")], { accounts: [account("x", "x"), account("t", "threads")] }))
    await drag()
    expect(said()).toEqual(["That slot isn't free on all of this post's channels."])
    expect(updateDeliveryPlan).not.toHaveBeenCalled()
  })

  it("is refused, as the drag starts, for a mixed group", async () => {
    await open(plan([row({}), slot("x")], { groupItems: [row({ id: "d-t", accountId: "t", status: "published" })], groupAccounts: [account("t", "threads")] }))
    expect(await drag()).toBe(false)
    expect(said()[0]).toMatch(/^A post moves on all its channels at once/)
    expect(updateDeliveryPlan).not.toHaveBeenCalled()
  })

  it("is refused while the plan did not tell the post's other channels", async () => {
    await open(plan([row({}), slot("x")], { groupItems: undefined }))
    expect(await drag()).toBe(false)
    expect(said()).toEqual(["Couldn't check all of this post's channels. Try again."])
  })

  it.each(["delivery_changed", "post_changed"])("is refused when the server holds something else (%s): the plan is read again, nothing retried", async (code) => {
    await open(group)
    vi.mocked(updateDeliveryPlan).mockRejectedValueOnce(new ApiError(409, "changed", { body: { code } }))
    await drag()
    expect(said()).toEqual(["This post changed in the meantime. The plan is up to date now."])
    expect(updateDeliveryPlan).toHaveBeenCalledTimes(1)
    expect(fetchSessionPlan).toHaveBeenCalledTimes(2)
    expect(toast.success).not.toHaveBeenCalled()
  })

  it("says an Undo came too late", async () => {
    await open(group)
    await drag()
    vi.mocked(updateDeliveryPlan).mockRejectedValueOnce(new ApiError(409, "changed", { body: { code: "delivery_changed" } }))
    await act(async () => { undoOf()!.onClick() })
    expect(said()).toEqual(["Couldn't undo — the post changed"])
  })

  it("offers no Undo when it joins another card of the same post", async () => {
    await open(plan([row({}), row({ id: "d-t", accountId: "t", scheduledPostId: "d-t", at: TO }), slot("x")], { accounts: [account("x", "x"), account("t", "threads")] }))
    await drag()
    expect(updateDeliveryPlan).toHaveBeenCalledTimes(1)
    expect(undoOf()).toBeUndefined()
  })
})

it("moves a dated draft only while it is one, at the date read", async () => {
  await open(plan([row({ id: "draft:p1", kind: "draft", scheduledPostId: null, status: null }), slot("x")]))
  await drag()
  expect(updatePost).toHaveBeenCalledExactlyOnceWith("p1", { eventDate: TO, expectStatus: "draft", expectEventDate: FROM })
})

it("writes nothing on a locked calendar, nor opens", async () => {
  const blockWrite = vi.fn(() => true)
  vi.mocked(useOptionalCalendarGate).mockReturnValue({ blockWrite } as never)
  const onPickSlot = vi.fn()
  await open(plan([row({}), slot("x")]), { onPickSlot })
  await drag()
  fireEvent.click(screen.getByTestId("calendar-free-slot"))
  expect(blockWrite).toHaveBeenCalledTimes(2)
  expect(updateDeliveryPlan).not.toHaveBeenCalled()
  expect(onPickSlot).not.toHaveBeenCalled()
})

it("drags, opens and picks nothing in another user's chat", async () => {
  await open(plan([row({}), slot("x")]), { readOnly: true, onPickSlot: vi.fn() })
  expect(screen.getByText("Hello").closest("[data-plan-item]")).toHaveAttribute("draggable", "false")
  expect(screen.getByTestId("calendar-free-slot").tagName).toBe("DIV")
})

describe("a free slot's click", () => {
  const posts = [
    { id: "b1", n: 1, accountIds: ["x"] }, { id: "b2", n: 2, accountIds: ["x", "t"] }, { id: "b3", n: 3, accountIds: ["x"], blocked: "Pick a channel" },
  ]
  const openMenu = () => fireEvent.keyDown(screen.getByTestId("calendar-free-slot"), { key: "Enter" })

  it("offers the chat's untimed posts, those that cannot go there with the reason, and a new post", async () => {
    const onPickSlot = vi.fn()
    const onSchedulePost = vi.fn()
    await open(plan([row({}), slot("x")], { accounts: [account("x", "x"), account("t", "threads")] }), { onPickSlot, onSchedulePost, slotPosts: posts })
    openMenu()
    expect(screen.getByRole("menuitem", { name: /Schedule post 2 here/ })).toHaveAttribute("aria-disabled", "true")
    expect(within(screen.getByRole("menuitem", { name: /Schedule post 2 here/ })).getByText("Not free on @t")).toBeInTheDocument()
    expect(screen.getByRole("menuitem", { name: /Schedule post 3 here/ })).toHaveTextContent("Pick a channel")
    fireEvent.click(screen.getByRole("menuitem", { name: "Schedule post 1 here" }))
    expect(onSchedulePost).toHaveBeenCalledExactlyOnceWith("b1", TO)
    expect(onPickSlot).not.toHaveBeenCalled()
    openMenu()
    fireEvent.click(await screen.findByRole("menuitem", { name: "New post" }))
    expect(onPickSlot).toHaveBeenCalledExactlyOnceWith(TO, ["x"])
    expect(analytics.capture).toHaveBeenLastCalledWith("studio_plan_slot_clicked", { action: "new_post", channel_count: 1, posts_offered: 3 })
  })

  it("starts a new post at once when the chat has none", async () => {
    const onPickSlot = vi.fn()
    await open(plan([row({}), slot("x")]), { onPickSlot, onSchedulePost: vi.fn(), slotPosts: [] })
    fireEvent.click(screen.getByTestId("calendar-free-slot"))
    expect(onPickSlot).toHaveBeenCalledExactlyOnceWith(TO, ["x"])
  })
})

describe("what the list says", () => {
  it("names why there are no free slots, and the channels gone", async () => {
    await open(plan([row({})], { slotsOff: ["x"], disconnected: 1 }))
    expect(screen.getByTestId("studio-plan-notes")).toHaveTextContent("1 channel of this chat is no longer connected.")
    expect(screen.getByRole("link", { name: "Turn them on" })).toHaveAttribute("href", "/accounts/x#posting-slots")
  })

  it("says nothing of slots while one shown channel has them on", async () => {
    await open(plan([row({})], { slotsOff: ["x"], accounts: [account("x", "x"), account("t", "threads")] }))
    expect(screen.queryByTestId("studio-plan-notes")).toBeNull()
  })

  it("reads a post with only a file as Photo or Video, with its source and thumbnail", async () => {
    await open(plan([
      row({}),
      row({ id: "a", postId: "p2", text: "", media: [{ url: "https://cdn.test/1.jpg", mediaType: "image" }], createdVia: "chat" }),
      row({ id: "b", postId: "p3", text: "", media: [{ url: "https://cdn.test/1.mp4", mediaType: "video" }] }),
    ]))
    const photo = screen.getByText("Photo").closest<HTMLElement>("[data-plan-item]")!
    expect(within(photo).getByTestId("card-source-mark")).toHaveAttribute("data-source", "agent")
    expect(screen.getByText("Video")).toBeInTheDocument()
  })
})

describe("a receipt's item", () => {
  const boxed = (props: Partial<StudioPlanTabProps>) => (
    <IntlWrapper>
      <div role="tabpanel" data-testid="box">
        <StudioPlanTab
          active sessionId="s1" weekStart={dayStartOf(TODAY)} onWeekStartChange={noop} view="week" onViewChange={noop}
          day={dayStartOf(TODAY)} onDayChange={noop} channels={[]} onChannelsChange={noop} refreshKey={0} {...props}
        />
      </div>
    </IntlWrapper>
  )
  const rects = () => vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return { top: this.hasAttribute("data-plan-item") ? 500 : 0, height: 0 } as DOMRect
  })

  it("is scrolled to once its week is in, however late, and once only", async () => {
    const spy = rects()
    let land: (value: SessionPlan) => void = () => {}
    vi.mocked(fetchSessionPlan).mockReturnValueOnce(new Promise((resolve) => { land = resolve }))
    const { rerender } = render(boxed({ highlightedId: "d-x", revealKey: 1 }))
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 400)) })
    expect(screen.getByTestId("box").scrollTop).toBe(0)
    await act(async () => { land(plan([row({})])) })
    expect(screen.getByTestId("box").scrollTop).toBe(500)
    screen.getByTestId("box").scrollTop = 7
    vi.mocked(fetchSessionPlan).mockResolvedValue(plan([row({})]))
    rerender(boxed({ highlightedId: "d-x", revealKey: 1, refreshKey: 1 }))
    await waitFor(() => expect(fetchSessionPlan).toHaveBeenCalledTimes(2))
    expect(screen.getByTestId("box").scrollTop).toBe(7)
    spy.mockRestore()
  })

  it("waits for the reload its turn asked for, not the plan before it", async () => {
    const spy = rects()
    vi.mocked(fetchSessionPlan).mockResolvedValueOnce(plan([row({ id: "old" })]))
    const { rerender } = render(boxed({}))
    await screen.findByText("Hello")
    vi.mocked(fetchSessionPlan).mockResolvedValueOnce(plan([row({})]))
    rerender(boxed({ highlightedId: "d-x", revealKey: 1, refreshKey: 1 }))
    await waitFor(() => expect(screen.getByTestId("box").scrollTop).toBe(500))
    spy.mockRestore()
  })
})

it("reads the plan again as the window regains the focus", async () => {
  await open(plan([row({})]))
  fireEvent(window, new Event("focus"))
  await waitFor(() => expect(fetchSessionPlan).toHaveBeenCalledTimes(2), { timeout: 3000 })
})
