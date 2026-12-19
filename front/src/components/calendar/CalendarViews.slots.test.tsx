/**
 * Free posting slots on the calendar (Codex E): Day
 * draws the server's free slots — the pace's gap and daily cap counted
 * against every delivery, whatever the filters show — and reads them again
 * when a delivery moves; a slot's click carries its instant and accounts to
 * the composer; Quick Reschedule reads the next slot as it opens and again as
 * it saves.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { calendarPostItem } from "@/test/factories/calendar";
import { getTimelineRange } from "@/services/calendarTimeline";
import { getAccountSlots } from "@/services/accountSlots";
import { updateScheduledPost } from "@/services/scheduled-posts";
import type { CalendarPostItem } from "@/types/calendar";

import { CalendarViews } from "./CalendarViews";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));
vi.mock("@/services/calendarTimeline", async (orig) => ({
  ...(await orig<typeof import("@/services/calendarTimeline")>()),
  getTimelineRange: vi.fn(),
}));
vi.mock("@/services/scheduled-posts", async (orig) => ({
  ...(await orig<typeof import("@/services/scheduled-posts")>()),
  updateDeliveryPlan: vi.fn(async () => ({ scheduledPosts: [], removedIds: [] })),
  updateScheduledPost: vi.fn(async () => ({ postId: "p" })),
  getScheduledPost: vi.fn(),
}));
vi.mock("@/services/accountSlots", () => ({ getAccountSlots: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

/** A day well in the future. */
const DAY = "2027-01-13";
const AT = new Date(2027, 0, 13, 9, 0).toISOString();
const SLOT = new Date(2027, 0, 13, 14, 30).toISOString();

const answer = (free: string[], upcoming: string[] = []) => ({
  connection_id: "c1",
  enabled: true,
  slots: [],
  source: "user" as const,
  tz: "UTC",
  upcoming,
  free,
});

function day(onAddPostAt = vi.fn()) {
  return (
    <CalendarViews
      scope="c1"
      view="day"
      onViewChange={vi.fn()}
      onAddPostAt={onAddPostAt}
      onEditPost={() => {}}
      currentDate={new Date(2027, 0, 13)}
      onCurrentDateChange={vi.fn()}
      statusFilter="all"
    />
  );
}

const row = (o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ id: "solo", postId: "p2", date: DAY, startTime: "09:00:00", scheduledAt: AT, socialConnectionId: "c1", ...o });

beforeEach(() => vi.clearAllMocks());

describe("Day's free slots", () => {
  it("are the server's, for the days drawn; a click opens the composer at that instant on that account", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row()]);
    vi.mocked(getAccountSlots).mockResolvedValue(answer([SLOT]));
    const onAddPostAt = vi.fn();
    renderWith(day(onAddPostAt));
    const free = await screen.findByTestId("calendar-free-slot");
    expect(free).toHaveAttribute("data-at", SLOT);
    const [id, window] = vi.mocked(getAccountSlots).mock.calls[0];
    expect(id).toBe("c1");
    expect(window).toEqual({ from: new Date(2027, 0, 13).toISOString(), to: expect.any(String) });
    fireEvent.click(free);
    expect(onAddPostAt).toHaveBeenCalledWith(DAY, "14:30", { at: SLOT, connectionIds: ["c1"] });
  });

  it("are read again once a card moves, so a slot just taken is not offered", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ scheduledAt: new Date(2027, 0, 13, 13, 0).toISOString(), startTime: "13:00:00" })]);
    vi.mocked(getAccountSlots).mockResolvedValue(answer([SLOT]));
    renderWith(day());
    await screen.findByTestId("calendar-free-slot");
    const reads = vi.mocked(getAccountSlots).mock.calls.length;
    // The move lands on the slot; the server's next answer has it taken.
    vi.mocked(getAccountSlots).mockResolvedValue(answer([]));
    const card = screen.getByTestId("calendar-post-card");
    card.focus();
    await userEvent.keyboard(" ");
    await userEvent.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}{Enter}");
    await waitFor(() => expect(updateScheduledPost).toHaveBeenCalled());
    await waitFor(() => expect(vi.mocked(getAccountSlots).mock.calls.length).toBeGreaterThan(reads));
    await waitFor(() => expect(screen.queryByTestId("calendar-free-slot")).toBeNull());
  });
});

describe("Quick Reschedule's next queue slot", () => {
  it("is read as the form opens, and again as it saves: a slot taken meanwhile is never saved on, nor another put in its place", async () => {
    const first = new Date(2027, 0, 14, 10, 0).toISOString();
    const later = new Date(2027, 0, 14, 16, 0).toISOString();
    vi.mocked(getTimelineRange).mockResolvedValue([row()]);
    vi.mocked(getAccountSlots).mockResolvedValue(answer([], [first]));
    renderWith(day());
    const card = await screen.findByTestId("calendar-post-card");
    await userEvent.click(within(card).getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-reschedule"));
    const form = await screen.findByTestId("quick-reschedule");
    await userEvent.click(await within(form).findByTestId("quick-reschedule-queue-slot"));
    // Another move took 10:00 since the form opened.
    vi.mocked(getAccountSlots).mockResolvedValue(answer([], [later]));
    await userEvent.click(within(form).getByTestId("quick-reschedule-submit"));
    // The form stays open, says so, and offers the account's next free slot.
    expect(await within(form).findByTestId("quick-reschedule-taken")).toHaveTextContent(
      "That slot was just taken — pick another",
    );
    expect(updateScheduledPost).not.toHaveBeenCalled();
    await userEvent.click(within(form).getByTestId("quick-reschedule-queue-slot"));
    expect(within(form).queryByTestId("quick-reschedule-taken")).toBeNull();
    await userEvent.click(within(form).getByTestId("quick-reschedule-submit"));
    await waitFor(() =>
      expect(updateScheduledPost).toHaveBeenCalledWith(
        "solo",
        expect.objectContaining({ scheduledAt: later, keepApprovedCopy: true }),
      ),
    );
  });

  it("a slot whose refresh fails is not saved on", async () => {
    const first = new Date(2027, 0, 14, 10, 0).toISOString();
    vi.mocked(getTimelineRange).mockResolvedValue([row()]);
    vi.mocked(getAccountSlots).mockResolvedValue(answer([], [first]));
    renderWith(day());
    const card = await screen.findByTestId("calendar-post-card");
    await userEvent.click(within(card).getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-reschedule"));
    const form = await screen.findByTestId("quick-reschedule");
    await userEvent.click(await within(form).findByTestId("quick-reschedule-queue-slot"));
    vi.mocked(getAccountSlots).mockRejectedValue(new Error("offline"));
    await userEvent.click(within(form).getByTestId("quick-reschedule-submit"));
    expect(await within(form).findByTestId("quick-reschedule-taken")).toBeInTheDocument();
    expect(updateScheduledPost).not.toHaveBeenCalled();
  });
});
