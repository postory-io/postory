/**
 * The grid's status filter and its background refresh:
 * drafts are read only while the filter can show them, the counts follow
 * what was read, a refocused window refetches without the loader (the cards
 * stay and swap in place), and nothing refetches while a card is held.
 */
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { archivedItem, calendarPostItem, draftItem } from "@/test/factories/calendar";
import { getTimelineRange } from "@/services/calendarTimeline";

import { CalendarViews } from "./CalendarViews";
import { FOCUS_REFRESH_DEBOUNCE_MS } from "./liveRefresh";
import type { CalendarStatusFilter, StatusCounts } from "./statusFilter";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));
vi.mock("@/services/calendarTimeline", async (orig) => ({
  ...(await orig<typeof import("@/services/calendarTimeline")>()),
  getTimelineRange: vi.fn(),
}));

/** A week well in the future, so no slot is past. */
const DAY = "2027-01-13";
const AT = "2027-01-13T09:00:00.000Z";
const row = (o: Parameters<typeof calendarPostItem>[0] = {}) =>
  calendarPostItem({ date: DAY, startTime: "10:00:00", scheduledAt: AT, ...o });

/** One date for every render, as the page keeps it: a new one is a new window. */
const WEEK_OF = new Date(2027, 0, 13);

function views(statusFilter: CalendarStatusFilter, onStatusCounts?: (c: StatusCounts | null) => void) {
  return (
    <CalendarViews
      scope="all"
      view="week"
      onViewChange={() => {}}
      onAddPostAt={() => {}}
      onEditPost={() => {}}
      currentDate={WEEK_OF}
      onCurrentDateChange={() => {}}
      statusFilter={statusFilter}
      onStatusCounts={onStatusCounts}
    />
  );
}

const loader = () => document.querySelector("[data-calendar-loading]");
const drafts = (call: number) => vi.mocked(getTimelineRange).mock.calls[call]?.[3]?.includeDrafts;

async function focusAndSettle() {
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await new Promise((r) => setTimeout(r, FOCUS_REFRESH_DEBOUNCE_MS + 100));
}

beforeEach(() => vi.clearAllMocks());

describe("the status filter", () => {
  it("reads the window once, drafts, the Archive and all, and no chip changes any chip's count", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([
      row({ id: "ok" }),
      row({ id: "bad", postId: "p2", status: "failed", failureCode: "client_error" }),
      draftItem({ postId: "p3", date: DAY, startTime: "11:00:00", scheduledAt: AT }),
      archivedItem({ postId: "p4", date: DAY, startTime: "12:00:00", scheduledAt: AT }),
    ]);
    const counts = vi.fn();
    const stable = { all: 3, scheduled: 1, drafts: 1, published: 0, failed: 1, archived: 1 };
    const { rerender } = renderWith(views("all", counts));
    // All never shows the Archive's post.
    expect(await screen.findAllByTestId("calendar-post-card")).toHaveLength(3);
    expect(document.querySelector('[data-card-post-id="p4"]')).toBeNull();
    expect(drafts(0)).toBe(true);
    await waitFor(() => expect(counts).toHaveBeenLastCalledWith(stable));
    const settled = counts.mock.calls.length;
    for (const f of ["scheduled", "drafts", "published", "failed", "archived", "all"] as const) {
      rerender(views(f, counts));
      const n = f === "all" ? 3 : f === "published" ? 0 : 1;
      await waitFor(() => expect(screen.queryAllByTestId("calendar-post-card")).toHaveLength(n));
      for (const call of counts.mock.calls.slice(settled - 1)) expect(call[0], f).toEqual(stable);
    }
    // The Archive's card alone under the Archive.
    rerender(views("archived", counts));
    await waitFor(() => expect(screen.getAllByTestId("calendar-post-card").map((c) => c.dataset.cardPostId)).toEqual(["p4"]));
    // A chip filters what was read; it never asks again.
    expect(getTimelineRange).toHaveBeenCalledTimes(1);
    expect(vi.mocked(getTimelineRange).mock.calls[0][3]).toMatchObject({ includeDrafts: true, includeArchived: true });
  });

  it("counts a draft under Drafts", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "a" }), draftItem({ date: DAY, startTime: "11:00:00", scheduledAt: AT })]);
    const counts = vi.fn();
    renderWith(views("drafts", counts));
    await waitFor(() => expect(counts).toHaveBeenLastCalledWith(expect.objectContaining({ all: 2, drafts: 1 })));
    expect(screen.getAllByTestId("calendar-post-card")).toHaveLength(1);
  });
});

describe("the background refresh", () => {
  it("refetches on focus without the loader, and swaps the card in place", async () => {
    vi.mocked(getTimelineRange).mockResolvedValueOnce([row({ id: "r1", status: "publishing" })]);
    renderWith(views("all"));
    await screen.findByTestId("calendar-post-card");

    let answer!: (v: ReturnType<typeof row>[]) => void;
    vi.mocked(getTimelineRange).mockReturnValueOnce(new Promise((r) => (answer = r)));
    await focusAndSettle();
    expect(getTimelineRange).toHaveBeenCalledTimes(2);
    // While the answer is out, the card stays and no loader replaces the grid.
    expect(loader()).toBeNull();
    expect(screen.getByTestId("calendar-post-card")).toBeInTheDocument();

    await act(async () => answer([row({ id: "r1", status: "published", platformPostUrl: "https://x.com/a/status/1", hasPlatformIds: true })]));
    await waitFor(() => expect(screen.getByTestId("card-status-icon")).toHaveAttribute("data-status", "published"));
  });

  it("keeps the grid when a background read fails", async () => {
    vi.mocked(getTimelineRange).mockResolvedValueOnce([row({ id: "r1" })]).mockRejectedValueOnce(new Error("offline"));
    renderWith(views("all"));
    await screen.findByTestId("calendar-post-card");
    await focusAndSettle();
    expect(getTimelineRange).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("calendar-post-card")).toBeInTheDocument();
    expect(screen.queryByText("Couldn't load your calendar")).toBeNull();
  });

  it("never refetches while a card is held", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "r1" })]);
    renderWith(views("all"));
    const card = await screen.findByTestId("calendar-post-card");
    card.focus();
    await userEvent.keyboard(" ");
    await focusAndSettle();
    expect(getTimelineRange).toHaveBeenCalledTimes(1);

    await userEvent.keyboard("{Escape}");
    expect(await screen.findByText("Move cancelled")).toBeInTheDocument();
    await focusAndSettle();
    await waitFor(() => expect(getTimelineRange).toHaveBeenCalledTimes(2));
  }, 10_000);
});
