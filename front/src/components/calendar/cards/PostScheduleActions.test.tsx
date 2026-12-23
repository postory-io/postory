import { makePost } from "@/test/factories/posts";
import { getPost } from "@/services/posts";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithProviders as render, screen, userEvent, waitFor, within } from "@/test/render";
import { calendarPostItem } from "@/test/factories/calendar";
import { makeScheduledPost } from "@/test/factories/scheduling";
import * as scheduled from "@/services/scheduled-posts";
import { PostScheduleActions } from "./PostScheduleActions";

const gate = vi.hoisted(() => ({ blockWrite: vi.fn(() => false) }));
vi.mock("@/contexts/CalendarGateContext", () => ({ useCalendarGate: () => gate, useOptionalCalendarGate: () => gate }));
vi.mock("@/services/scheduled-posts", () => ({
  cancelDelivery: vi.fn(), deleteScheduledPost: vi.fn(), listPostRows: vi.fn(),
  publishNow: vi.fn(), updateScheduledPost: vi.fn(),
}));
vi.mock("@/services/posts", () => ({ duplicatePost: vi.fn(), unschedulePost: vi.fn(), getPost: vi.fn() }));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const review = vi.hoisted(() => ({ getReviewRequest: vi.fn() }));
vi.mock("@/services/postReview", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/services/postReview")>()),
  getReviewRequest: review.getReviewRequest,
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getPost).mockResolvedValue(makePost());
  gate.blockWrite.mockReturnValue(false);
  review.getReviewRequest.mockResolvedValue(null);
});

async function confirm(label: string) {
  await userEvent.click(screen.getByRole("button", { name: label }));
  const dialog = await screen.findByRole("alertdialog");
  await waitFor(() => expect(within(dialog).getByRole("button", { name: label })).toBeEnabled());
  await userEvent.click(within(dialog).getByRole("button", { name: label }));
}

describe("schedule action policies and dialogs", () => {
  it("keeps the live-parts record, offering Stop the rest instead of Remove", async () => {
    const item = calendarPostItem({ status: "failed", publishedPartCount: 1 });
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      outcome: "cancelled", scheduledPost: makeScheduledPost({ status: "cancelled" }),
      rowsLeft: [makeScheduledPost({ id: item.id, status: "cancelled", publishedPartCount: 1 })],
    });
    const changed = vi.fn();
    render(<PostScheduleActions item={item} onChanged={changed} />);
    expect(screen.queryByRole("button", { name: "Remove post" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Stop the rest" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("1 part is already live on the platform and stay up.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop the rest" }));
    await waitFor(() => expect(changed).toHaveBeenCalledWith({ id: item.id, status: "cancelled" }));
  });

  // One delivery's Cancel is the composer row's call (`cancelDelivery`): the
  // last one going out returns the post to Drafts, an AI app's
  // approved row the same; its name is never "Cancel schedule".
  it("the last channel's Cancel returns the post to Drafts: its cards leave and the change is announced", async () => {
    const item = calendarPostItem({ status: "pending", approvedDelivery: { clientKind: "ai_app", clientLabel: "ChatGPT" } });
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      outcome: "cancelled", scheduledPost: makeScheduledPost({ status: "cancelled" }), rowsLeft: [],
    });
    const { toast } = await import("sonner");
    const changed = vi.fn();
    const event = vi.fn();
    window.addEventListener("postory:publish-batch-finished", event);
    try {
      render(<PostScheduleActions item={item} onChanged={changed} />);
      expect(screen.queryByRole("button", { name: "Cancel schedule" })).toBeNull();
      await userEvent.click(screen.getByRole("button", { name: "Cancel on X" }));
      const dialog = await screen.findByRole("alertdialog");
      expect(dialog).toHaveTextContent("Cancel the delivery on X?");
      expect(dialog).toHaveTextContent("This is the last scheduled channel, so the post moves to Drafts.");
      await userEvent.click(within(dialog).getByRole("button", { name: "Cancel on X" }));
      await waitFor(() => expect(changed).toHaveBeenCalledWith({ id: item.id, postId: item.postId, removed: true }));
      expect(scheduled.cancelDelivery).toHaveBeenCalledWith(item.id, item.postId);
      expect(toast.success).toHaveBeenCalledWith("Cancelled on X — moved to Drafts");
      expect(event).toHaveBeenCalledTimes(1);
      expect(event.mock.calls[0][0].detail).toEqual({ postId: item.postId });
    } finally { window.removeEventListener("postory:publish-batch-finished", event); }
  });

  it("a channel with another still going out is cancelled alone: its row reads cancelled", async () => {
    const item = calendarPostItem({ status: "pending" });
    const sibling = calendarPostItem({ id: "sp-threads", postId: item.postId, status: "pending", socialConnectionPlatform: "threads" });
    vi.mocked(scheduled.cancelDelivery).mockResolvedValue({
      outcome: "cancelled", scheduledPost: makeScheduledPost({ status: "cancelled" }),
      rowsLeft: [makeScheduledPost({ id: item.id, status: "cancelled" }), makeScheduledPost({ id: "sp-threads", status: "pending" })],
    });
    const { toast } = await import("sonner");
    const changed = vi.fn();
    render(<PostScheduleActions item={item} postRows={[item, sibling]} onChanged={changed} />);
    await userEvent.click(screen.getByRole("button", { name: "Cancel on X" }));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("Other channels stay scheduled.");
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel on X" }));
    await waitFor(() => expect(changed).toHaveBeenCalledWith({ id: item.id, status: "cancelled" }));
    expect(scheduled.cancelDelivery).toHaveBeenCalledWith(item.id, item.postId);
    expect(toast.success).toHaveBeenCalledWith("Cancelled on X");
  });

  it.each(["Skip reminder", "Mark as published"])("handles %s by changing reminder status without a dispatch", async (label) => {
    const item = calendarPostItem({ mode: "reminder", status: "reminded" });
    vi.mocked(scheduled.updateScheduledPost).mockResolvedValue(makeScheduledPost());
    const changed = vi.fn();
    render(<PostScheduleActions item={item} onChanged={changed} />);
    expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull();
    await confirm(label);
    const status = label === "Skip reminder" ? "skipped" : "published";
    await waitFor(() => expect(scheduled.updateScheduledPost).toHaveBeenCalledWith(item.id, { status }));
    expect(changed).toHaveBeenCalledWith({ id: item.id, status });
    expect(scheduled.publishNow).not.toHaveBeenCalled();
  });

  it("retries a failed row and announces its delivery change", async () => {
    const item = calendarPostItem({ status: "failed" });
    vi.mocked(scheduled.updateScheduledPost).mockResolvedValue(makeScheduledPost());
    const changed = vi.fn();
    const event = vi.fn();
    window.addEventListener("postory:publish-batch-finished", event);
    try {
      render(<PostScheduleActions item={item} onChanged={changed} />);
      await confirm("Retry");
      await waitFor(() => expect(changed).toHaveBeenCalledWith({ id: item.id, status: "pending" }));
      // With the failure as the dialog showed it: one cancelled or retried in another tab is never re-armed.
      expect(scheduled.updateScheduledPost).toHaveBeenCalledWith(item.id, {
        scheduledAt: expect.any(String),
        keepApprovedCopy: true,
        expectStatus: "failed",
        expectScheduledAt: item.scheduledAt,
      });
      expect(event).toHaveBeenCalledTimes(1);
      expect(event.mock.calls[0][0].detail).toEqual({ postId: item.postId });
    } finally { window.removeEventListener("postory:publish-batch-finished", event); }
  });

  it("Retry of a row approved in an AI app asks the server, which sends it to the composer for review", async () => {
    const { ApiError } = await import("@/services/api");
    const item = calendarPostItem({ status: "failed", approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" } });
    vi.mocked(scheduled.updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "approved", { body: { detail: "approved", code: "approved_copy_review" } }),
    );
    const onOpen = vi.fn();
    render(<PostScheduleActions item={item} onChanged={vi.fn()} onOpen={onOpen} />);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    // keepApprovedCopy: the server never re-arms it, only answers.
    expect(scheduled.updateScheduledPost).toHaveBeenCalledWith(item.id, expect.objectContaining({ keepApprovedCopy: true }));
  });

  it("an approved Retry whose account has another active delivery is refused, and the composer stays shut", async () => {
    const { ApiError } = await import("@/services/api");
    const { toast } = await import("sonner");
    const item = calendarPostItem({ status: "failed", approvedDelivery: { clientKind: "ai_app", clientLabel: "Claude" } });
    vi.mocked(scheduled.updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "This account already has another active delivery for this post. Cancel one delivery first.", {
        body: { detail: "This account already has another active delivery for this post. Cancel one delivery first." },
      }),
    );
    const onOpen = vi.fn();
    render(<PostScheduleActions item={item} onChanged={vi.fn()} onOpen={onOpen} />);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't retry post", expect.anything()));
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("a Retry of a row changed since it was read says so and reads the calendar again", async () => {
    const { ApiError } = await import("@/services/api");
    const { toast } = await import("sonner");
    const item = calendarPostItem({ status: "failed" });
    vi.mocked(scheduled.updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "changed", { body: { detail: "changed", code: "delivery_changed" } }),
    );
    const changed = vi.fn();
    render(<PostScheduleActions item={item} onChanged={changed} />);
    await confirm("Retry");
    await waitFor(() => expect(changed).toHaveBeenCalledWith());
    expect(toast).toHaveBeenCalledWith("This post changed in the meantime — the calendar is up to date now");
  });

  it("an accepted Publish now says it is publishing, never that it went out (review CALENDAR-04)", async () => {
    const { toast } = await import("sonner");
    const item = calendarPostItem({ status: "pending", socialConnectionPlatform: "x", socialConnectionUsername: "alice" });
    const changed = vi.fn();
    render(<PostScheduleActions item={item} onChanged={changed} />);
    await confirm("Publish now");
    await waitFor(() => expect(changed).toHaveBeenCalledWith({ id: item.id, status: "publishing" }));
    expect(toast.success).toHaveBeenCalledExactlyOnceWith("Publishing to @alice…");
  });

  it("Publish now keeps an AI app's approved copy: a refusal opens the composer to review it", async () => {
    const { ApiError } = await import("@/services/api");
    const item = calendarPostItem({ status: "pending" });
    vi.mocked(scheduled.publishNow).mockRejectedValueOnce(
      new ApiError(409, "approved", { body: { detail: "approved", code: "approved_copy_review" } }),
    );
    const onOpen = vi.fn();
    render(<PostScheduleActions item={item} onChanged={vi.fn()} onOpen={onOpen} />);
    await confirm("Publish now");
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(scheduled.publishNow).toHaveBeenCalledWith(item.id, { keepApprovedCopy: true });
  });

  // Its card's ⋯ menu returns such a post to Drafts (useCardDelete); the row has no arrow of its own.
  it("a cancelled row offers no Move to Drafts of its own", () => {
    render(<PostScheduleActions item={calendarPostItem({ status: "cancelled" })} onChanged={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Move to Drafts" })).toBeNull();
  });

  it("a Retry the server refuses on approved copy says to review it and opens the composer", async () => {
    const { ApiError } = await import("@/services/api");
    const { toast } = await import("sonner");
    // A stale card: the row was approved elsewhere since it was read.
    const item = calendarPostItem({ status: "failed" });
    vi.mocked(scheduled.updateScheduledPost).mockRejectedValueOnce(
      new ApiError(409, "approved", { body: { detail: "approved", code: "approved_copy_review" } }),
    );
    const onOpen = vi.fn();
    render(<PostScheduleActions item={item} onChanged={vi.fn()} onOpen={onOpen} />);
    await confirm("Retry");
    await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
    expect(toast).toHaveBeenCalledWith("Open the post to review the copy before retrying");
  });

  it("gates writes before opening a confirmation or calling a service", async () => {
    gate.blockWrite.mockReturnValue(true);
    render(<PostScheduleActions item={calendarPostItem()} />);
    await userEvent.click(screen.getByRole("button", { name: "Publish now" }));
    expect(gate.blockWrite).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(scheduled.publishNow).not.toHaveBeenCalled();
  });

  // A group card's per-account Publish now read the approval while
  // the card did not count itself busy, and a hover peek opened over the confirm.
  it("Publish now tells its card the flow is on from the approval read until its confirm closes", async () => {
    let answer!: (value: unknown) => void;
    review.getReviewRequest.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const flow = vi.fn();
    render(<PostScheduleActions item={calendarPostItem({ status: "pending" })} onChanged={vi.fn()} onPublishFlowChange={flow} />);

    await userEvent.click(screen.getByRole("button", { name: "Publish now" }));
    await waitFor(() => expect(flow).toHaveBeenLastCalledWith(true));

    answer({ status: "waiting", changed_since: false, decided_at: null });
    const asks = await screen.findByTestId("client-review-confirm");
    await userEvent.click(within(asks).getByTestId("client-review-confirm-continue"));
    expect(await screen.findByText("Publish now?")).toBeInTheDocument();
    expect(flow).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getByRole("button", { name: "Keep scheduled" }));
    await waitFor(() => expect(flow).toHaveBeenLastCalledWith(false));
    expect(flow).toHaveBeenCalledTimes(2);
    expect(scheduled.publishNow).not.toHaveBeenCalled();
  });
});



