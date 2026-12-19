/**
 * The calendar's one controls row: ‹ period › and Today on the
 * left, the filters, Day | Week | Month and the mode toggle on the right; a
 * phone's two rows, the filters first. It
 * gives up room only while it overflows and, past its last step (a tag on,
 * uk), wraps onto a second line instead of cutting its end off (a review
 * finding). jsdom has no layout, so the measuring hook is stubbed at
 * the level it would reach.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IsMobileOverrideProvider } from "@/hooks/useIsMobile";
import { IntlWrapper } from "@/test/render/providers";
import { freezeAt } from "@/test/support/time";
import type { CalendarView } from "@/components/calendar/viewTypes";
import type { CalendarStatusFilter, StatusCounts } from "@/components/calendar/statusFilter";

import { CalendarHeader } from "./CalendarHeader";

const overflow = vi.hoisted(() => ({ level: 0 }));
vi.mock("@/components/layout/topbar/useOverflowCollapse", () => ({
  useOverflowCollapse: () => ({ boxRef: () => {}, contentRef: () => {}, level: overflow.level, overflowing: false }),
}));
vi.mock("@/components/calendar/LabelFilter", () => ({ LabelFilter: () => <button type="button">Tags</button> }));

/** Wednesday 2026-11-18, noon. */
const NOW = new Date(2026, 10, 18, 12, 0);
let clock: ReturnType<typeof freezeAt>;

const COUNTS: StatusCounts = { all: 9, scheduled: 4, drafts: 2, published: 1, failed: 2, archived: 3 };

function renderHeader({
  view = "week",
  date = NOW,
  onDate = vi.fn(),
  onView = vi.fn(),
  status = "all",
  counts = COUNTS,
  mobile = false,
  onStatus = vi.fn(),
}: {
  mobile?: boolean; view?: CalendarView; date?: Date; onDate?: (d: Date) => void; onView?: (v: CalendarView) => void;
  status?: CalendarStatusFilter; counts?: StatusCounts | null; onStatus?: (s: CalendarStatusFilter) => void;
} = {}) {
  const { unmount } = render(
    <IntlWrapper><IsMobileOverrideProvider value={mobile}>
      <CalendarHeader
        view={view} onViewChange={onView} modeToggle={<button type="button">Mode</button>}
        currentDate={date} onCurrentDateChange={onDate}
        statusFilter={status} onStatusFilterChange={onStatus} statusCounts={counts}
      />
    </IsMobileOverrideProvider></IntlWrapper>,
  );
  return { onDate, onView, onStatus, unmount };
}

const content = () => screen.getByRole("button", { name: "Today" }).parentElement as HTMLElement;

beforeEach(() => {
  overflow.level = 0;
  clock = freezeAt(NOW);
});
afterEach(() => clock.restore());

describe("the calendar's controls row", () => {
  it("holds the period, Today, every filter, Day | Week | Month, and the mode toggle at its end", () => {
    renderHeader();
    const row = screen.getByTestId("calendar-sticky-header");
    expect(row).toContainElement(screen.getByTestId("calendar-period"));
    expect(row).toContainElement(screen.getByRole("button", { name: "Tags" }));
    const views = screen.getByTestId("calendar-view-switcher");
    expect(Array.from(views.querySelectorAll("button"), (b) => b.textContent)).toEqual(["Day", "Week", "Month"]);
    expect(screen.getByRole("button", { name: "Week" })).toHaveAttribute("aria-pressed", "true");
    expect(row.lastElementChild).toContainElement(screen.getByRole("button", { name: "Mode" }));
    // No Today view, no "+" and no account filter here: the FAB and the Channels panel hold them.
    expect(screen.queryByRole("button", { name: /new post|account/i })).not.toBeInTheDocument();
    // It starts clear of the side panel's floating toggle.
    expect(row).toHaveClass("pl-[var(--side-panel-inset,1rem)]");
  });

  it.each<[CalendarView, Date, string]>([
    ["week", NOW, "Nov 16 – 22, 2026"],
    ["month", NOW, "November 2026"],
    ["day", NOW, "Wed, Nov 18"],
  ])("shows the %s view's actual range", (view, date, label) => {
    renderHeader({ view, date });
    expect(screen.getByTestId("calendar-period-label")).toHaveTextContent(label);
  });

  it("gives the range its narrow form first when the row runs out of room", () => {
    overflow.level = 1;
    renderHeader({ view: "week" });
    expect(screen.getByTestId("calendar-period-label")).toHaveTextContent(/^Nov 16 – 22$/);
  });

  it("steps a whole period back and forward", () => {
    const { onDate } = renderHeader({ view: "month" });
    fireEvent.click(screen.getByRole("button", { name: "Previous month" }));
    expect(onDate).toHaveBeenLastCalledWith(new Date(2026, 9, 18, 12, 0));
    fireEvent.click(screen.getByRole("button", { name: "Next month" }));
    expect(onDate).toHaveBeenLastCalledWith(new Date(2026, 11, 18, 12, 0));
  });

  it("mutes Today while the open period already holds today", () => {
    renderHeader({ view: "week", date: new Date(2026, 10, 21) });
    expect(screen.getByRole("button", { name: "Today" })).toBeDisabled();
  });

  it("is two rows on a phone: the filters, the view and the toggle; then the period, stretched, and Today", () => {
    renderHeader({ view: "day", mobile: true });
    const row = screen.getByTestId("calendar-sticky-header");
    const [first, second] = Array.from(row.children) as HTMLElement[];
    expect(first).toContainElement(screen.getByTestId("calendar-status-filter"));
    expect(first).toContainElement(screen.getByRole("button", { name: "Tags" }));
    // The view is its dropdown from the start, beside the toggle.
    expect(screen.getByTestId("calendar-view-switcher").tagName).toBe("BUTTON");
    expect(first).toContainElement(screen.getByTestId("calendar-view-switcher"));
    expect(first).toContainElement(screen.getByRole("button", { name: "Mode" }));
    expect(second).toHaveAttribute("data-testid", "calendar-controls-find");
    expect(second).toContainElement(screen.getByTestId("calendar-period"));
    expect(screen.getByTestId("calendar-period")).toHaveClass("flex-1");
    expect(second).toContainElement(screen.getByRole("button", { name: "Today" }));
  });

  it("has no second row in a phone's Week: the view steps by day, its Today beside it", () => {
    renderHeader({ view: "week", mobile: true });
    expect(screen.queryByTestId("calendar-controls-find")).toBeNull();
    expect(screen.queryByTestId("calendar-period")).toBeNull();
    expect(screen.queryByRole("button", { name: "Today" })).toBeNull();
  });

  it("jumps back to today's period from another one, in the same view", () => {
    const { onDate, onView } = renderHeader({ view: "week", date: new Date(2026, 10, 30) });
    const today = screen.getByRole("button", { name: "Today" });
    expect(today).toBeEnabled();
    fireEvent.click(today);
    expect(onDate).toHaveBeenCalledWith(NOW);
    expect(onView).not.toHaveBeenCalled();
  });

  it("switches the view from its segmented Day | Week | Month", () => {
    const { onView } = renderHeader({ view: "week" });
    fireEvent.click(screen.getByRole("button", { name: "Day" }));
    expect(onView).toHaveBeenCalledWith("day");
  });

  it("folds Day | Week | Month into one dropdown once the filters' steps are not enough", () => {
    overflow.level = 3;
    renderHeader({ view: "week" });
    const trigger = screen.getByTestId("calendar-view-switcher");
    expect(trigger.tagName).toBe("BUTTON");
    expect(trigger).toHaveTextContent("Week");
  });

  it("stays one unwrapped line while its steps are enough", () => {
    overflow.level = 4;
    renderHeader();
    expect(content()).toHaveClass("w-max");
    expect(content()).not.toHaveClass("flex-wrap");
  });

  it("is one status dropdown at every width: All, Drafts, Scheduled, Published, Failed, with counts and no dots", () => {
    const { onStatus } = renderHeader({ status: "all" });
    const trigger = screen.getByTestId("calendar-status-filter");
    expect(trigger.tagName).toBe("BUTTON");
    expect(trigger).toHaveAttribute("data-variant", "dropdown");
    // Something failed while All is open: the trigger carries Failed's red count (no dot), named for it.
    expect(trigger).toHaveTextContent(/^All92$/);
    const alarm = screen.getByTestId("calendar-status-alarm");
    expect(alarm).toHaveTextContent("2");
    expect(alarm).toHaveAttribute("data-alarm", "true");
    expect(alarm).toHaveAccessibleName("Failed: 2");
    expect(trigger.querySelector(".rounded-full")).toBeNull();
    // The clock is frozen (fake timers): open it from the keyboard, as Radix does.
    fireEvent.keyDown(trigger, { key: "Enter" });
    const options = screen.getAllByRole("menuitem");
    expect(options.map((o) => o.textContent)).toEqual(["All9", "Drafts2", "Scheduled4", "Published1", "Failed2", "Archive3"]);
    expect(screen.getByTestId("calendar-status-option-all")).toHaveAttribute("aria-current", "true");
    expect(screen.getByTestId("calendar-status-count-failed")).toHaveAttribute("data-alarm", "true");
    expect(screen.getByTestId("calendar-status-count-published")).not.toHaveAttribute("data-alarm");
    expect(document.querySelector("[data-testid^='calendar-status-dot-']")).toBeNull();
    for (const option of options) expect(option.querySelector("svg")).toBeNull();
    fireEvent.click(screen.getByTestId("calendar-status-option-failed"));
    expect(onStatus).toHaveBeenCalledWith("failed");
  });

  it("stays a dropdown with the row at full width, and shows no counts while the window is read", () => {
    const { unmount } = renderHeader({ status: "scheduled", counts: { all: 4, scheduled: 3, drafts: 1, published: 0, failed: 0, archived: 0 } });
    const trigger = screen.getByTestId("calendar-status-filter");
    expect(trigger).toHaveTextContent(/^Scheduled3$/);
    // Nothing failed: no red count on the trigger.
    expect(screen.queryByTestId("calendar-status-alarm")).toBeNull();
    unmount();
    renderHeader({ status: "scheduled", counts: null });
    expect(screen.getByTestId("calendar-status-filter")).toHaveTextContent(/^Scheduled$/);
  });

  it("drops the red count from the trigger while Failed itself is open", () => {
    renderHeader({ status: "failed" });
    expect(screen.getByTestId("calendar-status-filter")).toHaveTextContent(/^Failed2$/);
    expect(screen.queryByTestId("calendar-status-alarm")).toBeNull();
  });

  it("names the time zone beside the period, and drops it with the narrow range", () => {
    renderHeader();
    expect(screen.getByTestId("calendar-period-zone").textContent).toMatch(/\S/);
    overflow.level = 1;
    renderHeader();
    expect(screen.getAllByTestId("calendar-period-zone")).toHaveLength(1);
  });

  it("wraps onto a second line, never clipping its end, when every step is on and it still overflows", () => {
    overflow.level = 5;
    renderHeader();
    expect(content()).toHaveClass("flex-wrap");
    expect(content()).not.toHaveClass("w-max");
  });
});
