/**
 * The Calendar page's list mode (the Drafts page until): its
 * row (All · Drafts · Scheduled · Published, Cards | Compact), the Scheduled
 * count and the rows behind the cards.
 *
 * The badge used to be counted from the first page of every delivery row the
 * user had ever had (oldest first), so a user with a long published history saw
 * "1" next to a list that said "Nothing scheduled" — and the cards on that list
 * had no rows at all, which is what silenced their chips and warnings. Both now
 * come from queries scoped to what is on screen.
 *
 * The status tabs (and the badge on them) and the archived view's Remove All
 * live in the top bar, so the page renders inside the bar's shell here.
 */
import type { ReactNode } from "react"
import { toast } from "sonner"
import { beforeEach, describe, expect, test, vi } from "vitest"

import { makePost, makeXConnector } from "@/test/factories"
import { act, renderHook, renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render"
import { setSearchParams } from "@/test/setup"
import { deleteAllPostsByStatus, getPost, listPosts, unschedulePost, updatePostStatus } from "@/services/posts"
import { listConnectors } from "@/services/connectors"
import { getScheduledCounts, listPostRows, listRowsForPosts } from "@/services/scheduled-posts"
import type { Post } from "@/types/post"
import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext"
import { TopBarProvider } from "@/components/layout/topbar/TopBarContext"
import { TopBarFrame } from "@/components/layout/topbar/TopBarFrame"
import { STORAGE_KEYS } from "@/lib/storageKeys"
import { announceClientReview } from "@/lib/calendarFeedEvents"

import { deferred } from "@/test/support/deferred"
import { appendPage, useDraftsFeed } from "./useDraftsFeed"
import { useDraftFilters } from "./useDraftFilters"

import CalendarPage from "../../page"

/** The account filter both modes share. */
const FILTER_KEY = STORAGE_KEYS.calendarSelectedConnection

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock())
vi.mock("@/services/posts", () => ({
  listPosts: vi.fn(),
  getPost: vi.fn(),
  deleteAllPostsByStatus: vi.fn(),
  duplicatePost: vi.fn(),
  unschedulePost: vi.fn(),
  updatePostStatus: vi.fn(),
}))
vi.mock("@/services/connectors", () => ({ listConnectors: vi.fn() }))
vi.mock("@/services/scheduled-posts", () => ({
  listRowsForPosts: vi.fn(),
  listPostRows: vi.fn(),
  getScheduledCounts: vi.fn(),
}))
vi.mock("@/components/post/PostCard", () => ({
  PostCard: ({ post }: { post: Post }) => <div data-testid={`card-${post.id}`} />,
}))
vi.mock("@/components/post/CreatePostModal", () => ({ CreatePostModal: () => null }))
// The calendar mode has its own tests; here only where it mounts.
vi.mock("../CalendarBoard", () => ({ CalendarBoard: () => <div data-testid="calendar-board" /> }))
// The bar's shared items fetch (onboarding status, timers); not what is tested here.
vi.mock("@/components/layout/topbar/TopBarNotices", () => ({ TopBarNotices: () => null }))
vi.mock("@/components/onboarding/OnboardingPopover", () => ({ OnboardingPopover: () => null }))
vi.mock("@/components/layout/NotificationBell", () => ({ NotificationBell: () => null }))
vi.mock("@/components/i18n/LanguageSwitcher", () => ({ LanguageSwitcher: () => null }))
// The real control applies on a 180ms deferred close; the stub is the range the
// user picked, so a test can prove what the fetch does with it.
vi.mock("@/components/post/PostsDateFilter", () => ({
  PostsDateFilter: ({
    onChange,
  }: {
    onChange: (from: string | null, to: string | null) => void
  }) => (
    <button data-testid="date-stub" onClick={() => onChange("2026-08-01", "2026-08-02")}>
      pick dates
    </button>
  ),
}))

const alice = makeXConnector({ id: "conn-a", platform_username: "alice" })

type CountKey = "pending" | "publishing" | "reminded" | "failed" | "posts" | "waitingPosts" | "failedPosts"
const counts = (o: Partial<Record<CountKey, number>> = {}) => ({
  pending: 0,
  publishing: 0,
  reminded: 0,
  failed: 0,
  posts: 0,
  waitingPosts: 0,
  failedPosts: 0,
  ...o,
})

function stub({
  posts = [makePost({ id: "p1" })],
  hasMore = false,
  scheduledCounts = counts(),
}: {
  posts?: Post[]
  hasMore?: boolean
  scheduledCounts?: ReturnType<typeof counts>
} = {}) {
  vi.mocked(listConnectors).mockResolvedValue({ connectors: [alice] })
  vi.mocked(listPosts).mockResolvedValue({ posts, nextCursor: hasMore ? "cur" : null, hasMore })
  vi.mocked(listRowsForPosts).mockResolvedValue([])
  vi.mocked(listPostRows).mockResolvedValue([])
  vi.mocked(getScheduledCounts).mockResolvedValue(scheduledCounts)
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <MobileSidebarProvider toggleMobile={() => {}}>
      <TopBarProvider>
        <TopBarFrame />
        {children}
      </TopBarProvider>
    </MobileSidebarProvider>
  )
}

const renderPage = () => renderWithProviders(<Shell><CalendarPage /></Shell>)

const listAt = (params: Record<string, string> = {}) => setSearchParams({ view: "list", ...params })
beforeEach(() => listAt())

const badge = () => screen.queryByTestId("posts-status-count-scheduled")
const failedBadge = () => screen.queryByTestId("posts-status-count-failed")
const openStatus = () => userEvent.click(screen.getByTestId("posts-status-filter"))
const pickStatus = async (value: string) => {
  await openStatus()
  await userEvent.click(screen.getByTestId(`posts-status-option-${value}`))
}

describe("the Scheduled badge", () => {
  test("counts posts, not their deliveries (one post to three channels said 3)", async () => {
    stub({ scheduledCounts: counts({ pending: 2, publishing: 1, reminded: 5, posts: 1, waitingPosts: 1 }) })
    renderPage()
    await openStatus()
    await waitFor(() => expect(badge()).toHaveTextContent("1"))
    expect(badge()).not.toHaveAttribute("data-alarm")
  })

  test("a failed delivery is counted under Failed, red, never under Scheduled", async () => {
    stub({ scheduledCounts: counts({ pending: 1, failed: 2, posts: 2, waitingPosts: 1, failedPosts: 1 }) })
    renderPage()
    // Closed, the trigger carries Failed's red count, as the calendar's does.
    await waitFor(() => expect(screen.getByTestId("posts-status-alarm")).toHaveTextContent("1"))
    await openStatus()
    expect(badge()).toHaveTextContent("1")
    expect(badge()).not.toHaveAttribute("data-alarm")
    expect(failedBadge()).toHaveTextContent("1")
    expect(failedBadge()).toHaveAttribute("data-alarm", "true")
  })

  test("nothing queued shows no badge at all", async () => {
    stub()
    renderPage()
    await waitFor(() => expect(listPosts).toHaveBeenCalled())
    await openStatus()
    expect(badge()).toBeNull()
  })

  test("stays global with an account filter on — /counts and the list filter different accounts", async () => {
    // /counts filters the DELIVERY row's account, the list filters the POST's
    // primary account. Scoping the badge to the filter made them disagree for
    // a post owned by @alice delivered to @bob, which is the original symptom
    // through a different door. One honest global number instead.
    localStorage.setItem(FILTER_KEY, alice.id)
    stub({ scheduledCounts: counts({ pending: 1 }) })
    renderPage()
    await waitFor(() => expect(getScheduledCounts).toHaveBeenCalled())
    for (const call of vi.mocked(getScheduledCounts).mock.calls) {
      expect(call[0]).toBeUndefined()
    }
  })
})

describe("delivery rows", () => {
  test("are fetched for exactly the posts on the page", async () => {
    stub({ posts: [makePost({ id: "p1" }), makePost({ id: "p2" })] })
    renderPage()
    await waitFor(() =>
      expect(listRowsForPosts).toHaveBeenCalledWith(["p1", "p2"]),
    )
  })
})

describe("the Scheduled tab", () => {
  test("pages like the others instead of loading one capped batch", async () => {
    listAt({ status: "scheduled" })
    stub({ posts: [makePost({ id: "p1", status: "scheduled" })], hasMore: true })
    renderPage()
    await waitFor(() => expect(screen.getByTestId("card-p1")).toBeInTheDocument())
    expect(vi.mocked(listPosts).mock.calls[0][1]).toBe(50)
  })

  test("asks for deliveries still to go out, and has the search and the date range", async () => {
    listAt({ status: "scheduled" })
    stub({ posts: [makePost({ id: "p1", status: "scheduled" })] })
    renderPage()
    await waitFor(() => expect(listPosts).toHaveBeenCalled())
    expect(vi.mocked(listPosts).mock.calls[0][8]).toBe("waiting")
    await userEvent.click(screen.getAllByTestId("date-stub")[0])
    await waitFor(() => expect(vi.mocked(listPosts).mock.calls.at(-1)?.[5]).toBeTruthy())
  })

  test("Failed asks for the failed deliveries", async () => {
    listAt({ status: "failed" })
    stub({ posts: [makePost({ id: "p1", status: "scheduled" })] })
    renderPage()
    await waitFor(() => expect(listPosts).toHaveBeenCalled())
    expect(vi.mocked(listPosts).mock.calls[0].slice(0, 1)).toEqual(["scheduled"])
    expect(vi.mocked(listPosts).mock.calls[0][8]).toBe("failed")
  })
})

describe("an empty list with the account filter on", () => {
  test("offers a clear that also drops the account filter", async () => {
    localStorage.setItem(FILTER_KEY, alice.id)
    stub({ posts: [], scheduledCounts: counts({ pending: 1 }) })
    // A user's only channel is no filter (`useCalendarPageState`): it takes two to hide a post.
    const bob = makeXConnector({ id: "conn-b", platform_username: "bob" })
    vi.mocked(listConnectors).mockResolvedValue({ connectors: [alice, bob] })
    renderPage()

    const clear = await screen.findByRole("button", { name: "Clear filters" })
    await userEvent.click(clear)

    expect(localStorage.getItem(FILTER_KEY)).toBeNull()
    // and the list is re-read without the connection filter
    await waitFor(() =>
      expect(vi.mocked(listPosts).mock.calls.at(-1)?.[3]).toBeUndefined(),
    )
  })
})

describe("the date range and the Scheduled tab", () => {
  test("a range picked on All stays on entering Scheduled, where its control shows too", async () => {
    stub({ posts: [makePost({ id: "p1" })] })
    renderPage()
    await waitFor(() => expect(listPosts).toHaveBeenCalled())

    await userEvent.click(screen.getAllByTestId("date-stub")[0])
    await waitFor(() => {
      // Local-day → UTC instant, so assert only that a range was sent.
      const last = vi.mocked(listPosts).mock.calls.at(-1)!
      expect(last[5]).toBeTruthy()
      expect(last[6]).toBeTruthy()
    })

    // The same toolbar on every tab: the range shows on Scheduled and filters it.
    vi.mocked(listPosts).mockClear()
    await pickStatus("scheduled")
    await waitFor(() => expect(listPosts).toHaveBeenCalled())
    for (const call of vi.mocked(listPosts).mock.calls) {
      expect(call[5]).toBeTruthy()
      expect(call[6]).toBeTruthy()
    }
    expect(screen.getAllByTestId("date-stub").length).toBeGreaterThan(0)
  })
})

describe("the archived view", () => {
  test("offers Remove All in the top bar, which opens the confirmation", async () => {
    listAt({ status: "archived" })
    stub({ posts: [makePost({ id: "p1", status: "archived" })] })
    renderPage()
    await userEvent.click(await screen.findByRole("button", { name: "Remove All" }))
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("Remove All Archived Posts")
  })

  // Remove All deletes the whole Archive for good: never beside a list that shows only a part of it.
  test.each([
    ["a search", { q: "idea 1" }, false],
    ["a tag", { labels: "11111111-1111-4111-8111-111111111111" }, false],
    ["a channel", {}, true],
  ] as const)("offers no Remove All with %s on", async (_name, params, channel) => {
    listAt({ status: "archived", ...params })
    stub({ posts: [makePost({ id: "p1", status: "archived" })], hasMore: true })
    if (channel) {
      localStorage.setItem(FILTER_KEY, alice.id)
      vi.mocked(listConnectors).mockResolvedValue({ connectors: [alice, makeXConnector({ id: "conn-b", platform_username: "bob" })] })
    }
    renderPage()
    await screen.findByTestId("card-p1")
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove All" })).toBeNull())
  })

  test("a date range takes Remove All away, and clearing it brings it back once the whole Archive is read", async () => {
    listAt({ status: "archived" })
    stub({ posts: [makePost({ id: "p1", status: "archived" })] })
    renderPage()
    await screen.findByRole("button", { name: "Remove All" })
    vi.mocked(listPosts).mockResolvedValue({ posts: [], nextCursor: null, hasMore: false })
    await userEvent.click(screen.getAllByTestId("date-stub")[0])
    expect(screen.queryByRole("button", { name: "Remove All" })).toBeNull()

    const whole = deferred<Awaited<ReturnType<typeof listPosts>>>()
    vi.mocked(listPosts).mockReturnValue(whole.promise)
    await userEvent.click(await screen.findByRole("button", { name: "Clear filters" }))
    expect(screen.queryByRole("button", { name: "Remove All" })).toBeNull()
    await act(async () => whole.resolve({ posts: [makePost({ id: "p1", status: "archived" })], nextCursor: null, hasMore: false }))
    expect(await screen.findByRole("button", { name: "Remove All" })).toBeInTheDocument()
  })

  test("a refused Remove All says so and stays open to try again", async () => {
    listAt({ status: "archived" })
    stub({ posts: [makePost({ id: "p1", status: "archived" })] })
    vi.mocked(deleteAllPostsByStatus).mockRejectedValueOnce(new Error("down"))
    renderPage()
    await userEvent.click(await screen.findByRole("button", { name: "Remove All" }))
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("every post in your Archive")
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove All" }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn’t delete", { description: undefined }))
    expect(screen.getByRole("alertdialog")).toBeInTheDocument()
  })

  test("has no Remove All when there is nothing archived", async () => {
    listAt({ status: "archived" })
    stub({ posts: [] })
    renderPage()
    await waitFor(() => expect(listPosts).toHaveBeenCalled())
    expect(await screen.findByTestId("posts-status-filter")).toHaveTextContent("Archive")
    expect(screen.queryByRole("button", { name: "Remove All" })).toBeNull()
  })
})

describe("a list that could not be read", () => {
  test.each(["all", "drafts", "scheduled", "failed", "archived"])("%s says so with Retry, never an empty state", async (status) => {
    listAt(status === "all" ? {} : { status })
    stub({ posts: [makePost({ id: "p1", status: "draft" })] })
    vi.mocked(listPosts).mockRejectedValueOnce(new Error("offline"))
    renderPage()
    const error = await screen.findByTestId("posts-load-error")
    expect(screen.queryByText(/yet|Nothing/)).toBeNull()
    expect(screen.queryByRole("button", { name: "Remove All" })).toBeNull()
    await userEvent.click(within(error).getByRole("button", { name: "Retry" }))
    expect(await screen.findByTestId("card-p1")).toBeInTheDocument()
    expect(screen.queryByTestId("posts-load-error")).toBeNull()
  })

  test("a failed tab never shows the last tab's posts, and a failed refresh keeps its own", async () => {
    stub()
    const filter = { connectors: [], filterConnectionId: null, onSelectConnection: vi.fn(), labelIds: [], setLabelIds: vi.fn(),
      statusFilter: "all" as const, rememberStatusFilter: vi.fn() }
    const { result, rerender } = renderHook(() => useDraftsFeed(useDraftFilters(filter)))
    await waitFor(() => expect(result.current.isCurrent).toBe(true))

    vi.mocked(listPosts).mockRejectedValue(new Error("offline"))
    await act(() => result.current.loadPosts())
    expect(result.current).toMatchObject({ loadError: false, isCurrent: false })
    expect(result.current.posts).toHaveLength(1)

    listAt({ status: "drafts" })
    rerender()
    await waitFor(() => expect(result.current.loadError).toBe(true))
    expect(result.current.posts).toEqual([])
  })

  test("a failed next page waits for its Retry instead of asking again without end", async () => {
    const io = installLiveIntersectionObserver()
    try {
      stub({ hasMore: true })
      renderPage()
      await screen.findByTestId("card-p1")
      vi.mocked(listPosts).mockClear()
      vi.mocked(listPosts).mockRejectedValue(new Error("offline"))
      act(() => io.scrollToBottom())
      const error = await screen.findByTestId("posts-more-error")
      act(() => io.scrollToBottom())
      expect(listPosts).toHaveBeenCalledTimes(1)
      expect(screen.getByTestId("card-p1")).toBeInTheDocument()

      vi.mocked(listPosts).mockResolvedValue({ posts: [makePost({ id: "p2" })], nextCursor: null, hasMore: false })
      await userEvent.click(within(error).getByRole("button", { name: "Retry" }))
      expect(await screen.findByTestId("card-p2")).toBeInTheDocument()
      expect(screen.queryByTestId("posts-more-error")).toBeNull()
    } finally {
      io.restore()
    }
  })
})

describe("moving a post to Drafts while switching tabs", () => {
  test.each([
    ["scheduled", "Move to Drafts", unschedulePost],
    ["archived", "Back to Draft", updatePostStatus],
  ] as const)("reloads Drafts when the %s action finishes", async (status, actionLabel, move) => {
    listAt({ status })
    localStorage.setItem(STORAGE_KEYS.postsDensity, "compact")
    stub()
    vi.mocked(listConnectors).mockResolvedValue({ connectors: [] })
    const original = makePost({ id: "moving-post", content: "Moved post", status })
    const draft = { ...original, status: "draft" as const }
    const saved = deferred<Post>()
    vi.mocked(move).mockReturnValue(saved.promise)
    vi.mocked(listPosts).mockImplementation(async (requestedStatus) => {
      const current = saved.settled ? draft : original
      return { posts: requestedStatus === current.status ? [current] : [], nextCursor: null, hasMore: false }
    })

    const { rerender } = renderPage()
    await userEvent.click(await screen.findByRole("button", { name: "More actions" }))
    await userEvent.click(await screen.findByText(actionLabel))
    // Move to Drafts reads the post's rows first (useCancelSchedule).
    await waitFor(() => expect(move).toHaveBeenCalled())
    await pickStatus("drafts")
    // Mirror the URL written by the tab into the mocked Next navigation hook.
    setSearchParams(new URLSearchParams(window.location.search))
    rerender(<Shell><CalendarPage /></Shell>)
    expect(await screen.findByText("No drafts yet")).toBeInTheDocument()
    vi.mocked(listPosts).mockClear()

    await act(async () => saved.resolve(draft))
    expect(await screen.findByText("Moved post")).toBeInTheDocument()
    expect(screen.queryByText("No drafts yet")).toBeNull()
    expect(vi.mocked(listPosts).mock.calls.map(([requested]) => requested)).toEqual(["draft"])
  })

  test("a reload retained from an earlier tab refreshes the current tab in place", async () => {
    stub()
    const filter = { connectors: [], filterConnectionId: null, onSelectConnection: vi.fn(), labelIds: [], setLabelIds: vi.fn(),
      statusFilter: "all" as const, rememberStatusFilter: vi.fn() }
    listAt({ status: "scheduled" })
    const { result, rerender } = renderHook(() => useDraftsFeed(useDraftFilters(filter)))
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    const previousReload = result.current.loadPosts
    listAt({ status: "draft" })
    rerender()
    await waitFor(() => expect(result.current.isLoading).toBe(false))
    const pendingLoad = deferred<Awaited<ReturnType<typeof listPosts>>>()
    vi.mocked(listPosts).mockReturnValueOnce(pendingLoad.promise)
    act(() => { void previousReload() })
    expect(vi.mocked(listPosts).mock.calls.at(-1)?.[0]).toBe("draft")
    expect(result.current.isLoading).toBe(false)
    expect(result.current.isRefetching).toBe(true)
    await act(async () => pendingLoad.resolve({ posts: [], nextCursor: null, hasMore: false }))
  })
})

describe("a client review changed in the composer", () => {
  test("repaints that post's list card at once, and a revoke clears it", async () => {
    stub({ posts: [makePost({ id: "p1", status: "draft" }), makePost({ id: "p2", status: "draft" })] })
    const filter = { connectors: [], filterConnectionId: null, onSelectConnection: vi.fn(), labelIds: [], setLabelIds: vi.fn(),
      statusFilter: "all" as const, rememberStatusFilter: vi.fn() }
    const { result } = renderHook(() => useDraftsFeed(useDraftFilters(filter)))
    await waitFor(() => expect(result.current.posts).toHaveLength(2))
    const approved = { status: "approved" as const, changed_since: true, decided_at: null }
    act(() => announceClientReview("p1", approved))
    expect(result.current.posts[0].clientReview).toEqual(approved)
    expect(result.current.posts[1].clientReview).toBeUndefined()
    // The same summary read again repaints nothing: the same posts, the same objects.
    const before = result.current.posts
    act(() => announceClientReview("p1", { ...approved }))
    act(() => announceClientReview("p2", null))
    expect(result.current.posts).toBe(before)
    act(() => announceClientReview("p1", null))
    expect(result.current.posts[0]).not.toHaveProperty("clientReview")
  })
})

describe("a focus deep-link to a post past the loaded page", () => {
  test("pulls the post in WITH its delivery rows", async () => {
    // Without the rows the card has no delivery context at all: no chip, no
    // failure reason, and "Post to @x" back on a post with a pending delivery.
    listAt({ focus: "p9" })
    stub({ posts: [makePost({ id: "p1" })] })
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p9", status: "draft" }))
    renderPage()

    await waitFor(() => expect(screen.getByTestId("card-p9")).toBeInTheDocument())
    expect(listRowsForPosts).toHaveBeenCalledWith(["p9"])
  })

  test("its page, loaded on scroll, never shows it twice", async () => {
    const io = installLiveIntersectionObserver()
    try {
      listAt({ focus: "p9" })
      stub()
      vi.mocked(listPosts).mockImplementation(async (_status, _limit, cursor) =>
        cursor
          ? { posts: [makePost({ id: "p9", status: "draft" }), makePost({ id: "p10", status: "draft" })], nextCursor: null, hasMore: false }
          : { posts: [makePost({ id: "p1", status: "draft" })], nextCursor: "page-2", hasMore: true },
      )
      vi.mocked(getPost).mockResolvedValue(makePost({ id: "p9", status: "draft" }))
      renderPage()
      await screen.findByTestId("card-p9")

      act(() => io.scrollToBottom())
      expect(await screen.findByTestId("card-p10")).toBeInTheDocument()
      expect(screen.getAllByTestId("card-p9")).toHaveLength(1)
    } finally {
      io.restore()
    }
  })
})

describe("appendPage", () => {
  test("a loaded page never duplicates an id already in the list", () => {
    const loaded = [makePost({ id: "p9" }), makePost({ id: "p1" })]
    const merged = appendPage(loaded, [makePost({ id: "p9" }), makePost({ id: "p10" })])
    expect(merged.map((p) => p.id)).toEqual(["p9", "p1", "p10"])
    expect(merged[0]).toBe(loaded[0])
    // Nothing new: the same list back, so nothing repaints.
    expect(appendPage(loaded, [makePost({ id: "p1" })])).toBe(loaded)
  })
})

describe("coming back to the page", () => {
  test("re-reads the rows and the badge, not page 1", async () => {
    // The poll used to call loadPosts(), which replaces the list with its first
    // page — every scrolled page (and a focus-prepended post) gone every 5s.
    stub({ posts: [makePost({ id: "p1" })] })
    renderPage()
    await waitFor(() => expect(listRowsForPosts).toHaveBeenCalled())

    const listCalls = vi.mocked(listPosts).mock.calls.length
    const rowCalls = vi.mocked(listRowsForPosts).mock.calls.length
    window.dispatchEvent(new Event("focus"))

    await waitFor(() =>
      expect(vi.mocked(listRowsForPosts).mock.calls.length).toBeGreaterThan(rowCalls),
    )
    expect(vi.mocked(listPosts).mock.calls.length).toBe(listCalls)
  })
})

describe("the Calendar | List toggle", () => {
  test("ends the list's bar with List pressed; its Calendar half goes back to the calendar in place", async () => {
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {})
    stub()
    renderPage()
    const toggle = await screen.findByTestId("calendar-mode-toggle")
    expect(within(toggle).getByRole("button", { name: "List" })).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByTestId("posts-status-filter")).toHaveTextContent("All")

    await userEvent.click(within(toggle).getByRole("button", { name: "Calendar" }))

    expect(pushState).toHaveBeenCalledWith(null, "", "/calendar?view=week")
    pushState.mockRestore()
  })
})

describe("the Published tab", () => {
  test("lists the posts that went out like Drafts, with the same search and date filter", async () => {
    listAt({ status: "published", q: "launch" })
    stub({ posts: [makePost({ id: "pub-1", status: "archived", publishedAt: "2026-08-01T10:00:00Z" })] })
    renderPage()
    expect(await screen.findByTestId("card-pub-1")).toBeInTheDocument()
    const first = vi.mocked(listPosts).mock.calls.at(-1)!
    expect(first[0]).toBe("published")
    expect(first[4]).toBe("launch")

    await userEvent.click(screen.getAllByTestId("date-stub")[0])
    await waitFor(() => {
      const last = vi.mocked(listPosts).mock.calls.at(-1)!
      expect(last[0]).toBe("published")
      expect(last[5]).toBeTruthy()
      expect(last[6]).toBeTruthy()
    })
  })

  test("nothing out yet says so, with no create button", async () => {
    listAt({ status: "published" })
    stub({ posts: [] })
    // Two accounts, so the page does not pick the only one as a filter.
    vi.mocked(listConnectors).mockResolvedValue({
      connectors: [alice, makeXConnector({ id: "conn-b", platform_username: "bob" })],
    })
    renderPage()
    expect(await screen.findByText("Nothing published yet")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "New post" })).toBeNull()
  })
})

describe("the list's row and its views", () => {
  test("opens on All with no status in the URL: drafts, scheduled and published posts, grouped by day", async () => {
    stub({ posts: [makePost({ id: "p1" })] })
    renderPage()
    expect(await screen.findByTestId("card-p1")).toBeInTheDocument()
    expect(vi.mocked(listPosts).mock.calls[0][0]).toBe("all")
    expect(vi.mocked(listPosts).mock.calls[0][1]).toBe(20)
    expect(screen.getByTestId("posts-status-filter")).toHaveTextContent("All")
    // Always grouped by day; no Day | Week | Month in the list.
    expect(screen.getByTestId("posts-date-group")).toContainElement(screen.getByTestId("card-p1"))
    expect(screen.queryByTestId("calendar-view-switcher")).toBeNull()
  })

  test("All groups each post under the day it goes out (the server's list_at), not its event date", async () => {
    stub({ posts: [makePost({ id: "p1", eventDate: "2026-06-03T12:00:00Z", listAt: "2026-06-27T12:00:00Z" })] })
    renderPage()
    expect(await screen.findByTestId("card-p1")).toBeInTheDocument()
    const group = screen.getByTestId("posts-date-group")
    expect(group).toContainElement(screen.getByTestId("card-p1"))
    expect(group).toHaveTextContent(/27/)
    expect(group).not.toHaveTextContent(/\b3 Jun|Jun 3\b|June 3\b/)
  })

  test.each(["draft", "archived"] as const)("%s groups each post under its planned day (the server's sort key), not the day it was added", async (status) => {
    listAt({ status })
    stub({ posts: [makePost({ id: "p1", status, createdAt: "2026-06-03T12:00:00Z", eventDate: "2026-06-27T12:00:00Z" })] })
    renderPage()
    expect(await screen.findByTestId("card-p1")).toBeInTheDocument()
    const group = screen.getByTestId("posts-date-group")
    expect(group).toContainElement(screen.getByTestId("card-p1"))
    expect(group).toHaveTextContent(/27/)
    expect(group).not.toHaveTextContent(/\b3 Jun|Jun 3\b|June 3\b/)
  })

  test("the list's row is the calendar's model: search and date on the left, then status, Cards | Compact and the mode toggle", async () => {
    stub()
    renderPage()
    const row = await screen.findByTestId("calendar-sticky-header")
    expect(row).toHaveAttribute("data-mode", "list")
    // The search is a field, always in view (no toggle to open it).
    expect(within(row).getByRole("textbox", { name: "Search posts" })).toBeInTheDocument()
    expect(within(row).getAllByTestId("date-stub")).toHaveLength(1)
    const inOrder = [
      within(row).getByRole("textbox", { name: "Search posts" }),
      within(row).getByTestId("date-stub"),
      within(row).getByTestId("posts-status-filter"),
      within(row).getByTestId("posts-density-switch"),
      within(row).getByTestId("calendar-mode-toggle"),
    ]
    inOrder.reduce((before, after) => {
      expect(before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      return after
    })
    await openStatus()
    expect(screen.getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["All", "Drafts", "Scheduled", "Published", "Failed", "Archive"])
  })

  test("Cards by default; Compact shows one line per post, and is remembered", async () => {
    stub({ posts: [makePost({ id: "p1", content: "Launch day" })] })
    const { unmount } = renderPage()
    expect(await screen.findByTestId("card-p1")).toBeInTheDocument()
    const density = screen.getAllByTestId("posts-density-switch")[0]
    expect(within(density).getByRole("button", { name: "Cards" })).toHaveAttribute("aria-pressed", "true")

    await userEvent.click(within(density).getByRole("button", { name: "Compact" }))
    const row = await screen.findByTestId("post-list-row")
    expect(row).toHaveTextContent("Launch day")
    expect(screen.queryByTestId("card-p1")).toBeNull()
    expect(screen.getByTestId("posts-date-group")).toContainElement(row)
    expect(localStorage.getItem(STORAGE_KEYS.postsDensity)).toBe("compact")

    unmount()
    renderPage()
    expect(await screen.findByTestId("post-list-row")).toBeInTheDocument()
  })

  test("a tab's click writes its status; All writes none", async () => {
    const pushState = vi.spyOn(window.history, "pushState").mockImplementation(() => {})
    listAt({ status: "draft" })
    stub()
    renderPage()
    await screen.findByTestId("posts-status-filter")
    await pickStatus("all")
    expect(pushState).toHaveBeenLastCalledWith(null, "", "/calendar?view=list")
    pushState.mockRestore()
  })
})

/**
 * An IntersectionObserver that behaves like the browser's for what matters
 * here: a disconnected observer never fires, and an element no longer in the
 * page never intersects. The shared fake fires every observer it ever made.
 */
function installLiveIntersectionObserver() {
  const live = new Set<{ cb: IntersectionObserverCallback; targets: Element[]; self: IntersectionObserver }>()
  const original = globalThis.IntersectionObserver
  class LiveIntersectionObserver {
    root = null; rootMargin = ""; thresholds: number[] = []
    private entry: { cb: IntersectionObserverCallback; targets: Element[]; self: IntersectionObserver }
    constructor(cb: IntersectionObserverCallback) {
      this.entry = { cb, targets: [], self: this as unknown as IntersectionObserver }
      live.add(this.entry)
    }
    observe(el: Element) { this.entry.targets.push(el) }
    unobserve() {}
    disconnect() { live.delete(this.entry) }
    takeRecords(): IntersectionObserverEntry[] { return [] }
  }
  globalThis.IntersectionObserver = LiveIntersectionObserver as unknown as typeof IntersectionObserver
  return {
    /** The sentinel on screen scrolls into view. */
    scrollToBottom() {
      for (const { cb, targets, self } of [...live]) {
        const shown = targets.filter((t) => t.isConnected)
        if (shown.length) cb(shown.map((target) => ({ target, isIntersecting: true, intersectionRatio: 1 })) as unknown as IntersectionObserverEntry[], self)
      }
    },
    restore() { globalThis.IntersectionObserver = original },
  }
}

describe("the next page after a tab switch", () => {
  // All and Drafts open on the same 20 posts, so both answer the same cursor;
  // the observer stayed on All's unmounted sentinel and Drafts never read page 2.
  test.each([
    ["Drafts", "draft"],
    ["Scheduled", "scheduled"],
    ["Published", "published"],
  ] as const)("All → %s with the same first page still loads page 2 on scroll", async (tab, status) => {
    const io = installLiveIntersectionObserver()
    try {
      stub()
      const firstPage = Array.from({ length: 3 }, (_, i) => makePost({ id: `p${i}`, status: "draft" }))
      vi.mocked(listPosts).mockImplementation(async (_status, _limit, cursor) =>
        cursor
          ? { posts: [makePost({ id: "older", status: "draft" })], nextCursor: null, hasMore: false }
          : { posts: firstPage, nextCursor: "same-cursor", hasMore: true },
      )
      const { rerender } = renderPage()
      await screen.findByTestId("card-p0")

      await pickStatus(status === "draft" ? "drafts" : status)
      setSearchParams(new URLSearchParams(window.location.search))
      rerender(<Shell><CalendarPage /></Shell>)
      await waitFor(() => expect(vi.mocked(listPosts).mock.calls.at(-1)?.[0]).toBe(status))
      await screen.findByTestId("card-p0")
      await waitFor(() => expect(screen.queryByRole("status")).toBeNull())

      act(() => io.scrollToBottom())
      await waitFor(() =>
        expect(vi.mocked(listPosts).mock.calls.some(([s, , cursor]) => s === status && cursor === "same-cursor")).toBe(true),
      )
      expect(await screen.findByTestId("card-older")).toBeInTheDocument()
    } finally {
      io.restore()
    }
  })
})
