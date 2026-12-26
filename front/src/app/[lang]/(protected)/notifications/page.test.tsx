/**
 * The /notifications page's selection pruning.
 *
 * The page derives `items` from the hook's `data` and once pruned `selected`
 * against it in an effect (the selection is now derived and written back in
 * render; these tests still pin both). Derive `items` as a fresh `[]` literal and the effect's dep
 * changes on every render while `data` is still null — and because the updater
 * always returned a NEW Set, React could never bail out. That is an unbounded
 * render/commit cycle for the whole in-flight first load, and forever if that
 * load fails (the hook leaves `data` null on error). In production react-dom it
 * is silent: no throw, no console.error, nothing for product analytics — just a pegged
 * core. So it has to be pinned here.
 *
 * The mocked hook doubles as the render counter: it is called exactly once per
 * render of the page.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useNotificationsList } from "@/hooks/useNotifications";
import { getTelegramStatus } from "@/services/telegram";
import { notificationFixture, paginatedNotifications } from "@/test/factories/misc";
import { renderWithProviders, screen, userEvent } from "@/test/render";
import { mockRouter, setSearchParams } from "@/test/setup";

import NotificationsPage from "./page";

vi.mock("@/hooks/useNotifications", () => ({
  useNotificationsList: vi.fn(),
  markRead: vi.fn(),
  deleteByIds: vi.fn(),
}));
vi.mock("@/services/telegram", () => ({ getTelegramStatus: vi.fn() }));

type ListState = ReturnType<typeof useNotificationsList>;

/** An unmapped type has no href, so a row is a plain div — a checkbox click
 *  can't reach jsdom's unimplemented navigation through a wrapping <a>. */
const PLAIN = "unmapped_for_test";

/** Renders past this are a loop, not a re-render. */
const RENDER_LIMIT = 15;

/**
 * Point the mocked hook at a fixed state and count the renders it serves.
 *
 * The throw is load-bearing, not defensive: without it the pre-fix page spins
 * inside React's act queue — `flushActQueue` has no nested-update guard — and
 * hangs the worker instead of failing the test.
 */
function countRenders(state: Omit<ListState, "refresh">) {
  const counter = { count: 0 };
  const refresh = vi.fn();
  vi.mocked(useNotificationsList).mockImplementation(() => {
    if (++counter.count > RENDER_LIMIT) throw new Error("render loop");
    return { ...state, refresh };
  });
  return counter;
}

beforeEach(() => {
  // Keep ConnectTelegramBanner off the network (MSW errors on un-stubbed calls).
  vi.mocked(getTelegramStatus).mockResolvedValue({ connected: true });
});

describe("NotificationsPage — render stability", () => {
  it("does not re-render in a loop while the first load is in flight", () => {
    const renders = countRenders({ data: null, isLoading: true, error: null });

    renderWithProviders(<NotificationsPage />);

    expect(renders.count).toBeLessThanOrEqual(3);
  });

  it("does not re-render in a loop after the first load failed", () => {
    // The hook never sets `data` on error, so this state is permanent for the
    // life of the mount — the loop would never terminate on its own.
    const renders = countRenders({ data: null, isLoading: false, error: "boom" });

    renderWithProviders(<NotificationsPage />);

    expect(renders.count).toBeLessThanOrEqual(3);
  });
});

describe("NotificationsPage — selection across a refetch", () => {
  it("keeps live selections and drops removed ones", async () => {
    const first = notificationFixture(PLAIN, { id: "n1", title: "First" });
    const second = notificationFixture(PLAIN, { id: "n2", title: "Second" });
    let state: ListState = {
      data: paginatedNotifications([first, second]),
      isLoading: false,
      error: null,
      refresh: vi.fn(),
    };
    vi.mocked(useNotificationsList).mockImplementation(() => state);

    const { rerender } = renderWithProviders(<NotificationsPage />);
    const boxes = screen.getAllByRole("checkbox", { name: "Select notification" });
    await userEvent.click(boxes[0]);
    await userEvent.click(boxes[1]);
    expect(screen.getByText("2 selected")).toBeInTheDocument();

    // A refetch that no longer returns the second row must prune that one
    // selection and leave the other alone.
    state = { ...state, data: paginatedNotifications([first]) };
    rerender(<NotificationsPage />);

    expect(screen.getByText("1 selected")).toBeInTheDocument();

    // A later refetch that brings the dropped row back must not re-tick it.
    state = { ...state, data: paginatedNotifications([first, second]) };
    rerender(<NotificationsPage />);

    expect(screen.getByText("1 selected")).toBeInTheDocument();
    const [box1, box2] = screen.getAllByRole("checkbox", { name: "Select notification" });
    expect(box1).toBeChecked();
    expect(box2).not.toBeChecked();
  });

  it("drops the selection on a page change and keeps it dropped on the way back", async () => {
    const pageOne = paginatedNotifications([
      notificationFixture(PLAIN, { id: "a1", title: "A1" }),
      notificationFixture(PLAIN, { id: "a2", title: "A2" }),
    ]);
    const pageTwo = paginatedNotifications([notificationFixture(PLAIN, { id: "b1", title: "B1" })]);
    let state: ListState = { data: pageOne, isLoading: false, error: null, refresh: vi.fn() };
    vi.mocked(useNotificationsList).mockImplementation(() => state);

    const { rerender } = renderWithProviders(<NotificationsPage />);
    for (const box of screen.getAllByRole("checkbox", { name: "Select notification" })) {
      await userEvent.click(box);
    }
    expect(screen.getByText("2 selected")).toBeInTheDocument();

    setSearchParams({ page: "2" });
    state = { ...state, data: pageTwo };
    rerender(<NotificationsPage />);
    expect(screen.queryByText(/^\d+ selected$/)).not.toBeInTheDocument();

    setSearchParams({});
    state = { ...state, data: pageOne };
    rerender(<NotificationsPage />);
    expect(screen.queryByText(/^\d+ selected$/)).not.toBeInTheDocument();
    for (const box of screen.getAllByRole("checkbox", { name: "Select notification" })) {
      expect(box).not.toBeChecked();
    }
  });
});

describe("NotificationsPage — a page past the end", () => {
  it("steps back to the last page instead of saying all is read", () => {
    setSearchParams({ page: "2" });
    const data = paginatedNotifications([], { page: 2, total: 20 });
    const renders = countRenders({ data, isLoading: false, error: null });

    const { rerender } = renderWithProviders(<NotificationsPage />);

    expect(mockRouter.replace).toHaveBeenCalledTimes(1);
    expect(mockRouter.replace).toHaveBeenCalledWith("/notifications");
    expect(screen.queryByTestId("notifications-empty")).not.toBeInTheDocument();
    expect(renders.count).toBeLessThanOrEqual(3);

    // The frame after the move still holds the old, empty answer.
    setSearchParams({});
    rerender(<NotificationsPage />);
    expect(screen.queryByTestId("notifications-empty")).not.toBeInTheDocument();
    expect(mockRouter.replace).toHaveBeenCalledTimes(1);
  });

  it("still offers a retry when the read after the delete failed", () => {
    setSearchParams({ page: "2" });
    const data = paginatedNotifications([], { page: 2, total: 20 });
    countRenders({ data, isLoading: false, error: "boom" });

    renderWithProviders(<NotificationsPage />);

    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("says all is read only when there is nothing on any page", () => {
    setSearchParams({ page: "2" });
    countRenders({ data: paginatedNotifications([], { page: 2, total: 0 }), isLoading: false, error: null });

    renderWithProviders(<NotificationsPage />);

    expect(screen.getByTestId("notifications-empty")).toBeInTheDocument();
    expect(mockRouter.replace).not.toHaveBeenCalled();
  });
});

describe("NotificationsPage — load error", () => {
  it("offers a retry that refetches", async () => {
    const refresh = vi.fn();
    vi.mocked(useNotificationsList).mockReturnValue({ data: null, isLoading: false, error: "boom", refresh });

    renderWithProviders(<NotificationsPage />);
    expect(screen.getByText("Couldn't load notifications.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(refresh).toHaveBeenCalledTimes(1);
  });
});

describe("NotificationsPage — selecting a row that links somewhere", () => {
  it("toggles the selection without following the row's link", async () => {
    // post_failed rows link to the posts list, so the row is an <a>.
    const linked = notificationFixture("post_failed", { id: "n1" });
    vi.mocked(useNotificationsList).mockReturnValue({
      data: paginatedNotifications([linked]),
      isLoading: false,
      error: null,
      refresh: vi.fn(),
    });
    // Keep each click event and read it once dispatch is over: the anchor's
    // default action (a navigation jsdom cannot perform) must be cancelled.
    // Captured, since the row handlers stop the event before it bubbles here.
    const clicks: Event[] = [];
    const record = (e: Event) => clicks.push(e);
    document.addEventListener("click", record, true);

    try {
      renderWithProviders(<NotificationsPage />);
      const row = screen.getByTestId("notification-item");
      expect(row.tagName).toBe("A");
      const box = screen.getByRole("checkbox", { name: "Select notification" });

      await userEvent.click(box);
      expect(box).toBeChecked();
      expect(screen.getByText("1 selected")).toBeInTheDocument();

      await userEvent.click(box);
      expect(box).not.toBeChecked();
      expect(screen.queryByText("1 selected")).not.toBeInTheDocument();

      expect(clicks.map((e) => e.defaultPrevented)).toEqual([true, true]);
    } finally {
      document.removeEventListener("click", record, true);
    }
  });
});
