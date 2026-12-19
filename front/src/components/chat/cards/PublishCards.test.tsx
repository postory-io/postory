/** Publish now in a Studio reply: the one confirmation card —
 * live only on the newest reply until it expires, gone once a click spent it —
 * the click's status lines polled to Published or why not, and a refusal line.
 * Read from the session payload's `cards`, never from the reply's words. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PublishTaskContextType } from "@/components/post/publishing/publishingContext";
import type { usePlanItemEditor } from "@/components/studio/workspace/usePlanItemEditor";
import { ApiError } from "@/services/api";
import enMessages from "@/locales/en.json";
import { getPublishFailures, getPublishTasksStatus, type PublishBatchResponse, type PublishTaskStatus, type PublishTasksStatusResponse } from "@/services/publish-tasks";
import { getScheduledPost, updateScheduledPost } from "@/services/scheduled-posts";
import { transformActionCards } from "@/services/actionCards";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { ActionCard } from "@/types/session";

import { receiptKey, StudioActionCards } from "./StudioActionCards";

const review = vi.hoisted(() => ({ openItem: vi.fn<ReturnType<typeof usePlanItemEditor>["openItem"]>() }));
vi.mock("@/components/studio/workspace/usePlanItemEditor", () => ({
  usePlanItemEditor: () => ({ openItem: review.openItem, modal: null }),
}));
const publish = vi.hoisted(() => ({ dispatchBatch: vi.fn<PublishTaskContextType["dispatchBatch"]>() }));
vi.mock("@/components/PublishTaskProvider", async (original) => ({
  ...await original<typeof import("@/components/PublishTaskProvider")>(),
  usePublishTask: () => ({ dispatchBatch: publish.dispatchBatch }),
}));
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
const reconnectChannel = vi.hoisted(() => vi.fn());
vi.mock("@/components/connectors/reconnect", () => ({ reconnectChannel }));
vi.mock("@/services/publish-tasks", () => ({ getPublishTasksStatus: vi.fn(), getPublishFailures: vi.fn() }));
vi.mock("@/services/scheduled-posts", () => ({ getScheduledPost: vi.fn(), updateScheduledPost: vi.fn() }));

const ACCOUNTS: StudioAccountRef[] = [
  { id: "acc-x", platform: "x", platform_username: "me", platform_display_name: null, platform_avatar_url: null },
  { id: "acc-bsky", platform: "bluesky", platform_username: "me.bsky.social", platform_display_name: null, platform_avatar_url: null },
];

const [OFFER] = transformActionCards([{
  kind: "publish_offer", offer_id: "o1", post_id: "d1", session_post_id: "p1", connection_ids: ["acc-x", "acc-bsky"],
  preview: "Tea, brewed slowly.", credits: 2, expires_at: "2026-11-15T10:10:00Z",
}])!;
const [STATUS] = transformActionCards([{
  kind: "publish_status", action: "publish_now", offer_id: "o1", post_id: "d1", connection_ids: ["acc-x", "acc-bsky"],
  task_ids: ["c1", "c2"],
}])!;

function mount(cards: ActionCard[], {
  latest = true, spent = new Set<string>(), publishing = null as string | null, readOnly = false,
  onScheduleAt = vi.fn(), scheduledAt = undefined as ReadonlyMap<string, string> | undefined,
  onPublishSettled = undefined as (() => void) | undefined, goingPosts = undefined as ReadonlySet<string> | undefined,
  publishOutcomes = undefined as readonly PublishTaskStatus[] | undefined,
} = {}) {
  const onPublishNow = vi.fn();
  render(
    <IntlProvider locale="en" messages={enMessages} timeZone="UTC">
      <StudioActionCards
        cards={cards} accounts={ACCOUNTS} latest={latest}
        onOpenReceipt={vi.fn()} onOpenPlan={vi.fn()} onCancel={vi.fn()} onScheduleAt={onScheduleAt} scheduledAt={scheduledAt}
        onPublishNow={readOnly ? undefined : onPublishNow} spentOffers={spent} publishingOffer={publishing}
        onPublishSettled={onPublishSettled} goingPosts={goingPosts} publishOutcomes={publishOutcomes}
      />
    </IntlProvider>,
  );
  return onPublishNow;
}

describe("Publish now cards", () => {
  beforeEach(() => {
    publish.dispatchBatch.mockReset().mockResolvedValue(false);
    vi.mocked(getPublishFailures).mockReset().mockResolvedValue({ groups: [] });
    vi.mocked(updateScheduledPost).mockReset();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-11-15T10:00:00Z"));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.mocked(getPublishTasksStatus).mockReset();
    vi.mocked(getScheduledPost).mockReset();
  });

  it("an admin's read-only line shows the owner's outcomes from the session read, never polls, offers no Retry", async () => {
    // The owner's accounts are not the viewer's (ACCOUNTS): each network is named from its outcome.
    const [own] = transformActionCards([{
      kind: "publish_status", action: "publish_now", post_id: "d9", connection_ids: ["own-x", "own-sky"], task_ids: ["c1", "c2"],
    }])!;
    const [queued] = transformActionCards([{
      kind: "publish_status", action: "publish_now", post_id: "d9", connection_ids: ["own-th"], scheduled_post_ids: ["r1"],
    }])!;
    const [unknown] = transformActionCards([{
      kind: "publish_status", action: "publish_now", post_id: "d9", connection_ids: ["own-x"], task_ids: ["gone"],
    }])!;
    const outcomes: PublishTaskStatus[] = [
      { task_id: "c1", status: "failed", platform: "x", connection_id: "own-x", failure_code: "token_expired", is_auth_error: true },
      { task_id: "c2", status: "completed", platform: "bluesky", connection_id: "own-sky", permalink: "https://bsky.app/p/1" },
      { task_id: "r1", status: "processing", platform: "threads", connection_id: "own-th" },
    ];
    mount([own, queued, unknown], { readOnly: true, publishOutcomes: outcomes });
    const lines = screen.getAllByTestId("action-publish-status");
    expect(lines[0].textContent).toContain("Didn't publish · X");
    expect(lines[0].textContent).toContain("Published · Bluesky");
    expect(lines[0].querySelector("a[href='https://bsky.app/p/1']")).not.toBeNull();
    expect(lines[1].textContent).toContain("Publishing · Threads");
    // No outcome for its delivery: no line claims it is still going.
    expect(lines[2].textContent).toBe("");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByTestId("action-reconnect-link")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(getPublishTasksStatus).not.toHaveBeenCalled();
    expect(getScheduledPost).not.toHaveBeenCalled();
  });


  it("a free publish names no price", () => {
    mount([{ ...OFFER, credits: 0 }]);
    const offer = screen.getByTestId("publish-confirm-card");
    expect(offer.textContent).toContain("Goes to");
    expect(offer.textContent).not.toMatch(/Costs|credit/);
  });

  it("shows each account's own version in full, with its media, when the versions differ", () => {
    const [versions] = transformActionCards([{
      kind: "publish_offer", offer_id: "o2", post_id: "d1", connection_ids: ["acc-x", "acc-bsky"], credits: 2,
      expires_at: "2026-11-15T10:10:00Z", preview: "X @me:\nTea.\n\nBluesky @me.bsky.social:\nSky tea.",
      previews: [
        { connection_ids: ["acc-x"], label: "X @me", parts: [
          { text: "Tea, part one.", media: [{ id: "m1", url: "https://cdn.example/m1.jpg", mime_type: "image/jpeg" }] },
          { text: "Tea, part two." },
          { text: "Follow me", kind: "finisher" },
        ] },
        { connection_ids: ["acc-bsky"], label: "Bluesky @me.bsky.social", parts: [{ text: "Sky tea, one post." }] },
      ],
    }])!;
    mount([versions]);
    const blocks = screen.getAllByTestId("publish-preview-version");
    expect(blocks).toHaveLength(2);
    expect(blocks[0].textContent).toContain("X @me");
    expect(blocks[0].textContent).toContain("Tea, part two.");
    expect(blocks[0].textContent).toContain("Finisher");
    expect(blocks[0].querySelector("img")?.getAttribute("src")).toBe("https://cdn.example/m1.jpg");
    expect(blocks[1].textContent).toContain("Bluesky @me.bsky.social");
    expect(blocks[1].textContent).toContain("Sky tea, one post.");
    expect(blocks[1].textContent).not.toContain("Tea, part one.");
  });

  it("keeps the single preview when every account gets the same version", () => {
    mount([OFFER]);
    expect(screen.queryByTestId("publish-preview-versions")).toBeNull();
  });

  it("turns expired when its 10 minutes run out", () => {
    mount([OFFER]);
    act(() => { vi.advanceTimersByTime(10 * 60 * 1000); });
    expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull();
    expect(screen.getByText("This offer expired. Ask again to publish.")).toBeTruthy();
  });

  it("has no live button on an older reply, which reads replaced — never expired", () => {
    mount([OFFER], { latest: false });
    expect(screen.queryByRole("button", { name: "Publish now" })).toBeNull();
    expect(screen.getByText("This offer is no longer active. Use Publish now… on the post to offer again.")).toBeTruthy();
    expect(screen.queryByText("This offer expired. Ask again to publish.")).toBeNull();
  });

  it("is gone once a click spent it", () => {
    mount([OFFER], { spent: new Set(["o1"]) });
    expect(screen.queryByTestId("publish-confirm-card")).toBeNull();
  });

  it("disables its button while the click's turn runs", () => {
    mount([OFFER], { publishing: "o1" });
    expect((screen.getByRole("button", { name: "Publish now" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("polls the click's deliveries to Published with a link, or why one did not go out", async () => {
    vi.mocked(getPublishTasksStatus)
      .mockResolvedValueOnce({ tasks: [
        { task_id: "c1", status: "processing", platform: "x", connection_id: "acc-x" },
        { task_id: "c2", status: "processing", platform: "bluesky", connection_id: "acc-bsky" },
      ] })
      .mockResolvedValueOnce({ tasks: [
        { task_id: "c1", status: "completed", platform: "x", connection_id: "acc-x", permalink: "https://x.com/me/status/1" },
        { task_id: "c2", status: "failed", platform: "bluesky", connection_id: "acc-bsky", failure_code: "rate_limited" },
      ] });
    mount([STATUS]);

    await waitFor(() => expect(screen.getByTestId("action-publish-status").textContent).toContain("Publishing · X, Bluesky"));
    expect(getPublishTasksStatus).toHaveBeenCalledWith(["c1", "c2"]);
    await act(async () => { await vi.advanceTimersByTimeAsync(2500); });
    const lines = screen.getByTestId("action-publish-status");
    await waitFor(() => expect(lines.textContent).toContain("Published · X"));
    expect(lines.textContent).toContain("Didn't publish · Bluesky");
    expect(lines.textContent).toContain("posting limit");
    expect(screen.getByRole("link", { name: /View/ }).getAttribute("href")).toBe("https://x.com/me/status/1");
    // Settled: no more polls.
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(getPublishTasksStatus).toHaveBeenCalledTimes(2);
  });

  it("shows only its own deliveries and keeps polling until they settle, whatever else the user publishes", async () => {
    // F02: the status read adds the user's other active publishes; an unrelated one
    // (settled, on the same account) must neither show here nor stop this card's poll.
    vi.mocked(getPublishTasksStatus)
      .mockResolvedValueOnce({ tasks: [
        { task_id: "other", status: "failed", platform: "x", connection_id: "acc-x", failure_code: "rate_limited" },
        { task_id: "c1", status: "processing", platform: "x", connection_id: "acc-x" },
      ] })
      .mockResolvedValueOnce({ tasks: [
        { task_id: "other", status: "failed", platform: "x", connection_id: "acc-x", failure_code: "rate_limited" },
        { task_id: "c1", status: "completed", platform: "x", connection_id: "acc-x" },
        { task_id: "c2", status: "completed", platform: "bluesky", connection_id: "acc-bsky" },
      ] });
    mount([STATUS]);

    const lines = () => screen.getByTestId("action-publish-status").textContent ?? "";
    await waitFor(() => expect(lines()).toContain("Publishing · X, Bluesky"));
    expect(lines()).not.toContain("Didn't publish");
    await act(async () => { await vi.advanceTimersByTimeAsync(2500); });
    await waitFor(() => expect(lines()).toContain("Published · Bluesky"));
    expect(lines()).toContain("Published · X");
    expect(lines()).not.toContain("Didn't publish");
    expect(getPublishTasksStatus).toHaveBeenCalledTimes(2);
  });

  // X refused at once — the first poll was already final, so the board's card stayed
  // "Publishing · X" while this line said "Didn't publish · X". The board still reading the post going
  // out is what settles it; a line from history the board already reads settled re-reads nothing.
  it.each([
    ["re-reads the board once when the first poll is final and the board still shows the post going", new Set(["d1"]), 1],
    ["re-reads nothing for a line already settled whose post the board reads settled", new Set<string>(), 0],
  ])("%s", async (_name, goingPosts, reads) => {
    vi.mocked(getPublishTasksStatus).mockResolvedValue({ tasks: [
      { task_id: "c1", status: "failed", platform: "x", connection_id: "acc-x", failure_code: "rate_limited" },
      { task_id: "c2", status: "completed", platform: "bluesky", connection_id: "acc-bsky" },
    ] })
    const onPublishSettled = vi.fn()
    mount([STATUS], { onPublishSettled, goingPosts })
    await waitFor(() => expect(screen.getByTestId("action-publish-status").textContent).toContain("Didn't publish · X"))
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); })
    expect(onPublishSettled).toHaveBeenCalledTimes(reads)
    expect(getPublishTasksStatus).toHaveBeenCalledTimes(1)
  })

  it("re-reads the board once when a delivery seen going settles", async () => {
    vi.mocked(getPublishTasksStatus)
      .mockResolvedValueOnce({ tasks: [{ task_id: "c1", status: "processing", platform: "x", connection_id: "acc-x" },
        { task_id: "c2", status: "processing", platform: "bluesky", connection_id: "acc-bsky" }] })
      .mockResolvedValue({ tasks: [{ task_id: "c1", status: "completed", platform: "x", connection_id: "acc-x" },
        { task_id: "c2", status: "completed", platform: "bluesky", connection_id: "acc-bsky" }] })
    const onPublishSettled = vi.fn()
    mount([STATUS], { onPublishSettled, goingPosts: new Set(["d1"]) })
    await act(async () => { await vi.advanceTimersByTimeAsync(2500); })
    await waitFor(() => expect(onPublishSettled).toHaveBeenCalledTimes(1))
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); })
    expect(onPublishSettled).toHaveBeenCalledTimes(1)
  })

  // A queued delivery published now has no publish task — its calendar row is polled.
  it("polls a queued delivery's calendar row to Published with its link", async () => {
    const [QUEUED] = transformActionCards([{
      kind: "publish_status", action: "publish_now", offer_id: "o1", post_id: "d1", connection_ids: ["acc-x"],
      task_ids: [], scheduled_post_ids: ["sp1"],
    }])!;
    const row = { id: "sp1", socialConnectionId: "acc-x", socialConnectionPlatform: "x", postParts: ["Tea"],
      publishedPartCount: 0, failureCode: null, mediaReason: null, platformPostUrl: null };
    vi.mocked(getScheduledPost)
      .mockResolvedValueOnce({ ...row, status: "publishing" } as never)
      .mockResolvedValueOnce({ ...row, status: "published", platformPostUrl: "https://x.com/me/status/2" } as never);
    mount([QUEUED]);

    const lines = () => screen.getByTestId("action-publish-status").textContent ?? "";
    await waitFor(() => expect(lines()).toContain("Publishing · X"));
    expect(getPublishTasksStatus).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(2500); });
    await waitFor(() => expect(lines()).toContain("Published · X"));
    expect(screen.getByRole("link", { name: /View/ }).getAttribute("href")).toBe("https://x.com/me/status/2");
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(getScheduledPost).toHaveBeenCalledTimes(2);
  });

  // After "Delete from X" the chat still offered "Published · X View" to a deleted post.
  it("says a delivery deleted from its platform since is deleted, with no View link", async () => {
    vi.mocked(getPublishTasksStatus).mockResolvedValueOnce({ tasks: [
      { task_id: "c1", status: "completed", platform: "x", connection_id: "acc-x", platform_deleted: true },
      { task_id: "c2", status: "completed", platform: "bluesky", connection_id: "acc-bsky", permalink: "https://bsky.app/p/1" },
    ] });
    mount([STATUS]);
    await waitFor(() => expect(screen.getByTestId("action-publish-deleted").textContent).toContain("Deleted from X"));
    expect(screen.getByTestId("action-publish-status").textContent).toContain("Published · Bluesky");
    expect(screen.getAllByRole("link", { name: /View/ })).toHaveLength(1);
  });

  it("warns about an account posted to minutes ago, still publishes, and offers Schedule at as the gentler choice", () => {
    const [paced] = transformActionCards([{
      kind: "publish_offer", offer_id: "o2", post_id: "d1", session_post_id: "p1", connection_ids: ["acc-x", "acc-bsky"],
      preview: "Tea, brewed slowly.", credits: 2, expires_at: "2026-11-15T10:10:00Z", next_allowed_at: "2026-11-15T10:07:00Z",
      pace_warnings: [{ connection_id: "acc-x", code: "posting_too_often", next_allowed_at: "2026-11-15T10:07:00Z", minutes_ago: 3 }],
    }])!;
    const onScheduleAt = vi.fn();
    const onPublishNow = mount([paced], { onScheduleAt });

    expect(screen.getByTestId("publish-pace-warnings").textContent).toBe(
      "X got a post 3 minutes ago — posting again this soon can hurt reach.",
    );
    const publish = screen.getByRole("button", { name: "Publish now" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(false);
    fireEvent.click(publish);
    expect(onPublishNow).toHaveBeenCalledWith(paced);
    fireEvent.click(screen.getByRole("button", { name: /Schedule at Sun 10:07/ }));
    expect(onScheduleAt).toHaveBeenCalledWith(paced);
  });

  it("shows no warning or Schedule at on an offer the pace allows, and a scheduled line once Schedule at was used", () => {
    mount([OFFER]);
    expect(screen.queryByTestId("publish-pace-warnings")).toBeNull();
    expect(screen.queryByRole("button", { name: /Schedule at/ })).toBeNull();
    cleanup();

    mount([OFFER], { scheduledAt: new Map([[receiptKey(OFFER), "2026-11-15T10:07:00Z"]]) });
    expect(screen.queryByTestId("publish-confirm-card")).toBeNull();
    expect(screen.getByTestId("studio-action-cards").textContent).toContain("Scheduled");
  });

  it("reads settled, never live, once its post was scheduled or published since (read on load)", () => {
    const [scheduled, refusal] = transformActionCards([
      {
        kind: "publish_offer", offer_id: "o4", post_id: "d1", session_post_id: "p1", connection_ids: ["acc-x"],
        preview: "Tea.", credits: 1, expires_at: "2026-11-15T10:10:00Z", next_allowed_at: "2026-11-15T10:07:00Z",
        current: "scheduled", current_at: "2026-11-15T10:07:00Z", current_connection_ids: ["acc-x"],
      },
      {
        kind: "failure", action: "schedule", code: "posting_too_often", post_id: "d2", connection_ids: ["acc-bsky"],
        next_allowed_at: "2026-11-15T11:00:00Z", current: "published",
      },
    ])!;
    mount([scheduled, refusal]);

    expect(screen.queryByTestId("publish-confirm-card")).toBeNull();
    expect(screen.queryByRole("button", { name: /Publish now|Schedule at/ })).toBeNull();
    const lines = screen.getAllByTestId("action-receipt").map((line) => line.textContent);
    expect(lines[0]).toContain("Scheduled");
    expect(lines[0]).toContain("X");
    expect(lines[1]).toContain("Published");
  });

  // "reconnect on the Channels page" with no link — the card carries the way there, any action.
  it("a refusal for an account to reconnect offers that account's Reconnect here, publish or schedule", () => {
    const cards = transformActionCards([
      { kind: "failure", action: "publish_now", code: "preflight_failed", issues: ["reauth_required"], reconnect: true, connection_ids: ["acc-x"] },
      { kind: "failure", action: "schedule_next_slot", code: "token_expired", reconnect: true, connection_ids: ["acc-bsky"] },
    ])!;
    mount(cards);
    const lines = screen.getAllByTestId("action-failure-card").map((n) => n.textContent);
    expect(lines).toEqual([expect.stringContaining("Needs reconnecting · X"), expect.stringContaining("Needs reconnecting · Bluesky")]);
    reconnectChannel.mockClear();
    screen.getAllByTestId("action-reconnect-link").forEach((button) => fireEvent.click(button));
    expect(reconnectChannel.mock.calls).toEqual([
      [{ platform: "x", connectionId: "acc-x" }, "chat_card"],
      [{ platform: "bluesky", connectionId: "acc-bsky" }, "chat_card"],
    ]);
  });
});

beforeEach(() => { publish.dispatchBatch.mockReset().mockResolvedValue(false); vi.mocked(getPublishFailures).mockReset(); vi.mocked(updateScheduledPost).mockReset(); });

const failedX = { task_id: "c1", publish_task_id: "durable-x", status: "failed" as const, platform: "x", connection_id: "acc-x", failure_code: "auth", published_part_count: 1, part_count: 2 };
const completedSky = { task_id: "c2", status: "completed" as const, platform: "bluesky", connection_id: "acc-bsky", permalink: "https://bsky.app/p/1" };

it("retries only the failed thread target using its durable id, follows its replacement and leaves success whole", async () => {
  let finishRetry: (value: PublishTasksStatusResponse) => void = () => {};
  vi.mocked(getPublishTasksStatus).mockImplementation(async (ids) => ids.includes("retry-x")
    ? new Promise<PublishTasksStatusResponse>((resolve) => { finishRetry = resolve; })
    : { tasks: [failedX, completedSky] });
  publish.dispatchBatch.mockImplementation(async (_post, _connections, _success, _ids, accepted?: (batch: PublishBatchResponse) => void) => {
    accepted?.({ batch_id: "retry", tasks: [{ task_id: "retry-x", platform: "x", connection_id: "acc-x" }] });
    return true;
  });
  const changed = vi.fn();
  mount([STATUS], { onPublishSettled: changed });
  await screen.findByText("Didn't publish · X");
  reconnectChannel.mockClear();
  fireEvent.click(screen.getByTestId("action-reconnect-link"));
  expect(reconnectChannel).toHaveBeenCalledWith({ platform: "x", connectionId: "acc-x" }, "chat_card");
  expect(screen.getByTestId("publish-success-icon")).toHaveClass("text-run-text");
  expect(screen.getByTestId("publish-failure-icon")).toHaveClass("text-block-text");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(publish.dispatchBatch).toHaveBeenCalledWith("d1", ["acc-x"], undefined, ["durable-x"], expect.any(Function)));
  await screen.findByText("Publishing · X");
  expect(screen.getByText("Published · Bluesky")).toBeTruthy();
  await act(async () => { finishRetry({ tasks: [{ ...failedX, task_id: "retry-x", status: "completed", permalink: "https://x.com/p/2" }, completedSky] }); });
  await screen.findByText("Published · X");
  expect(getPublishTasksStatus).toHaveBeenLastCalledWith(["retry-x", "c2"]);
  expect(screen.getByText("Published · Bluesky")).toBeTruthy();
  expect(changed).toHaveBeenCalledTimes(2); // accepted and settled, even if first retry poll is final
});

it("keeps auth Retry active after a refused retry and hides it in read-only chats", async () => {
  vi.mocked(getPublishTasksStatus).mockResolvedValue({ tasks: [failedX, completedSky] });
  publish.dispatchBatch.mockResolvedValue(false);
  mount([STATUS]);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled());
  expect(screen.getByText("Didn't publish · X")).toBeTruthy();
  cleanup();
  mount([STATUS], { readOnly: true });
  await screen.findByText("Didn't publish · X");
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

it("looks up an old failure's durable id and never uses the Celery id to retry", async () => {
  vi.mocked(getPublishTasksStatus).mockResolvedValue({ tasks: [{ ...failedX, publish_task_id: undefined }, completedSky] });
  vi.mocked(getPublishFailures).mockResolvedValue({ groups: [{ post_id: "d1", post_status: "session_shadow", tasks: [failedX] }] });
  mount([STATUS]);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await waitFor(() => expect(publish.dispatchBatch).toHaveBeenCalledWith("d1", ["acc-x"], undefined, ["durable-x"], expect.any(Function)));
});

it("requeues only the exact failed scheduled row with its approved copy and watches it settle", async () => {
  const [card] = transformActionCards([{ kind: "publish_status", action: "publish_now", post_id: "d1", connection_ids: ["acc-x"], scheduled_post_ids: ["sp1"] }])!;
  let retried = false;
  const row = { id: "sp1", socialConnectionId: "acc-x", socialConnectionPlatform: "x", postParts: ["Part one", "Part two"],
    publishedPartCount: 1, scheduledAt: "2026-11-15T10:00:00Z", failureCode: "auth", mediaReason: null, platformPostUrl: null };
  vi.mocked(getScheduledPost).mockImplementation(async () => ({ ...row, status: retried ? "published" : "failed" }) as never);
  vi.mocked(updateScheduledPost).mockImplementation(async () => { retried = true; return {} as never; });
  mount([card]);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await screen.findByText("Published · X");
  expect(updateScheduledPost).toHaveBeenCalledTimes(1);
  expect(updateScheduledPost).toHaveBeenCalledWith("sp1", expect.objectContaining({ keepApprovedCopy: true, expectStatus: "failed", expectScheduledAt: row.scheduledAt }));
  expect(publish.dispatchBatch).not.toHaveBeenCalled();
});

it("names no account (Channels) when a reconnect target is absent or several targets were refused", () => {
  const cards = transformActionCards([{ kind: "failure", action: "publish_now", reconnect: true, connection_ids: [] },
    { kind: "failure", action: "publish_now", reconnect: true, connection_ids: ["acc-x", "acc-bsky"] }])!;
  mount(cards);
  reconnectChannel.mockClear();
  screen.getAllByTestId("action-reconnect-link").forEach((button) => fireEvent.click(button));
  expect(reconnectChannel.mock.calls).toEqual([[null, "chat_card"], [null, "chat_card"]]);
});

it("opens the exact off-board scheduled delivery in the composer when approved copy needs review", async () => {
  review.openItem.mockClear();
  const [card] = transformActionCards([{ kind: "publish_status", action: "publish_now", post_id: "old-post", connection_ids: ["acc-bsky"], scheduled_post_ids: ["old-row"] }])!;
  const row = { id: "old-row", postId: "old-post", socialConnectionId: "acc-bsky", socialConnectionPlatform: "bluesky",
    postParts: ["Frozen approved copy"], publishedPartCount: 0, scheduledAt: "2026-11-15T10:00:00Z", status: "failed", failureCode: "auth" };
  vi.mocked(getScheduledPost).mockResolvedValue(row as never);
  vi.mocked(updateScheduledPost).mockRejectedValue(new ApiError(409, { code: "approved_copy_review" }));
  mount([card]);
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await waitFor(() => expect(review.openItem).toHaveBeenCalledWith({ id: "old-row", kind: "scheduled", postId: "old-post",
    accountId: "acc-bsky", at: row.scheduledAt, scheduledPostId: "old-row", status: "failed" }));
  expect(updateScheduledPost).toHaveBeenCalledTimes(1);
  expect(updateScheduledPost).toHaveBeenCalledWith("old-row", expect.objectContaining({ keepApprovedCopy: true, expectStatus: "failed", expectScheduledAt: row.scheduledAt }));
  expect(publish.dispatchBatch).not.toHaveBeenCalled();
});
