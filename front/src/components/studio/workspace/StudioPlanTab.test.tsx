import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { IntlWrapper } from "@/test/render/providers"

import { listConnectors } from "@/services/connectors"
import { getPost } from "@/services/posts"
import { listScheduledPosts } from "@/services/scheduled-posts"
import { fetchSessionPlan, type SessionPlan, type SessionPlanItem } from "@/services/studioPlan"
import { makePost } from "@/test/factories/posts"
import { dayStartOf, weekStartOf } from "./planDates"
import { StudioPlanTab, type StudioPlanTabProps } from "./StudioPlanTab"

vi.mock("@/services/studioPlan", () => ({ fetchSessionPlan: vi.fn() }))
vi.mock("@/services/posts", () => ({ getPost: vi.fn(), updatePost: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({ listScheduledPosts: vi.fn(), updateScheduledPost: vi.fn(), updateDeliveryPlan: vi.fn() }))
vi.mock("@/services/connectors", () => ({ listConnectors: vi.fn() }))
vi.mock("@/components/post/CreatePostModal", () => ({
  CreatePostModal: (props: { open: boolean; initialPost?: { id: string }; initialActiveConnectionId?: string }) =>
    props.open ? <div data-testid="composer-edit">{`${props.initialPost?.id} ${props.initialActiveConnectionId}`}</div> : null,
}))
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())

const DAY = 24 * 60 * 60 * 1000

function planFrom(start: string, chatFirstAt: string | null): SessionPlan {
  return {
    start,
    end: new Date(new Date(start).getTime() + 7 * DAY).toISOString(),
    accounts: [{ id: "c1", platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null }],
    items: [],
    chatFirstAt,
    nextAt: null,
  }
}

/** The tab on this week, in Week, with every channel; a test names what differs. */
function planTab(props: Partial<StudioPlanTabProps>) {
  const weekStart = props.weekStart ?? weekStartOf(new Date())
  return (
    <IntlWrapper>
      <StudioPlanTab
        active sessionId="s1" weekStart={weekStart} onWeekStartChange={vi.fn()} view="week" onViewChange={vi.fn()}
        day={dayStartOf(new Date())} onDayChange={vi.fn()} channels={[]} onChannelsChange={vi.fn()} refreshKey={0} {...props}
      />
    </IntlWrapper>
  )
}

function renderTab(weekStart: string, followChatWeek: boolean, needsAccount = false) {
  const onWeekStartChange = vi.fn()
  render(planTab({ weekStart, onWeekStartChange, followChatWeek, needsAccount }))
  return onWeekStartChange
}

beforeEach(() => vi.clearAllMocks())

describe("the Plan tab's first week", () => {
  const thisWeek = weekStartOf(new Date())

  it.each([true, false])("shows the right next action when the plan has no selected accounts (needsAccount=%s)", async (needsAccount) => {
    vi.mocked(fetchSessionPlan).mockResolvedValue({ ...planFrom(thisWeek, null), accounts: [] })
    renderTab(thisWeek, false, needsAccount)
    const empty = await screen.findByTestId("studio-plan-no-accounts")
    if (needsAccount) {
      expect(screen.getByRole("link", { name: "Connect a channel to see its weekly plan." })).toHaveAttribute("href", "/settings/channels")
    } else {
      expect(empty).toHaveTextContent("Pick a channel in the composer")
      expect(empty.querySelector("a")).toBeNull()
    }
  })

  it("asks for the accounts picked in the composer, and again when the pick changes", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(planFrom(thisWeek, null))
    const tab = (ids: string[]) => planTab({ accountIds: ids, weekStart: thisWeek })
    const { rerender } = render(tab([]))
    await waitFor(() => expect(fetchSessionPlan).toHaveBeenCalledTimes(1))
    expect(vi.mocked(fetchSessionPlan).mock.calls[0][1].connectionIds).toBeUndefined()
    rerender(tab(["c1"]))
    await waitFor(() => expect(fetchSessionPlan).toHaveBeenCalledTimes(2))
    expect(vi.mocked(fetchSessionPlan).mock.calls[1][1].connectionIds).toEqual(["c1"])
  })

  it("opens on the week of the chat's first post when it is a later week", async () => {
    const first = new Date(new Date(thisWeek).getTime() + 9 * DAY + 10 * 60 * 60 * 1000).toISOString()
    vi.mocked(fetchSessionPlan).mockResolvedValue(planFrom(thisWeek, first))
    const onWeekStartChange = renderTab(thisWeek, true)
    await waitFor(() => expect(onWeekStartChange).toHaveBeenCalledExactlyOnceWith(weekStartOf(new Date(first))))
  })

  it.each([
    ["the chat's first post is this week", 2, true],
    ["a receipt or a calendar reply named the week", 9, false],
  ])("stays on the current week when %s", async (_case, days, follow) => {
    const first = new Date(new Date(thisWeek).getTime() + days * DAY).toISOString()
    vi.mocked(fetchSessionPlan).mockResolvedValue(planFrom(thisWeek, first))
    const onWeekStartChange = renderTab(thisWeek, follow)
    await waitFor(() => expect(screen.queryByText("Loading your plan…")).toBeNull())
    expect(onWeekStartChange).not.toHaveBeenCalled()
  })

  // Sunday night it showed the week ending, all empty, while a post went out Thursday.
  it("opens on the next post's week (any chat's) when this week has none left", async () => {
    const nextAt = new Date(new Date(thisWeek).getTime() + 10 * DAY).toISOString()
    vi.mocked(fetchSessionPlan).mockResolvedValue({ ...planFrom(thisWeek, null), nextAt })
    const onWeekStartChange = renderTab(thisWeek, true)
    await waitFor(() => expect(onWeekStartChange).toHaveBeenCalledExactlyOnceWith(weekStartOf(new Date(nextAt))))
  })

  it("stays on this week while a post is still ahead in it, whatever comes later", async () => {
    const nextAt = new Date(new Date(thisWeek).getTime() + 10 * DAY).toISOString()
    const ahead = new Date(Date.now() + 60 * 60 * 1000).toISOString()
    vi.mocked(fetchSessionPlan).mockResolvedValue({ ...planFrom(thisWeek, null), nextAt, items: [item({ at: ahead })] })
    const onWeekStartChange = renderTab(thisWeek, true)
    await waitFor(() => expect(screen.queryByText("Loading your plan…")).toBeNull())
    expect(onWeekStartChange).not.toHaveBeenCalled()
  })

  it("stays on the current week when the chat has no dated or scheduled post", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(planFrom(thisWeek, null))
    const onWeekStartChange = renderTab(thisWeek, true)
    await waitFor(() => expect(screen.queryByText("Loading your plan…")).toBeNull())
    expect(onWeekStartChange).not.toHaveBeenCalled()
  })
})

function item(overrides: Partial<SessionPlanItem>): SessionPlanItem {
  return {
    id: "i1", kind: "scheduled", accountId: "c1", at: new Date().toISOString(), text: "Hello",
    fromThisChat: false, postId: "p1", scheduledPostId: "sp1", status: "pending", ...overrides,
  }
}

function tab(weekStart: string, refreshKey = 0) {
  return planTab({ weekStart, refreshKey })
}

describe("the Plan tab's week and items", () => {
  const thisWeek = weekStartOf(new Date())
  const nextWeek = weekStartOf(new Date(Date.now() + 7 * DAY))

  it("never shows the last week's plan for a week that failed to load", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValueOnce({ ...planFrom(thisWeek, null), items: [item({})] })
    const { rerender } = render(tab(thisWeek))
    await screen.findByText("Hello")
    vi.mocked(fetchSessionPlan).mockRejectedValueOnce(new Error("offline"))
    rerender(tab(nextWeek))
    expect(await screen.findByTestId("studio-plan-error")).toBeInTheDocument()
    expect(screen.queryByTestId("studio-plan-week")).toBeNull()
    expect(screen.queryByText("Nothing planned")).toBeNull()
  })

  it("says a plan that never comes failed, never an endless Loading", async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(fetchSessionPlan).mockReturnValueOnce(new Promise(() => {}))
      render(tab(thisWeek))
      expect(screen.getByText(/Loading your plan/)).toBeInTheDocument()
      await act(async () => { vi.advanceTimersByTime(20_000) })
      expect(screen.getByTestId("studio-plan-error")).toBeInTheDocument()
      expect(vi.mocked(fetchSessionPlan).mock.calls.at(-1)?.[1]?.signal?.aborted).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it("keeps the week arrows on a week that failed to load, so the user can move off it", async () => {
    vi.mocked(fetchSessionPlan).mockRejectedValueOnce(new Error("offline"))
    const onWeekStartChange = renderTab(thisWeek, false)
    expect(await screen.findByTestId("studio-plan-error")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Next week" }))
    expect(onWeekStartChange).toHaveBeenCalledExactlyOnceWith(nextWeek)
    fireEvent.click(screen.getByRole("button", { name: "Previous week" }))
    expect(onWeekStartChange).toHaveBeenLastCalledWith(weekStartOf(new Date(new Date(thisWeek).getTime() - 7 * DAY + 12 * 60 * 60 * 1000)))
  })

  it("says a refresh failed while keeping the week it has", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValueOnce({ ...planFrom(thisWeek, null), items: [item({})] })
    const { rerender } = render(tab(thisWeek))
    await screen.findByText("Hello")
    vi.mocked(fetchSessionPlan).mockRejectedValueOnce(new Error("offline"))
    rerender(tab(thisWeek, 1))
    expect(await screen.findByTestId("studio-plan-refresh-error")).toHaveTextContent("Couldn't refresh your plan")
    expect(screen.getByText("Hello")).toBeInTheDocument()
    vi.mocked(fetchSessionPlan).mockResolvedValueOnce({ ...planFrom(thisWeek, null), items: [item({})] })
    fireEvent.click(screen.getByRole("button", { name: "Try again" }))
    await waitFor(() => expect(screen.queryByTestId("studio-plan-refresh-error")).toBeNull())
  })

  it("marks a failed or published delivery as such", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue({
      ...planFrom(thisWeek, null),
      items: [
        item({ id: "a", postId: "p-a", text: "queued one", status: "pending" }),
        item({ id: "b", postId: "p-b", text: "failed one", status: "failed" }),
        item({ id: "c", postId: "p-c", text: "out one", status: "published" }),
      ],
    })
    render(tab(thisWeek))
    const queued = (await screen.findByText("queued one")).closest("[data-plan-item]")!
    const failed = screen.getByText("failed one").closest("[data-plan-item]")!
    const out = screen.getByText("out one").closest("[data-plan-item]")!
    expect(within(queued as HTMLElement).getByRole("img", { name: /^Scheduled/ })).toBeInTheDocument()
    expect(within(failed as HTMLElement).getByRole("img", { name: /^Failed/ })).toBeInTheDocument()
    expect(within(out as HTMLElement).getByRole("img", { name: /^Published/ })).toBeInTheDocument()
  })

  it("opens a clicked item's post in the composer on its account", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue({ ...planFrom(thisWeek, null), items: [item({ accountId: "c1" })] })
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p1", socialConnectionId: "c1" }))
    vi.mocked(listScheduledPosts).mockResolvedValue({ scheduledPosts: [], total: 0 })
    vi.mocked(listConnectors).mockResolvedValue({ connectors: [] })
    render(tab(thisWeek))
    fireEvent.click((await screen.findByText("Hello")).closest("[data-plan-item]")!)
    expect(await screen.findByTestId("composer-edit")).toHaveTextContent("p1 c1")
    expect(listScheduledPosts).toHaveBeenCalledWith({ postId: "p1" })
  })
})

describe("the Plan tab's Day, Week and channels", () => {
  const thisWeek = weekStartOf(new Date())
  const today = dayStartOf(new Date())
  const tomorrow = new Date(new Date().getFullYear(), new Date().getMonth(), new Date().getDate() + 1)
  const second = { id: "c2", platform: "threads", platform_username: "me2", platform_display_name: null, platform_avatar_url: null }
  /** Both days in one range, whatever weekday the test runs on. */
  const range = (items: SessionPlanItem[]): SessionPlan => {
    const plan = planFrom(today, null)
    return { ...plan, accounts: [...plan.accounts, second], items }
  }
  const slot = (accountId: string, at: Date): SessionPlanItem =>
    item({ id: `slot:${accountId}`, kind: "slot", accountId, at: at.toISOString(), postId: undefined, scheduledPostId: null, status: null })
  const at = (hour: number) => new Date(tomorrow.getTime() + hour * 60 * 60 * 1000)
  const both = [
    item({ id: "x", accountId: "c1", at: at(9).toISOString() }),
    item({ id: "t", accountId: "c2", at: at(9).toISOString(), status: "failed" }),
    item({ id: "x2", accountId: "c1", postId: "p2", text: "Only X", at: at(12).toISOString(), fromThisChat: true }),
    slot("c1", at(15)), slot("c2", at(15)),
  ]

  it("shows one Day of the loaded week, with no second load", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(range(both))
    const stable = { weekStart: today, followChatWeek: true, onWeekStartChange: vi.fn(), onDayChange: vi.fn() }
    const { rerender } = render(planTab(stable))
    await screen.findByText("Only X")
    rerender(planTab({ ...stable, followChatWeek: false, view: "day", day: today }))
    expect(screen.getByText("Nothing planned")).toBeInTheDocument()
    rerender(planTab({ ...stable, followChatWeek: false, view: "day", day: tomorrow.toISOString() }))
    expect(screen.getByText("Only X")).toBeInTheDocument()
    expect(screen.getAllByTestId("studio-plan-strip-dot")).toHaveLength(1)
    expect(fetchSessionPlan).toHaveBeenCalledTimes(1)
  })

  it("draws a post's accounts as one card with its worst status, and one slot per time", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(range(both))
    render(planTab({ weekStart: today }))
    const card = (await screen.findByText("Hello")).closest("[data-plan-item]")!
    expect(screen.getAllByText("Hello")).toHaveLength(1)
    expect(within(card as HTMLElement).getByRole("img", { name: /^Failed/ })).toBeInTheDocument()
    expect(screen.getByRole("img", { name: "This chat" })).toBeInTheDocument()
    const slots = screen.getAllByTestId("calendar-free-slot")
    expect(slots).toHaveLength(1)
    // With nothing to do on a click, a slot is no control.
    expect(slots[0].tagName).toBe("DIV")
  })

  it("gives a clicked slot's time and the channels it is free on", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(range(both))
    const onPickSlot = vi.fn()
    render(planTab({ weekStart: today, onPickSlot }))
    fireEvent.click(await screen.findByTestId("calendar-free-slot"))
    expect(onPickSlot).toHaveBeenCalledExactlyOnceWith(at(15).toISOString(), ["c1", "c2"])
  })

  it("filters by channel, and has no filter with one", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(range(both))
    const onChannelsChange = vi.fn()
    const { rerender } = render(planTab({ weekStart: today, onChannelsChange }))
    fireEvent.click(await screen.findByRole("button", { name: "@me2" }))
    expect(onChannelsChange).toHaveBeenCalledExactlyOnceWith(["c2"])
    rerender(planTab({ weekStart: today, channels: ["c2"], onChannelsChange }))
    expect(screen.queryByText("Only X")).toBeNull()
    expect(screen.getByText("Hello")).toBeInTheDocument()
    expect(screen.queryByText("This chat")).toBeNull() // the name under the controls goes with them
    // Every channel picked is all of them.
    fireEvent.click(screen.getByRole("button", { name: "@me" }))
    expect(onChannelsChange).toHaveBeenLastCalledWith([])
  })

  it("has no channel filter with one channel", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue({ ...planFrom(thisWeek, null), items: [item({})] })
    render(planTab({}))
    await screen.findByText("Hello")
    expect(screen.queryByTestId("studio-plan-filter")).toBeNull()
  })

  it("moves by day in Day", async () => {
    vi.mocked(fetchSessionPlan).mockResolvedValue(range([]))
    const onDayChange = vi.fn()
    render(planTab({ weekStart: today, view: "day", day: today, onDayChange }))
    fireEvent.click(screen.getByRole("button", { name: "Next day" }))
    expect(onDayChange).toHaveBeenLastCalledWith(tomorrow.toISOString())
    expect(screen.getByRole("link", { name: "Open in Calendar" }))
      .toHaveAttribute("href", expect.stringMatching(/^\/calendar\?view=day&date=\d{4}-\d{2}-\d{2}$/))
    await screen.findByTestId("studio-plan-day")
  })
})
