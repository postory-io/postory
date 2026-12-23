/**
 * The grids as a whole: a failed read says so with a retry (never an empty
 * calendar that reads as "nothing planned"), a post on several accounts is
 * one card, a full Month day opens the rest in a popover with "Open day", and
 * moving a card — by pointer or keyboard — jumps it at once, writes once (a
 * group in one plan), rolls back with the server's reason when refused, and
 * offers Undo. A card's peek opens on a resting pointer and closes on leave.
 */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { calendarPostItem, draftItem, publishedPost } from "@/test/factories/calendar";
import { makePost } from "@/test/factories/posts";
import { fireToastAction } from "@/test/fakes/toast";
import { getTimelineRange } from "@/services/calendarTimeline";
import { getScheduledPost, publishNow, updateDeliveryPlan, updateScheduledPost } from "@/services/scheduled-posts";
import { getPost, updatePost } from "@/services/posts";
import { getReviewRequest } from "@/services/postReview";
import { ApiError } from "@/services/api";
import type { CalendarPostItem } from "@/types/calendar";

import { CalendarViews } from "./CalendarViews";
import { PEEK_DELAY_MS } from "./cards/CalendarPostCard";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false, blockDraft: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false, blockDraft: () => false }),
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
  publishNow: vi.fn(async () => ({})),
}));
vi.mock("@/services/postReview", async (orig) => ({
  ...(await orig<typeof import("@/services/postReview")>()),
  getReviewRequest: vi.fn(),
}));
vi.mock("@/services/posts", async (orig) => ({
  ...(await orig<typeof import("@/services/posts")>()),
  updatePost: vi.fn(async () => ({})),
  getPost: vi.fn(),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

/** A month well in the future, so no cell is past. */
const DAY = "2027-01-13";
const AT = "2027-01-13T09:00:00.000Z";

function views(view: "month" | "week", onViewChange = vi.fn(), onCurrentDateChange = vi.fn()) {
  return (
    <CalendarViews
      scope="all"
      view={view}
      onViewChange={onViewChange}
      onAddPostAt={() => {}}
      onEditPost={() => {}}
      currentDate={new Date(2027, 0, 13)}
      onCurrentDateChange={onCurrentDateChange}
      statusFilter="all"
    />
  );
}

const row = (o: Partial<CalendarPostItem>) =>
  calendarPostItem({ date: DAY, startTime: "10:00:00", scheduledAt: AT, ...o });

/** One post on X, Threads and Bluesky at one instant. */
const group = () => [
  row({ id: "sp-x", postId: "p1", socialConnectionPlatform: "x" }),
  row({ id: "sp-t", postId: "p1", socialConnectionPlatform: "threads" }),
  row({ id: "sp-b", postId: "p1", socialConnectionPlatform: "bluesky" }),
];

beforeEach(() => vi.clearAllMocks());

describe("a failed read", () => {
  it("says the calendar couldn't load, and Retry reads it again", async () => {
    vi.mocked(getTimelineRange).mockRejectedValueOnce(new Error("boom")).mockResolvedValue(group());
    renderWith(views("month"));
    expect(await screen.findByText("Couldn't load your calendar")).toBeInTheDocument();
    expect(screen.queryByTestId("calendar-month-grid")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("calendar-month-grid")).toBeInTheDocument();
    expect(screen.queryByText("Couldn't load your calendar")).toBeNull();
    expect(getTimelineRange).toHaveBeenCalledTimes(2);
  });
});

describe("a window too big to read whole", () => {
  it("says so above the grid instead of dropping cards unseen", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue(Object.assign([row({ id: "solo", postId: "p2" })], { truncated: true }));
    renderWith(views("week"));
    expect(await screen.findByTestId("calendar-truncated")).toHaveTextContent(
      "Too many posts to show — narrow the range or filter by channel",
    );
  });
});

describe("grouped cards", () => {
  it("draws one card for a post on three accounts, in Week and Month", async () => {
    for (const view of ["week", "month"] as const) {
      vi.mocked(getTimelineRange).mockResolvedValue(group());
      const { unmount } = renderWith(views(view));
      const cards = await screen.findAllByTestId("calendar-post-card");
      expect(cards).toHaveLength(1);
      expect(cards[0]).toHaveAttribute("data-row-ids", "sp-x sp-t sp-b");
      unmount();
    }
  });

});

/** The card in the slot of `date` (and `hour` in Week/Day). */
function slot(date: string, hour?: number) {
  const h = hour === undefined ? "" : `[data-hour="${hour}"]`;
  return document.querySelector(`[data-testid="calendar-slot"][data-date="${date}"]${h}`) as HTMLElement;
}

/** Space picks the focused card up, the keys move it, Enter drops it. */
async function keyboardMove(card: HTMLElement, keys: string) {
  card.focus();
  await userEvent.keyboard(" ");
  await userEvent.keyboard(keys);
}

describe("moving a card", () => {
  it("a group moved a day by keyboard moves every account in one plan write", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue(group());
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}");
    // The ghost says where it lands before the drop.
    expect(within(slot("2027-01-14")).getByTestId("calendar-drop-ghost")).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(updateDeliveryPlan).toHaveBeenCalledTimes(1));
    const [postId, body] = vi.mocked(updateDeliveryPlan).mock.calls[0];
    expect(postId).toBe("p1");
    expect(body.update.map((u) => u.scheduledPostId).sort()).toEqual(["sp-b", "sp-t", "sp-x"]);
    expect(new Set(body.update.map((u) => u.scheduledAt))).toEqual(new Set(["2027-01-14T09:00:00.000Z"]));
    expect(updateScheduledPost).not.toHaveBeenCalled();
  });

  it("jumps at once, and Undo sends the old time back", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    let land!: () => void;
    vi.mocked(updateScheduledPost).mockImplementationOnce(
      () => new Promise((resolve) => (land = () => resolve({ postId: "p2" } as never))),
    );
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{ArrowRight}{Enter}");
    // Optimistic: the card is in the new day while the write is still out.
    // With the row as the calendar read it: one cancelled or moved in another tab since is refused.
    expect(updateScheduledPost).toHaveBeenCalledWith("solo", {
      scheduledAt: "2027-01-15T09:00:00.000Z",
      keepApprovedCopy: true,
      expectStatus: "pending", expectScheduledAt: AT,
    });
    expect(within(slot("2027-01-15")).getByTestId("calendar-post-card")).toBeInTheDocument();
    expect(within(slot(DAY)).queryByTestId("calendar-post-card")).toBeNull();
    act(() => land());
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    const [message, options] = vi.mocked(toast.success).mock.calls.at(-1)!;
    expect(message).toMatch(/^Moved to /);
    expect(options).toMatchObject({ duration: 6000, action: { label: "Undo" } });
    expect(options).toMatchObject({ id: "calendar-move-undo" });
    // Undo is one conditional write: back only while still pending at the moved-to time.
    fireToastAction(vi.mocked(toast.success));
    await waitFor(() =>
      expect(updateScheduledPost).toHaveBeenLastCalledWith("solo", {
        scheduledAt: AT,
        keepApprovedCopy: true,
        expectStatus: "pending",
        expectScheduledAt: "2027-01-15T09:00:00.000Z",
      }),
    );
    expect(getScheduledPost).not.toHaveBeenCalled();
    expect(updateDeliveryPlan).not.toHaveBeenCalled();
  });

  it("a card with its write on the way shows it is saving and does not move again", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    let land!: () => void;
    vi.mocked(updateScheduledPost).mockImplementationOnce(
      () => new Promise((resolve) => (land = () => resolve({ postId: "p2" } as never))),
    );
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    const moved = within(slot("2027-01-14")).getByTestId("calendar-post-card");
    expect(moved).toHaveAttribute("data-saving", "true");
    expect(moved).toHaveAttribute("aria-busy", "true");
    // A second pick-up while the first write is out does nothing.
    await keyboardMove(moved, "{ArrowRight}{Enter}");
    expect(updateScheduledPost).toHaveBeenCalledTimes(1);
    act(() => land());
    await waitFor(() => expect(within(slot("2027-01-14")).getByTestId("calendar-post-card")).not.toHaveAttribute("data-saving"));
  });

  it("a group's Undo is one plan write with every row's expected time: all back or none", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue(group());
    const { toast } = await import("sonner");
    renderWith(views("month"));
    await keyboardMove(await screen.findByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    vi.mocked(updateDeliveryPlan).mockRejectedValueOnce(
      new ApiError(409, "This delivery changed in the meantime. Reload to see it.", {
        body: { detail: "This delivery changed in the meantime. Reload to see it.", code: "delivery_changed", status: "cancelled" },
      }),
    );
    fireToastAction(vi.mocked(toast.success));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Couldn't undo — the post changed"));
    expect(updateDeliveryPlan).toHaveBeenCalledTimes(2);
    const [, body] = vi.mocked(updateDeliveryPlan).mock.calls[1];
    expect(body.keepApprovedCopy).toBe(true);
    expect(body.update).toHaveLength(3);
    for (const u of body.update) {
      expect(u).toMatchObject({ scheduledAt: AT, expectStatus: "pending", expectScheduledAt: "2027-01-14T09:00:00.000Z" });
    }
    // No row read first: the server checks every row under its locks.
    expect(getScheduledPost).not.toHaveBeenCalled();
  });

  it("Undo of a row someone cancelled meanwhile is refused by the server and says the post changed", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    const { toast } = await import("sonner");
    renderWith(views("month"));
    await keyboardMove(await screen.findByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "This delivery changed in the meantime. Reload to see it.", {
        body: { detail: "This delivery changed in the meantime. Reload to see it.", code: "delivery_changed", status: "cancelled" },
      }),
    );
    const reads = vi.mocked(getTimelineRange).mock.calls.length;
    fireToastAction(vi.mocked(toast.success));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Couldn't undo — the post changed"));
    await waitFor(() => expect(vi.mocked(getTimelineRange).mock.calls.length).toBeGreaterThan(reads));
  });

  it("a move the server refuses to re-arm on approved copy opens the composer to review it", async () => {
    const onEditPost = vi.fn();
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "This delivery was approved in an AI app. Open the post to review the copy before retrying.", {
        body: { detail: "approved", code: "approved_copy_review" },
      }),
    );
    const { toast } = await import("sonner");
    renderWith(
      <CalendarViews
        scope="all"
        view="month"
        onViewChange={vi.fn()}
        onAddPostAt={() => {}}
        onEditPost={onEditPost}
        currentDate={new Date(2027, 0, 13)}
        onCurrentDateChange={vi.fn()}
        statusFilter="all"
      />,
    );
    await keyboardMove(await screen.findByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Open the post to review the copy before retrying"));
    expect(onEditPost).toHaveBeenCalledWith(expect.objectContaining({ id: "solo" }));
    expect(within(slot(DAY)).getByTestId("calendar-post-card")).toBeInTheDocument();
  });

  it("a re-armed failed row offers no Undo: a time-only write would leave it armed", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "f1", postId: "p2", status: "failed" })]);
    const { toast } = await import("sonner");
    renderWith(views("month"));
    await keyboardMove(await screen.findByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    const [, options] = vi.mocked(toast.success).mock.calls.at(-1)!;
    expect((options as { action?: unknown }).action).toBeUndefined();
  });

  it("a refused move reads the window again, so a row that just published shows as it is", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(new ApiError(409, "Already published"));
    renderWith(views("month"));
    await screen.findByTestId("calendar-post-card");
    const reads = vi.mocked(getTimelineRange).mock.calls.length;
    await keyboardMove(screen.getByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    await waitFor(() => expect(vi.mocked(getTimelineRange).mock.calls.length).toBeGreaterThan(reads));
  });

  it("a read already under way when a card moves never puts it back", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("month"));
    await screen.findByTestId("calendar-post-card");
    // A background read starts and answers with the card where it was, after the move.
    let answer: ((r: CalendarPostItem[]) => void) | undefined;
    vi.mocked(getTimelineRange).mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const reads = vi.mocked(getTimelineRange).mock.calls.length;
    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(vi.mocked(getTimelineRange).mock.calls.length).toBe(reads + 1), { timeout: 3000 });
    let land!: () => void;
    vi.mocked(updateScheduledPost).mockImplementationOnce(
      () => new Promise((resolve) => (land = () => resolve({ postId: "p2" } as never))),
    );
    await keyboardMove(screen.getByTestId("calendar-post-card"), "{ArrowRight}{Enter}");
    act(() => answer!([row({ id: "solo", postId: "p2" })]));
    await act(async () => {});
    expect(within(slot("2027-01-14")).getByTestId("calendar-post-card")).toBeInTheDocument();
    act(() => land());
  });

  it("a refused move puts the card back and says the server's reason", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(new ApiError(409, "Reconnect @tester before scheduling"));
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't reschedule post", { description: "Reconnect @tester before scheduling" }));
    expect(within(slot(DAY)).getByTestId("calendar-post-card")).toBeInTheDocument();
    expect(within(slot("2027-01-14")).queryByTestId("calendar-post-card")).toBeNull();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("a plan limit leaves the upgrade dialog to say it: no toast", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(new ApiError(429, { code: "scheduled_posts_limit" }));
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    await waitFor(() => expect(updateScheduledPost).toHaveBeenCalled());
    await waitFor(() => expect(within(slot(DAY)).getByTestId("calendar-post-card")).toBeInTheDocument());
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("Esc puts a picked-up card back with no write", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{ArrowRight}");
    expect(screen.getByTestId("calendar-drop-ghost")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("calendar-drop-ghost")).toBeNull();
    expect(updateScheduledPost).not.toHaveBeenCalled();
  });

  it("the arrows step 15 minutes in Week, and the ghost names the time", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    const start = new Date(AT);
    await keyboardMove(card, "{ArrowDown}{ArrowDown}");
    const at = new Date(start.getTime() + 30 * 60_000);
    const ghost = within(slot(DAY, at.getHours())).getByTestId("calendar-drop-ghost");
    expect(ghost.textContent).toContain(`:${String(at.getMinutes()).padStart(2, "0")}`);
    await userEvent.keyboard("{Enter}");
    await waitFor(() =>
      expect(updateScheduledPost).toHaveBeenCalledWith("solo", { scheduledAt: at.toISOString(), keepApprovedCopy: true, expectStatus: "pending", expectScheduledAt: AT }),
    );
  });

  it("a draft moves its date through the post", async () => {
    const d = draftItem({ postId: "pd", date: DAY, startTime: "10:00:00", scheduledAt: AT });
    vi.mocked(getTimelineRange).mockResolvedValue([d]);
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    // Only while it is still a draft: the server refuses a stale card (409 post_status_changed).
    await waitFor(() =>
      expect(updatePost).toHaveBeenCalledWith("pd", {
        eventDate: "2027-01-14T09:00:00.000Z",
        expectStatus: "draft",
        // And only at the date it was read: another tab's move is never overwritten.
        expectEventDate: AT,
      }),
    );
    expect(updateScheduledPost).not.toHaveBeenCalled();
  });

  it("a draft's Undo writes its date back only while it is still at the moved-to date", async () => {
    const d = draftItem({ postId: "pd", date: DAY, startTime: "10:00:00", scheduledAt: AT });
    vi.mocked(getTimelineRange).mockResolvedValue([d]);
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    await waitFor(() => expect(toast.success).toHaveBeenCalled());
    fireToastAction(vi.mocked(toast.success));
    await waitFor(() =>
      expect(updatePost).toHaveBeenLastCalledWith("pd", {
        eventDate: AT,
        expectStatus: "draft",
        expectEventDate: "2027-01-14T09:00:00.000Z",
      }),
    );
    // The server checks it under the post lock: no read first.
    expect(getPost).not.toHaveBeenCalled();
  });

  it("a move of a row changed in another tab goes back, says so and reads again", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "changed", { body: { detail: "changed", code: "delivery_changed", status: "cancelled" } }),
    );
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    const reads = vi.mocked(getTimelineRange).mock.calls.length;
    await keyboardMove(card, "{ArrowRight}{Enter}");
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("This post changed in the meantime — the calendar is up to date now"),
    );
    expect(within(slot(DAY)).getByTestId("calendar-post-card")).toBeInTheDocument();
    await waitFor(() => expect(vi.mocked(getTimelineRange).mock.calls.length).toBeGreaterThan(reads));
  });

  it("a stale draft card that was scheduled meanwhile goes back, says so and reads again", async () => {
    const d = draftItem({ postId: "pd", date: DAY, startTime: "10:00:00", scheduledAt: AT });
    vi.mocked(getTimelineRange).mockResolvedValue([d]);
    vi.mocked(updatePost).mockRejectedValueOnce(
      new ApiError(409, "This post changed in the meantime. Reload to see it.", {
        body: { detail: "This post changed in the meantime. Reload to see it.", code: "post_status_changed", status: "scheduled" },
      }),
    );
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    const reads = vi.mocked(getTimelineRange).mock.calls.length;
    await keyboardMove(card, "{ArrowRight}{Enter}");
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("This post changed and is no longer a draft — the calendar is up to date now"),
    );
    expect(within(slot(DAY)).getByTestId("calendar-post-card")).toBeInTheDocument();
    await waitFor(() => expect(vi.mocked(getTimelineRange).mock.calls.length).toBeGreaterThan(reads));
  });

  it("a published card never moves: it says Duplicate instead", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([publishedPost(undefined, { date: DAY, startTime: "10:00:00", scheduledAt: AT })]);
    const { toast } = await import("sonner");
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowRight}{Enter}");
    expect(toast).toHaveBeenCalledWith("Published posts can't move — Duplicate instead");
    expect(screen.queryByTestId("calendar-drop-ghost")).toBeNull();
    expect(updateScheduledPost).not.toHaveBeenCalled();
  });

  it("a pointer drag in Week takes the minute from where it is in the hour", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    const target = slot("2027-01-15", 16);
    target.getBoundingClientRect = () => ({ top: 100, left: 0, height: 80, width: 120, bottom: 180, right: 120, x: 0, y: 100, toJSON: () => ({}) });
    const elementsFromPoint = vi.fn(() => [target]);
    Object.defineProperty(document, "elementsFromPoint", { value: elementsFromPoint, configurable: true });
    try {
      fireEvent.mouseDown(card, { clientX: 10, clientY: 10, button: 0 });
      fireEvent.mouseMove(document, { clientX: 30, clientY: 30 });
      fireEvent.mouseMove(window, { clientX: 60, clientY: 145 });
      // 45 px into an 80 px hour: the 30-minute quarter.
      const ghost = await within(target).findByTestId("calendar-drop-ghost");
      expect(ghost.textContent).toMatch(/4:30/);
      expect(screen.getByTestId("calendar-move-overlay")).toBeInTheDocument();
      fireEvent.mouseUp(document, { clientX: 60, clientY: 145 });
      await waitFor(() =>
        expect(updateScheduledPost).toHaveBeenCalledWith("solo", {
          scheduledAt: new Date(2027, 0, 15, 16, 30).toISOString(),
          keepApprovedCopy: true,
          expectStatus: "pending", expectScheduledAt: AT,
        }),
      );
    } finally {
      delete (document as { elementsFromPoint?: unknown }).elementsFromPoint;
    }
  });
});

describe("a past target", () => {
  afterEach(() => vi.useRealTimers());

  it("shows a striped Past and refuses the drop", async () => {
    // Only the clock is fixed: noon on the grid's Wednesday.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2027, 0, 13, 12, 0));
    const at = new Date(2027, 0, 14, 10, 0);
    vi.mocked(getTimelineRange).mockResolvedValue([
      row({ id: "solo", postId: "p2", date: "2027-01-14", startTime: "10:00:00", scheduledAt: at.toISOString() }),
    ]);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    await keyboardMove(card, "{ArrowLeft}");
    const past = slot(DAY, 10);
    expect(within(past).getByTestId("calendar-drop-past")).toHaveTextContent("Past");
    expect(past).toHaveAttribute("data-dragover", "false");
    await userEvent.keyboard("{Enter}");
    expect(within(past).getByTestId("calendar-drop-past")).toBeInTheDocument();
    expect(updateScheduledPost).not.toHaveBeenCalled();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("calendar-drop-past")).toBeNull();
  });

  it("a pointer held on a quarter until it passes is refused at the release, never sent later (Codex, G)", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2027, 0, 13, 9, 29, 0));
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    const { toast } = await import("sonner");
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    const target = slot(DAY, 9);
    target.getBoundingClientRect = () => ({ top: 100, left: 0, height: 80, width: 120, bottom: 180, right: 120, x: 0, y: 100, toJSON: () => ({}) });
    Object.defineProperty(document, "elementsFromPoint", { value: vi.fn(() => [target]), configurable: true });
    try {
      fireEvent.mouseDown(card, { clientX: 10, clientY: 10, button: 0 });
      fireEvent.mouseMove(document, { clientX: 30, clientY: 30 });
      // 45 px into an 80 px hour: 9:30, still a minute ahead.
      fireEvent.mouseMove(window, { clientX: 60, clientY: 145 });
      expect((await within(target).findByTestId("calendar-drop-ghost")).textContent).toMatch(/9:30/);
      vi.setSystemTime(new Date(2027, 0, 13, 9, 30, 1));
      fireEvent.mouseUp(document, { clientX: 60, clientY: 145 });
      await waitFor(() => expect(toast).toHaveBeenCalledWith("That time just passed"));
      expect(updateScheduledPost).not.toHaveBeenCalled();
    } finally {
      delete (document as { elementsFromPoint?: unknown }).elementsFromPoint;
    }
  });
});

describe("a card's peek", () => {
  afterEach(() => vi.useRealTimers());

  it("opens after the pointer rests, shows the whole post and its accounts, and closes on leave", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue(group());
    // A scheduled card reads its own delivery: this account's copy, not the parent post's.
    vi.mocked(getScheduledPost).mockResolvedValue({
      id: "sp-x",
      postContent: "The whole first part, longer than any card shows",
      postParts: ["The whole first part, longer than any card shows", "Part two"],
      postMedia: [],
      postSegments: [
        { content: "The whole first part, longer than any card shows", media: [] },
        { content: "Part two", media: [] },
      ],
      approvedDelivery: null,
    } as never);
    vi.mocked(getPost).mockResolvedValue({ id: "p1", content: "The parent's other copy", segments: [], media: [] } as never);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    vi.useFakeTimers();
    fireEvent.pointerEnter(card, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(PEEK_DELAY_MS - 50));
    expect(screen.queryByTestId("post-peek")).toBeNull();
    act(() => vi.advanceTimersByTime(60));
    vi.useRealTimers();
    const peek = await screen.findByTestId("post-peek");
    expect(await within(peek).findByText("Part two")).toBeInTheDocument();
    expect(within(peek).getByText("The whole first part, longer than any card shows")).toBeInTheDocument();
    expect(within(peek).queryByText("The parent's other copy")).toBeNull();
    expect(getPost).not.toHaveBeenCalled();
    expect(within(within(peek).getByTestId("post-peek-accounts")).getAllByRole("listitem")).toHaveLength(3);
    expect(within(peek).getByTestId("post-peek-reschedule")).toBeInTheDocument();
    expect(within(peek).getByTestId("post-peek-delete")).toHaveTextContent("Cancel schedule");

    fireEvent.pointerLeave(card, { pointerType: "mouse" });
    await waitFor(() => expect(screen.queryByTestId("post-peek")).toBeNull());
  });

  it("P on a card whose peek is already open puts the focus in it, on a Ukrainian layout too", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(getScheduledPost).mockResolvedValue({
      id: "solo",
      postContent: "Copy",
      postParts: ["Copy"],
      postMedia: [],
      postSegments: [{ content: "Copy", media: [] }],
      approvedDelivery: null,
    } as never);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    vi.useFakeTimers();
    fireEvent.pointerEnter(card, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(PEEK_DELAY_MS + 10));
    vi.useRealTimers();
    const peek = await screen.findByTestId("post-peek");
    card.focus();
    // The physical P key on a Ukrainian layout types "…".
    fireEvent.keyDown(card, { key: "з", code: "KeyP" });
    await waitFor(() => expect(peek.closest("[data-testid=post-peek-popover]")?.contains(document.activeElement)).toBe(true));
  });

  it("a Publish-now delivery shows the card's excerpt of what went out, said to be one, never the edited parent", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([
      publishedPost(undefined, {
        ...row({}),
        id: "direct:t1",
        postId: "p9",
        delivery: "direct",
        contentPreview: "Copy A as it went out",
      }),
    ]);
    vi.mocked(getPost).mockResolvedValue({ id: "p9", content: "Copy B, edited after", segments: [], media: [] } as never);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    vi.useFakeTimers();
    fireEvent.pointerEnter(card, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(PEEK_DELAY_MS + 10));
    vi.useRealTimers();
    const peek = await screen.findByTestId("post-peek");
    expect(within(peek).getByTestId("post-peek-partial")).toHaveTextContent("Preview of the published text");
    expect(within(peek).getByText("Copy A as it went out")).toBeInTheDocument();
    expect(within(peek).queryByText("Copy B, edited after")).toBeNull();
    expect(getPost).not.toHaveBeenCalled();
    expect(getScheduledPost).not.toHaveBeenCalled();
  });

  // A Month row has no "⋯" of its own, so its peek offers Publish now itself.
  it("a Month row's peek publishes its one delivery now, through its confirm, the peek shut meanwhile", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    vi.mocked(getScheduledPost).mockReturnValue(new Promise(() => {}));
    vi.mocked(getPost).mockResolvedValue(makePost({ id: "p2" }));
    vi.mocked(getReviewRequest).mockResolvedValue(null);
    renderWith(views("month"));
    const card = await screen.findByTestId("calendar-post-card");
    expect(within(card).queryByTestId("card-actions-trigger")).toBeNull();
    vi.useFakeTimers();
    fireEvent.pointerEnter(card, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(PEEK_DELAY_MS + 10));
    vi.useRealTimers();
    await userEvent.click(await screen.findByTestId("post-peek-publish-now"));
    const confirm = await screen.findByRole("alertdialog");
    expect(screen.queryByTestId("post-peek")).toBeNull();
    const go = within(confirm).getByRole("button", { name: "Publish now" });
    await waitFor(() => expect(go).toBeEnabled());
    await userEvent.click(go);
    await waitFor(() => expect(publishNow).toHaveBeenCalledWith("solo", { keepApprovedCopy: true }));
  });

  it("does not open while the menu is open", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    await userEvent.click(within(card).getByTestId("card-actions-trigger"));
    expect(await screen.findByTestId("card-actions-menu")).toBeInTheDocument();
    vi.useFakeTimers();
    fireEvent.pointerEnter(card, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(PEEK_DELAY_MS * 2));
    vi.useRealTimers();
    expect(screen.queryByTestId("post-peek")).toBeNull();
  });

  it("the menu's Reschedule… moves the card from a small date and time form", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([row({ id: "solo", postId: "p2" })]);
    renderWith(views("week"));
    const card = await screen.findByTestId("calendar-post-card");
    await userEvent.click(within(card).getByTestId("card-actions-trigger"));
    await userEvent.click(await screen.findByTestId("card-menu-reschedule"));
    const form = await screen.findByTestId("quick-reschedule");
    fireEvent.change(within(form).getByTestId("quick-reschedule-date"), { target: { value: "2027-01-16" } });
    fireEvent.change(within(form).getByTestId("quick-reschedule-time"), { target: { value: "08:45" } });
    await userEvent.click(within(form).getByTestId("quick-reschedule-submit"));
    await waitFor(() =>
      expect(updateScheduledPost).toHaveBeenCalledWith("solo", {
        scheduledAt: new Date(2027, 0, 16, 8, 45).toISOString(),
        keepApprovedCopy: true,
        expectStatus: "pending", expectScheduledAt: AT,
      }),
    );
    await waitFor(() => expect(screen.queryByTestId("quick-reschedule")).toBeNull());
  });
});

describe("a full Month day", () => {
  it("shows four cards and opens the rest in a popover with Open day", async () => {
    const six = Array.from({ length: 6 }, (_, i) =>
      row({ id: `sp-${i}`, postId: `p-${i}`, startTime: `1${i}:00:00` }),
    );
    vi.mocked(getTimelineRange).mockResolvedValue(six);
    const onViewChange = vi.fn();
    const onCurrentDateChange = vi.fn();
    renderWith(views("month", onViewChange, onCurrentDateChange));
    const cell = (await screen.findAllByTestId("calendar-post-card"))[0].closest('[data-testid="calendar-slot"]') as HTMLElement;
    expect(within(cell).getAllByTestId("calendar-post-card")).toHaveLength(4);
    await userEvent.click(within(cell).getByTestId("calendar-more-posts"));
    const popover = await screen.findByTestId("calendar-more-posts-popover");
    expect(within(popover).getAllByTestId("calendar-post-card")).toHaveLength(6);
    await userEvent.click(within(popover).getByTestId("calendar-open-day"));
    expect(onViewChange).toHaveBeenCalledWith("day");
    expect(onCurrentDateChange.mock.calls[0][0].getDate()).toBe(13);
  });
});
