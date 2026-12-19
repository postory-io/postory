/** Replies to comments in a chat reply: the card the server sends
 * (`reply_offer`) — its comments, editable replies with the network's counter,
 * live price and queue, and the one click that sends — its closed and refused
 * states, and the receipt line of the click (`reply_status`). */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/locales/en.json";
import { ApiError } from "@/services/api";
import { getPublishTasksStatus } from "@/services/publish-tasks";
import { getScheduledPost } from "@/services/scheduled-posts";
import type { ScheduledPost } from "@/types/scheduled-post";
import { transformActionCards, type BackendActionCard } from "@/services/actionCards";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard } from "@/types/session";

import { StudioActionCards, type ReplyCardActions } from "./StudioActionCards";

vi.mock("@/services/publish-tasks", () => ({ getPublishTasksStatus: vi.fn() }));
vi.mock("@/services/scheduled-posts", () => ({ getScheduledPost: vi.fn() }));
const openBuyCredits = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));

const ACCOUNTS: StudioAccountRef[] = [
  { id: "acc-bsky", platform: "bluesky", platform_username: "me.bsky.social", platform_display_name: null, platform_avatar_url: null },
];

function offer(over: Partial<BackendActionCard> = {}): ActionCard {
  return transformActionCards([{
    kind: "reply_offer", offer_id: "r1", expires_at: "2026-11-21T10:10:00Z", connection_id: "acc-bsky", platform: "bluesky",
    account: "Bluesky @me.bsky.social", max_chars: 300, credits_per_reply: 3, credits: 9, code: null, needs_credit: false, dismissed: false,
    replies: [
      { reply_to: "c1", author: "ann.bsky.social", author_name: "Ann", comment: "Love this!", parent_id: "p1", parent_preview: "Tea, brewed slowly.", draft: "Thanks, Ann!", answered: false, issue: null },
      { reply_to: "c2", author: "bob.bsky.social", comment: "Which tea?", parent_id: "p1", parent_preview: "Tea, brewed slowly.", draft: "Sencha.", answered: false, issue: null },
      { reply_to: "c3", author: "cy.bsky.social", comment: "Nice", parent_id: "p2", parent_preview: "Morning walk.", draft: "Thank you!", answered: false, issue: null },
      { reply_to: "c4", author: "dee.bsky.social", comment: "Saw it", parent_id: "p2", parent_preview: "Morning walk.", draft: "", answered: true, issue: null },
    ],
    ...over,
  }])![0];
}

function mount(cards: ActionCard[], { latest = true, sending = null as string | null, spent = new Set<string>(), readOnly = false } = {}) {
  const actions: ReplyCardActions = { send: vi.fn(), dismiss: vi.fn(), cancelQueued: vi.fn() };
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards
        cards={cards} accounts={ACCOUNTS} latest={latest}
        onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={vi.fn()}
        spentOffers={spent} replyActions={readOnly ? undefined : actions} sendingReplyOffer={sending}
      />
    </IntlProvider>,
  );
  return actions;
}

describe("Reply cards", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-11-21T10:00:00Z"));
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.mocked(getPublishTasksStatus).mockReset();
    vi.mocked(getScheduledPost).mockReset();
    openBuyCredits.mockReset();
  });


  it("holds Send while a ticked reply is empty or over the network's limit, and when nothing is ticked", () => {
    mount([offer()]);
    const card = screen.getByTestId("reply-offer-card");
    const send = within(card).getByRole("button", { name: "Send" });
    const fields = within(card).getAllByRole("textbox", { name: "Reply" });
    fireEvent.change(fields[0], { target: { value: "x".repeat(301) } });
    expect(within(card).getByText("301/300")).toBeInTheDocument();
    expect(send).toBeDisabled();
    fireEvent.change(fields[0], { target: { value: "  " } });
    expect(send).toBeDisabled();
    fireEvent.change(fields[0], { target: { value: "ok" } });
    expect(send).toBeEnabled();
    for (const box of within(card).getAllByRole("checkbox")) fireEvent.click(box);
    expect(screen.getByTestId("reply-offer-summary")).toHaveTextContent(/^Nothing ticked$/);
    expect(send).toBeDisabled();
  });

  it("reads Sending while its click's turn runs", () => {
    mount([offer()], { sending: "r1" });
    expect(screen.getByRole("button", { name: "Sending…" })).toBeDisabled();
  });

  it("Cancel asks the server to drop the drafts; a dismissed card is one muted line", () => {
    const actions = mount([offer()]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(actions.dismiss).toHaveBeenCalledWith(expect.objectContaining({ offerId: "r1" }));
    cleanup();
    mount([offer({ dismissed: true })]);
    expect(screen.queryByTestId("reply-offer-card")).toBeNull();
    expect(screen.getByTestId("reply-offer-closed")).toHaveTextContent(/^Replies to comments · @me.bsky.social \(Bluesky\) · cancelled$/);
  });

  it("is live only on the newest reply, and gone once a click spent it", () => {
    mount([offer()], { latest: false });
    expect(screen.getByTestId("reply-offer-closed")).toHaveTextContent(/no longer active$/);
    cleanup();
    mount([offer()], { spent: new Set(["r1"]) });
    expect(screen.queryByTestId("reply-offer-card")).toBeNull();
    expect(screen.queryByTestId("reply-offer-closed")).toBeNull();
  });

  it("turns expired at its time: no Send", async () => {
    mount([offer()]);
    act(() => { vi.advanceTimersByTime(10 * 60 * 1000 + 1); });
    await waitFor(() => expect(screen.getByTestId("reply-offer-expired")).toHaveTextContent(/^This offer expired — ask again$/));
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
  });

  it("a refreshed card says why nothing went, each reply's issue, and offers Buy credits when short", () => {
    mount([offer({
      code: "credit_limit", needs_credit: true,
      replies: [{ reply_to: "c1", author: "ann", comment: "Hi", parent_id: "p1", parent_preview: "Tea", draft: "Hello", answered: false, issue: "too_long" }],
    })]);
    expect(screen.getByTestId("reply-offer-reason")).toHaveTextContent("Not enough credits — nothing was sent.");
    expect(screen.getByText("Too long for this network")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("reply-offer-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith({ neededCredits: 3 });
  });


  it("a fresh offer the balance covers none of ticks nothing: Send off, Buy credits shown", () => {
    mount([offer({ needs_credit: true, covers: 0 })]);
    const card = screen.getByTestId("reply-offer-card");
    expect(screen.getByTestId("reply-offer-short")).toHaveTextContent(/^Your balance covers none of the 3 replies\./);
    expect(within(card).getAllByRole("checkbox").every((b) => b.getAttribute("aria-checked") === "false")).toBe(true);
    expect(within(card).getByRole("button", { name: "Send" })).toBeDisabled();
    expect(screen.getByTestId("reply-offer-buy-credits")).toBeInTheDocument();
  });

  it("a send refused for credits keeps its banner and ticks only what the balance covers", () => {
    mount([offer({ code: "credit_limit", needs_credit: true, covers: 1 })]);
    expect(screen.getByTestId("reply-offer-reason")).toHaveTextContent("Not enough credits — nothing was sent.");
    expect(screen.queryByTestId("reply-offer-short")).toBeNull();
    expect(screen.getAllByRole("checkbox").map((b) => b.getAttribute("aria-checked"))).toEqual(["true", "false", "false"]);
  });


  it("with no sendable reply, Send stays off", () => {
    mount([offer({
      replies: [{ reply_to: "c1", author: "ann", comment: "Hi", parent_id: "p1", parent_preview: "Tea", draft: "Hello", answered: false, issue: "reconnect_required" }],
    })]);
    expect(screen.getByText("Reconnect the channel first")).toBeInTheDocument();
    expect(screen.getByTestId("reply-offer-summary")).toHaveTextContent(/^Nothing ticked$/);
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("an expired click reads as a refusal line", () => {
    mount(transformActionCards([{ kind: "failure", action: "reply_send", code: "offer_expired" }])!);
    expect(screen.getByTestId("reply-refusal-line")).toHaveTextContent(/^This offer expired — ask again$/);
  });

  it("the click's receipt: sent and queued, polled to the reply's link; queued ones cancel by their delivery", async () => {
    vi.mocked(getPublishTasksStatus).mockResolvedValue({
      tasks: [{ task_id: "t1", status: "completed", platform: "bluesky", permalink: "https://bsky.app/profile/me/post/1" }],
    });
    const [status] = transformActionCards([{
      kind: "reply_status", offer_id: "r1", connection_id: "acc-bsky", account: "Bluesky @me.bsky.social", credits: 12, task_ids: ["t1"],
      replies: [
        { reply_to: "c1", post_id: "p-c1", status: "publishing", at: "2026-11-21T10:00:00Z", url: null, code: null },
        { reply_to: "c2", post_id: "p-c2", scheduled_post_id: "s2", status: "queued", at: "2026-11-21T10:01:00Z", url: null, code: null },
        { reply_to: "c3", post_id: "p-c3", scheduled_post_id: "s3", status: "queued", at: "2026-11-21T10:02:00Z", url: null, code: null },
      ],
    }])!;
    vi.mocked(getScheduledPost).mockResolvedValue(row("pending"));
    const actions = mount([status]);
    await waitFor(() => expect(screen.getByTestId("reply-status-line")).toHaveTextContent(/^Sent 1, 2 queuedOpenCancel queued$/));
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", "https://bsky.app/profile/me/post/1");
    fireEvent.click(screen.getByRole("button", { name: "Cancel queued" }));
    expect(actions.cancelQueued).toHaveBeenCalledWith(status, ["s2", "s3"]);
  });

  it("after a reload, a queued reply cancelled since reads cancelled with no Cancel; a failed one says why", async () => {
    vi.mocked(getScheduledPost).mockImplementation(async (id) => {
      if (id === "s2") return row("cancelled");
      throw new ApiError(404, "gone");
    });
    const [status] = transformActionCards([{
      kind: "reply_status", offer_id: "r1", connection_id: "acc-bsky", task_ids: [],
      replies: [
        { reply_to: "c1", post_id: "p-c1", status: "failed", code: "reconnect_required" },
        { reply_to: "c2", post_id: "p-c2", scheduled_post_id: "s2", status: "queued" },
        { reply_to: "c3", post_id: "p-c3", scheduled_post_id: "s3", status: "queued" },
      ],
    }])!;
    mount([status]);
    await waitFor(() => expect(screen.getByTestId("reply-status-line")).toHaveTextContent(/^1 not sent, 2 cancelled/));
    expect(screen.getByTestId("reply-status-why")).toHaveTextContent(/^Reconnect the channel first$/);
    expect(screen.queryByRole("button", { name: "Cancel queued" })).toBeNull();
  });
});

function row(status: ScheduledPost["status"]): ScheduledPost {
  return { status, platformPostUrl: null, failureCode: null } as unknown as ScheduledPost;
}
